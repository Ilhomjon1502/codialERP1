import datetime
import re

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.core import permissions as perms
from apps.core.pagination import Pagination
from apps.core.viewsets import AuditedModelViewSet, BranchScopedSerializerMixin
from apps.education.models import Attendance, Contract

from . import ai_notes, auto_sms, lookup, operator, people, rec_watch, services, sms
from .models import CallDevice, CallRecord, CallRecording, CallSuggestion, SmsMessage, SmsRule, SmsTemplate

D = CallRecord.Direction


# ---------- Telefondagi ilova uchun (sessiyasiz, qurilma tokeni bilan) ----------


def _device(request):
    auth = request.headers.get("Authorization", "")
    return services.device_by_token(auth[7:].strip()) if auth.startswith("Device ") else None


class DeviceAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]


class PairView(DeviceAPIView):
    """POST {code, app_version} → {token, device}. Kod Sozlamalar → Qo'ng'iroq qurilmalari'da chiqadi."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        device, token = services.pair(request.data.get("code"), request.data.get("app_version"))
        return Response({"token": token, "device": {"id": device.pk, "name": device.name, "branch": device.branch.name}})


class IngestView(DeviceAPIView):
    """POST {calls: [{id, date (ms), type (Android CallLog), number, duration, name, sim}], app_version}."""

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(services.ingest(device, request.data.get("calls"), request.data.get("app_version")))


class LookupView(DeviceAPIView):
    """GET ?phone= → qo'ng'iroq qilayotgan odam kartasi (telefonning qo'ng'iroq ekrani uchun; lookup.card)."""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(lookup.card(device, request.query_params.get("phone", "")))


class HistoryView(DeviceAPIView):
    """GET ?phone= → shu raqam bilan yozuvi bor qo'ng'iroqlar (telefon ilovasi: raqam sahifasidagi ▶ tugma). Faqat qurilma filiali, oxirgi 100 ta.
    [{id, at (qo'ng'iroq boshlangan vaqt, ms — telefon jurnali bilan solishtiriladi), duration, audio_duration, agent}]"""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        phone = services.normalize(request.query_params.get("phone", ""))
        if not phone:
            return Response({"calls": []})
        rows = CallRecord.objects.filter(branch_id=device.branch_id, phone=phone).exclude(audio="").select_related("agent").order_by("-started_at")[:100]
        return Response({"calls": [{"id": str(r.pk), "at": int(r.started_at.timestamp() * 1000), "duration": r.duration, "audio_duration": r.audio_duration,
                                    "agent": r.agent.full_name if r.agent_id else ""} for r in rows]})


class AudioView(DeviceAPIView):
    """GET /calls/audio/<id>/ — suhbat yozuvi (Range bilan; telefon o'ynatgichi oldinga o'tkaza oladi). Faqat qurilma filialining yozuvlari."""

    def get(self, request, pk):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        try:
            rec = CallRecord.objects.filter(pk=pk, branch_id=device.branch_id).exclude(audio="").first()
        except (ValueError, DjangoValidationError):
            rec = None
        if not rec:
            raise Http404
        return _ranged(request, rec, services.audio_content_type(rec))


class OperatorView(DeviceAPIView):
    """GET → {operator, choices}. POST {user: id | null, at: qo'ng'iroq boshlangan vaqt (ms, ixtiyoriy)} — telefondan operatorni tanlash.
    `at` berilsa tanlov o'sha paytdan boshlab hisoblanadi: qo'ng'iroq paytida tanlansa ham shu qo'ng'iroq to'g'ri xodimga yoziladi."""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(operator.payload(device))

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        if not operator.choose(device, request.data.get("user"), request.data.get("at")):
            return Response({"detail": "Bunday xodim topilmadi"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(operator.payload(device))


class NamesView(DeviceAPIView):
    """POST {numbers: [...]} → {names: {9 xonali raqam: {title, badge}}} — telefondagi qo'ng'iroqlar ro'yxati uchun (people.names)."""

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        numbers = request.data.get("numbers")
        return Response({"names": people.names(device, numbers if isinstance(numbers, list) else [])})


class SearchView(DeviceAPIView):
    """GET ?q= → {results: [{title, badge, phone}]} — ism yoki raqam bo'yicha (kamida 3 belgi; people.search)."""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response({"results": people.search(device, request.query_params.get("q", ""))})


class RecordingView(DeviceAPIView):
    """POST multipart {file, ended_at (ms), duration (s), sig, number}: telefondagi yozuvchi ilova saqlagan suhbat yozuvi.
    `number` — fayl nomidagi raqam (ixtiyoriy, lekin tavsiya): berilsa faqat shu raqamning qo'ng'irog'iga biriktiriladi.
    Javob: {status: ok | duplicate | pending}. `pending` — mos qo'ng'iroq hali jurnaldan kelmagan, ilova keyinroq qayta yuboradi."""

    parser_classes = [MultiPartParser]

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        d = request.data
        return Response(services.attach_recording(device, request.FILES.get("file"), d.get("ended_at"), d.get("duration"), d.get("sig"), d.get("number")))


class PingView(DeviceAPIView):
    """Ilova ulanishni tekshiradi: {name, branch}. `?recorder=ok|down` — telefondagi yozuvchi holati, `battery=0..100&charging=0|1` — quvvati (6.8)."""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        device.last_seen_at = timezone.now()
        fields = ["last_seen_at"]
        state = request.query_params.get("recorder")
        if state == "ok" and device.recorder_down_at:
            device.recorder_down_at = None
            fields.append("recorder_down_at")
        elif state == "down" and not device.recorder_down_at:
            device.recorder_down_at = device.last_seen_at
            fields.append("recorder_down_at")
        device.save(update_fields=fields)
        level = request.query_params.get("battery", "")
        if level.isdigit() and int(level) <= 100:
            rec_watch.battery(device, int(level), request.query_params.get("charging") == "1")
        return Response({"name": device.name, "branch": device.branch.name})


# ---------- Qurilmalar (Sozlamalar) ----------


class CallDeviceSerializer(BranchScopedSerializerMixin, serializers.ModelSerializer):
    paired = serializers.SerializerMethodField()
    pair_code = serializers.SerializerMethodField()

    class Meta:
        model = CallDevice
        fields = ["id", "name", "branch", "phone", "status", "paired", "paired_at", "last_seen_at", "app_version", "pair_code", "pair_expires_at", "recorder_down_at"]
        read_only_fields = ["paired_at", "last_seen_at", "app_version", "pair_expires_at", "recorder_down_at"]

    def validate_phone(self, v):
        p = services.normalize(v)
        if v and not p:
            raise serializers.ValidationError("9 sondan iborat bo'lsin. Namuna: 998883322")
        return p

    def get_paired(self, d):
        return bool(d.token_hash)

    def get_pair_code(self, d):
        return d.pair_code if d.pair_code and d.pair_expires_at and d.pair_expires_at > timezone.now() else ""


class CallDeviceViewSet(AuditedModelViewSet):
    section = "calls"
    branch_field = "branch"
    queryset = CallDevice.objects.select_related("branch")
    serializer_class = CallDeviceSerializer
    action_ops = {"pair_code": "a"}
    check_usage_on_delete = False

    def perform_create(self, serializer):
        super().perform_create(serializer)
        services.new_pair_code(serializer.instance)

    @action(detail=True, methods=["post"], url_path="pair-code")
    def pair_code(self, request, pk=None):
        """Yangi ulash kodi (eski token bekor bo'ladi)."""
        d = self.get_object()
        services.new_pair_code(d)
        return Response(self.get_serializer(d).data)


# ---------- Qo'ng'iroqlar ----------


class CallRecordSerializer(serializers.ModelSerializer):
    device_name = serializers.CharField(source="device.name", read_only=True)
    student_name = serializers.SerializerMethodField()
    parent_name = serializers.SerializerMethodField()
    lead_status = serializers.CharField(source="lead.status", read_only=True, default="")
    lead_source = serializers.CharField(source="lead.source.name", read_only=True, default="")
    lead_course = serializers.CharField(source="lead.course.name", read_only=True, default="")
    has_contract = serializers.BooleanField(read_only=True, default=False)
    contract_id = serializers.UUIDField(read_only=True, default=None)
    open_absences = serializers.IntegerField(read_only=True, default=0)
    lead_note_due = serializers.SerializerMethodField()
    missed = serializers.BooleanField(source="is_missed", read_only=True)
    callback_by_name = serializers.CharField(source="callback_by.full_name", read_only=True, default="")
    inbox = serializers.SerializerMethodField()
    has_audio = serializers.SerializerMethodField()

    class Meta:
        model = CallRecord
        fields = ["id", "has_audio", "audio_duration", "started_at", "direction", "number", "phone", "duration", "contact_name", "sim", "is_first", "device", "device_name",
                  "student", "student_name", "parent", "parent_name", "lead", "lead_status", "lead_source", "lead_course", "has_contract", "contract_id",
                  "open_absences", "lead_note_due",
                  "missed", "callback_at", "callback_by_name", "comment", "inbox"]
        read_only_fields = [f for f in fields if f != "comment"]

    def get_has_audio(self, r):
        return bool(r.audio)

    def get_inbox(self, r):
        """Instagram/sayt «kiruvchi lid» (haqiqiy lid emas) — raqam bazada yo'q bo'lsa, qaysi reklama lidi ekani ko'rinadi."""
        return (self.context.get("inbox") or {}).get(r.phone) if not (r.student_id or r.parent_id) else None

    def get_lead_note_due(self, r):
        return bool(r.lead_id and r.lead.callback_talked_at)

    def get_student_name(self, r):
        return r.student.full_name if r.student_id else ""

    def get_parent_name(self, r):
        return str(r.parent) if r.parent_id else ""


def _date(v):
    try:
        return datetime.date.fromisoformat(v) if v else None
    except ValueError:
        return None


def _ranged(request, rec, content_type):
    """Faylni `Range: bytes=a-b` bilan beradi (audio elementi uchun)."""
    f = rec.file if isinstance(rec, CallRecording) else rec.audio
    size = f.size
    start, end = 0, size - 1
    m = re.match(r"bytes=(\d*)-(\d*)$", request.headers.get("Range", "").strip())
    partial = False
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
        else:  # bytes=-N — oxirgi N bayt
            start = max(0, size - int(m.group(2)))
        if start > end or start >= size:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{size}"
            return resp
        partial = start > 0 or end < size - 1

    def chunks(fh, left, step=64 * 1024):
        with fh:
            fh.seek(start)
            while left > 0:
                data = fh.read(min(step, left))
                if not data:
                    break
                left -= len(data)
                yield data

    resp = StreamingHttpResponse(chunks(f.open("rb"), end - start + 1), status=206 if partial else 200, content_type=content_type)
    resp["Content-Length"] = str(end - start + 1)
    resp["Accept-Ranges"] = "bytes"
    resp["Cache-Control"] = "private, no-store"
    if partial:
        resp["Content-Range"] = f"bytes {start}-{end}/{size}"
    return resp


class CallRecordViewSet(AuditedModelViewSet):
    """?from=&to= (sana), ?dir=Kiruvchi|Chiquvchi|missed|missed_open, ?known=0|1, ?first=1, ?q=raqam yoki ism, ?device=."""

    section = "calls"
    branch_field = "branch"
    serializer_class = CallRecordSerializer
    pagination_class = Pagination
    http_method_names = ["get", "post", "patch", "head", "options"]
    action_ops = {"callback": "e", "stats": "v", "absence_contact": "e", "audio": "v"}
    queryset = CallRecord.objects.select_related("device", "student", "parent", "lead__source", "lead__course", "callback_by")

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action in ("list", "stats"):
            qs = self._filter(qs)
        if self.action != "stats":
            today = timezone.localdate()
            active = Contract.objects.filter(student=OuterRef("student")).filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
            absent = (Attendance.objects.filter(contract__student=OuterRef("student"), status__in=["X", "0"], contact_status=Attendance.Contact.TO_CALL,
                                                date__gte=today - datetime.timedelta(days=services.ABSENCE_DAYS)).order_by().values("contract__student")
                      .annotate(n=Count("id")).values("n"))
            qs = qs.annotate(has_contract=Exists(active), contract_id=Subquery(active.order_by("-start_date").values("id")[:1]),
                             open_absences=Subquery(absent))
        return qs

    def _filter(self, qs):
        p = self.request.query_params
        local = timezone.get_current_timezone()
        if d := _date(p.get("from")):
            qs = qs.filter(started_at__gte=datetime.datetime.combine(d, datetime.time.min, local))
        if d := _date(p.get("to")):
            qs = qs.filter(started_at__lt=datetime.datetime.combine(d + datetime.timedelta(days=1), datetime.time.min, local))
        missed = [D.MISSED, D.REJECTED]
        direction = p.get("dir")
        if direction == "missed":
            qs = qs.filter(direction__in=missed)
        elif direction == "missed_open":
            qs = qs.filter(direction__in=missed, callback_at__isnull=True)
        elif direction in D.values:
            qs = qs.filter(direction=direction)
        if p.get("known") == "1":
            qs = qs.filter(Q(student__isnull=False) | Q(parent__isnull=False))
        elif p.get("known") == "0":
            qs = qs.filter(student__isnull=True, parent__isnull=True)
        if p.get("first") == "1":
            qs = qs.filter(is_first=True)
        if p.get("device"):
            qs = qs.filter(device_id=p["device"])
        if p.get("audio") == "1":
            qs = qs.exclude(audio="")
        if q := (p.get("q") or "").strip():
            digits = "".join(c for c in q if c.isdigit())
            cond = Q(contact_name__icontains=q) | Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            if digits:
                cond |= Q(number__contains=digits) | Q(phone__contains=digits[-9:])
            qs = qs.filter(cond)
        return qs

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        services.rematch(page)
        from apps.crm import inbox

        ser = self.get_serializer(page, many=True)
        ser.child.context["inbox"] = inbox.open_by_phone({r.phone for r in page if not (r.student_id or r.parent_id)})
        return self.get_paginated_response(ser.data)

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    @action(detail=True, methods=["get"])
    def audio(self, request, pk=None):
        """Suhbat yozuvi (Range bilan — brauzer o'ynatgichi oldinga o'tkazadi). Alohida ruxsat: bo'lim `call_audio`."""
        if not perms.can(request.user, "call_audio", "v"):
            raise perms.PermissionDenied(perms.NO_PERMISSION)
        rec = self.get_object()
        if not rec.audio:
            raise Http404
        return _ranged(request, rec, services.audio_content_type(rec))

    @action(detail=True, methods=["post"])
    def callback(self, request, pk=None):
        """{done: true|false} — javobsiz qo'ng'iroqqa qayta qo'ng'iroq qilindi belgisi."""
        rec = services.set_callback(request.user, self.get_object(), bool(request.data.get("done", True)))
        return Response(self.get_serializer(rec).data)

    @action(detail=True, methods=["post"], url_path="absence-contact")
    def absence_contact(self, request, pk=None):
        """{comment, parent_log} — talabaning kelmagan darslari «Gaplashildi» (izoh majburiy), ota-onalar bilan aloqa jurnaliga ham yoziladi."""
        res = services.absence_contact(request.user, self.get_object(), request.data.get("comment"), bool(request.data.get("parent_log", True)))
        return Response(res)

    @action(detail=False)
    def stats(self, request):
        return Response(services.stats(self.get_queryset()))


class CallSuggestionSerializer(serializers.ModelSerializer):
    """Bosh sahifadagi «AI taklifi» kartochkasi: qo'ng'iroq, lid va tahrirlanadigan qiymatlar."""

    call = serializers.UUIDField(source="call_id", read_only=True)
    started_at = serializers.DateTimeField(source="call.started_at", read_only=True)
    duration = serializers.IntegerField(source="call.duration", read_only=True)
    direction = serializers.CharField(source="call.direction", read_only=True)
    phone = serializers.CharField(source="call.phone", read_only=True)
    has_audio = serializers.SerializerMethodField()
    audio_duration = serializers.IntegerField(source="call.audio_duration", read_only=True)
    lead = serializers.SerializerMethodField()

    class Meta:
        model = CallSuggestion
        fields = ["id", "call", "started_at", "duration", "direction", "phone", "has_audio", "audio_duration", "lead", "state", "comment", "status",
                  "callback_at", "note", "error", "created_at"]

    def get_has_audio(self, s):
        return bool(s.call.audio)

    def get_lead(self, s):
        ld = s.lead
        if not ld:
            return None
        return {"id": ld.pk, "name": ld.student.full_name, "course": ld.course.name if ld.course_id else "", "status": ld.status,
                "callback_at": ld.callback_at, "group": ld.group.name if ld.group_id else ""}


class CallSuggestionApplySerializer(serializers.Serializer):
    comment = serializers.CharField()
    status = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    callback_at = serializers.DateTimeField(required=False, allow_null=True)


class CallSuggestionViewSet(AuditedModelViewSet):
    """Suhbatdan keyingi AI takliflari. Ruxsat — «Lidlar» bo'limi (ko'rish: v; tasdiqlash/rad etish: a). ?state=Kutilmoqda (standart) | all."""

    section = "leads"
    branch_field = "branch"
    serializer_class = CallSuggestionSerializer
    http_method_names = ["get", "post", "head", "options"]
    action_ops = {"apply": "a", "dismiss": "a", "stats": "v"}
    pagination_class = None
    queryset = CallSuggestion.objects.select_related("call", "lead__student", "lead__course", "lead__group")

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "list":
            if not perms.can(self.request.user, "leads", "a"):  # ro'yxatda faqat izoh yozishi mumkin bo'lganlar (ustoz va h.k. emas)
                return qs.none()
            state = self.request.query_params.get("state") or CallSuggestion.State.PENDING
            if state != "all":
                qs = qs.filter(state=state)
            qs = qs.order_by("-call__started_at")[:50] if state == CallSuggestion.State.PENDING else qs.order_by("-call__started_at")[:200]
        return qs

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        ser = CallSuggestionApplySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        sug = ai_notes.apply(request.user, self.get_object(), d["comment"], (d.get("status") or "").strip(), d.get("callback_at"))
        return Response(self.get_serializer(sug).data)

    @action(detail=True, methods=["post"])
    def dismiss(self, request, pk=None):
        return Response(self.get_serializer(ai_notes.dismiss(request.user, self.get_object())).data)

    @action(detail=False)
    def stats(self, request):
        qs = super().get_queryset()
        return Response(ai_notes.stats(qs.filter(created_at__gte=timezone.now() - datetime.timedelta(days=30))))


class CallRecordingSerializer(serializers.ModelSerializer):
    """Telefon yuborgan yozuv. `linked` — qo'ng'iroqqa biriktirilgan; biriktirilmaganlari ham ro'yxatda (hech qachon yo'qolmaydi)."""

    device_name = serializers.CharField(source="device.name", read_only=True)
    linked = serializers.SerializerMethodField()
    call_direction = serializers.CharField(source="call.direction", read_only=True, default="")
    call_started_at = serializers.DateTimeField(source="call.started_at", read_only=True, default=None)
    call_duration = serializers.IntegerField(source="call.duration", read_only=True, default=None)
    contact_name = serializers.CharField(source="call.contact_name", read_only=True, default="")
    student_name = serializers.SerializerMethodField()
    has_file = serializers.SerializerMethodField()
    main = serializers.SerializerMethodField()

    class Meta:
        model = CallRecording
        fields = ["id", "started_at", "created_at", "duration", "size", "number", "direction", "filename", "device_name", "linked", "call", "call_direction",
                  "call_started_at", "call_duration", "contact_name", "student_name", "has_file", "main"]
        read_only_fields = fields

    def get_linked(self, r):
        return bool(r.call_id)

    def get_has_file(self, r):
        return bool(r.file)

    def get_main(self, r):
        """Qo'ng'iroqning asosiy (ERP'dagi «▶ Yozuv» ko'rsatadigan) yozuvi shumi."""
        return bool(r.call_id and r.call.audio and r.file and r.call.audio.name == r.file.name)

    def get_student_name(self, r):
        return r.call.student.full_name if r.call_id and r.call.student_id else ""


class CallRecordingViewSet(AuditedModelViewSet):
    """Telefon yuborgan barcha yozuvlar (2026-11-19). ?linked=1|0, ?from=&to= (sana), ?q=raqam, ?dir=Kiruvchi|Chiquvchi, ?device=.
    Ko'rish — bo'lim `call_audio` (Admin, Bosh menejer, asoschi)."""

    section = "call_audio"
    branch_field = "branch"
    serializer_class = CallRecordingSerializer
    pagination_class = Pagination
    http_method_names = ["get", "post", "head", "options"]
    action_ops = {"audio": "v", "summary": "v", "rematch": "v"}
    queryset = CallRecording.objects.select_related("device", "call__student")

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action in ("list", "summary"):
            qs = self._filter(self._one_per_file(qs))
        return qs

    @staticmethod
    def _one_per_file(qs):
        """Telefon yozuv davom etayotganda uni bir necha marta yuklaydi (har safar uzunroq nusxa). Ro'yxatda har fayl bir qator:
        eng uzun (teng bo'lsa — oxirgi) nusxa; boshqa nusxalar bazada qoladi. Bir xil nom + bir xil boshlanish vaqti = bitta fayl;
        fayl nomi bo'sh (eski ko'chirilgan) yozuvlar guruhlanmaydi."""
        better = CallRecording.objects.filter(device_id=OuterRef("device_id"), filename=OuterRef("filename"), started_at=OuterRef("started_at")).exclude(filename="").filter(
            Q(duration__gt=OuterRef("duration")) | Q(duration=OuterRef("duration"), created_at__gt=OuterRef("created_at")))
        return qs.filter(~Exists(better))

    def _filter(self, qs):
        p = self.request.query_params
        local = timezone.get_current_timezone()
        if d := _date(p.get("from")):
            qs = qs.filter(started_at__gte=datetime.datetime.combine(d, datetime.time.min, local))
        if d := _date(p.get("to")):
            qs = qs.filter(started_at__lt=datetime.datetime.combine(d + datetime.timedelta(days=1), datetime.time.min, local))
        if p.get("linked") == "1":
            qs = qs.filter(call__isnull=False)
        elif p.get("linked") == "0":
            qs = qs.filter(call__isnull=True)
        if p.get("dir") in ("Kiruvchi", "Chiquvchi"):
            qs = qs.filter(Q(call__direction=p["dir"]) | Q(call__isnull=True, direction=p["dir"]))
        if p.get("device"):
            qs = qs.filter(device_id=p["device"])
        if q := "".join(c for c in (p.get("q") or "") if c.isdigit()):
            qs = qs.filter(number__contains=q[-9:])
        return qs

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    @action(detail=False)
    def summary(self, request):
        qs = self.get_queryset()
        return Response({"total": qs.count(), "linked": qs.filter(call__isnull=False).count(), "unlinked": qs.filter(call__isnull=True).count()})

    @action(detail=False, methods=["post"])
    def rematch(self, request):
        """Biriktirilmagan yozuvlarni qayta moslaydi (odatda server o'zi qiladi: telefon yangi qo'ng'iroq yuborganda)."""
        return Response({"linked": services.rematch_recordings(days=30)})

    @action(detail=True, methods=["get"])
    def audio(self, request, pk=None):
        """Yozuvni eshitish (Range bilan). Alohida ruxsat: bo'lim `call_audio`."""
        if not perms.can(request.user, "call_audio", "v"):
            raise perms.PermissionDenied(perms.NO_PERMISSION)
        r = self.get_object()
        if not r.file:
            raise Http404
        return _ranged(request, r, services.AUDIO_TYPES.get(services.audio_ext(r.file.name), "application/octet-stream"))


# ---------- SMS (2026-10-22): telefon navbatni oladi, natijani qaytaradi ----------


class SmsOutboxView(DeviceAPIView):
    """GET → {messages: [{id, phone, text}]} — telefon yuborishi kerak bo'lgan SMS'lar (olingani «Yuborilmoqda»)."""

    def get(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response({"messages": sms.outbox(device)})


class SmsReportView(DeviceAPIView):
    """POST {results: [{id, ok, error}]}."""

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(sms.report(device, request.data.get("results")))


class SmsInboxView(DeviceAPIView):
    """POST {messages: [{id, date (ms), address, body}]} — mijozlardan kelgan SMS (2026-10-22). Faqat oddiy raqamlardan saqlanadi."""

    def post(self, request):
        device = _device(request)
        if not device:
            return Response({"detail": "Qurilma ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        return Response(sms.ingest_inbox(device, request.data.get("messages")))


def _month(v):
    try:
        return datetime.date.fromisoformat(f"{v}-01") if v else timezone.localdate().replace(day=1)
    except ValueError as e:
        raise serializers.ValidationError({"month": ["Oy YYYY-MM ko'rinishida bo'lsin"]}) from e


class SmsTemplateSerializer(BranchScopedSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = SmsTemplate
        fields = ["id", "branch", "name", "text", "status"]

    def validate_text(self, v):
        return sms.check_template(v)


class SmsTemplateViewSet(AuditedModelViewSet):
    section = "sms"
    branch_field = "branch"
    queryset = SmsTemplate.objects.all()
    serializer_class = SmsTemplateSerializer
    check_usage_on_delete = False

    @action(detail=False)
    def placeholders(self, request):
        return Response([{"key": k, "label": v} for k, v in sms.PLACEHOLDERS.items()])


class SmsMessageSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    parent_name = serializers.SerializerMethodField()
    device_name = serializers.CharField(source="device.name", read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = SmsMessage
        fields = ["id", "created_at", "direction", "kind", "month", "contract", "student", "student_name", "parent_name", "lead", "phone",
                  "recipient", "text", "parts", "status", "error", "delivery", "delivered_at", "detail", "taken_at", "sent_at", "device_name",
                  "created_by_name"]
        read_only_fields = fields

    def get_student_name(self, m):
        st = m.contract.student if m.contract_id else m.student
        return st.full_name if st else ""

    def get_parent_name(self, m):
        return str(m.parent) if m.parent_id else ""

    def get_created_by_name(self, m):
        return m.created_by.full_name if m.created_by_id and m.direction == SmsMessage.Direction.OUT else ""


class SmsMessageViewSet(AuditedModelViewSet):
    """Jurnal: ?dir=Chiquvchi|Kiruvchi&status=&known=0&from=&to=&q=&contract=&month=YYYY-MM. Yuborish: POST dues/ (preview: true — faqat hisob)."""

    section = "sms"
    branch_field = "branch"
    serializer_class = SmsMessageSerializer
    pagination_class = Pagination
    http_method_names = ["get", "post", "head", "options"]
    action_ops = {"dues": "a", "retry": "a", "cancel": "e", "cancel_all": "e", "summary": "v"}
    queryset = SmsMessage.objects.select_related("contract__student", "student", "parent", "device", "created_by")

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action not in ("list", "summary"):
            return qs
        p = self.request.query_params
        local = timezone.get_current_timezone()
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("delivery") in (sms.DELIVERED, sms.UNDELIVERED):
            qs = qs.filter(delivery=p["delivery"])
        elif p.get("delivery") == "unknown":
            qs = qs.filter(direction=SmsMessage.Direction.OUT, status=SmsMessage.State.SENT, delivery="")
        if p.get("dir") in SmsMessage.Direction.values:
            qs = qs.filter(direction=p["dir"])
        if p.get("known") == "0":
            qs = qs.filter(student__isnull=True, parent__isnull=True, contract__isnull=True)
        if d := _date(p.get("from")):
            qs = qs.filter(created_at__gte=datetime.datetime.combine(d, datetime.time.min, local))
        if d := _date(p.get("to")):
            qs = qs.filter(created_at__lt=datetime.datetime.combine(d + datetime.timedelta(days=1), datetime.time.min, local))
        if p.get("contract"):
            qs = qs.filter(contract_id=p["contract"])
        if p.get("month"):
            qs = qs.filter(month=_month(p["month"]))
        if q := (p.get("q") or "").strip():
            digits = "".join(c for c in q if c.isdigit())
            cond = (Q(contract__student__first_name__icontains=q) | Q(contract__student__last_name__icontains=q)
                    | Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q) | Q(text__icontains=q))
            if digits:
                cond |= Q(phone__contains=digits[-9:])
            qs = qs.filter(cond)
        return qs

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        sms.rematch(page)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def create(self, request, *args, **kwargs):
        raise MethodNotAllowed("POST")

    @action(detail=False, methods=["post"])
    def dues(self, request):
        """{contracts: [id], month: YYYY-MM, text, template, skip_sent: true, preview: false} — to'lov eslatmasi."""
        d = request.data
        ids = d.get("contracts") or []
        if not isinstance(ids, list) or not ids:
            raise serializers.ValidationError({"contracts": ["Talaba tanlanmagan"]})
        month = _month(d.get("month"))
        if d.get("preview"):
            return Response(sms.preview_dues(request.user, ids, month, d.get("text")))
        tpl = SmsTemplate.objects.filter(pk=d["template"], is_deleted=False).first() if d.get("template") else None
        res = sms.queue_dues(request.user, ids, month, d.get("text"), template=tpl, skip_sent=d.get("skip_sent", True) is not False)
        return Response(res, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        return Response(self.get_serializer(sms.retry(request.user, self.get_object())).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return Response(self.get_serializer(sms.cancel(request.user, self.get_object())).data)

    @action(detail=False, methods=["post"], url_path="cancel-all")
    def cancel_all(self, request):
        """Navbatdagi barcha SMS'ni bekor qilish (masalan, xato qolip bilan yuborilgan bo'lsa)."""
        return Response({"cancelled": sms.cancel_queued(request.user, super().get_queryset())})

    @action(detail=False)
    def summary(self, request):
        """Statistika (davr filtri bilan) + navbatda SMS kutayotgan telefonlar."""
        qs = self.get_queryset()
        devices = CallDevice.objects.filter(pk__in=qs.filter(status=SmsMessage.State.QUEUED).values("device"))
        return Response({**sms.stats(qs), "waiting_devices": [{"name": x.name, "last_seen_at": x.last_seen_at} for x in devices]})


# ---------- Avtomatik SMS qoidalari (2026-10-23) ----------


class SmsRuleSerializer(serializers.ModelSerializer):
    label = serializers.CharField(source="get_key_display", read_only=True)
    when = serializers.SerializerMethodField()
    placeholders = serializers.SerializerMethodField()
    default_text = serializers.SerializerMethodField()
    scheduled = serializers.SerializerMethodField()
    send_time = serializers.TimeField(format="%H:%M", input_formats=["%H:%M", "%H:%M:%S"], required=False, allow_null=True)

    class Meta:
        model = SmsRule
        fields = ["id", "branch", "key", "label", "when", "placeholders", "default_text", "scheduled", "enabled", "text", "send_time", "day",
                  "enabled_at", "last_run_on"]
        read_only_fields = ["branch", "key", "enabled_at", "last_run_on"]

    def get_when(self, r):
        return auto_sms.DEFAULTS[r.key]["when"]

    def get_placeholders(self, r):
        return [{"key": k, "label": sms.PLACEHOLDERS[k]} for k in auto_sms.DEFAULTS[r.key]["ph"]]

    def get_default_text(self, r):
        return auto_sms.DEFAULTS[r.key]["text"]

    def get_scheduled(self, r):
        return r.key in auto_sms.PLANNERS

    def validate_text(self, v):
        return auto_sms.check_rule_text(self.instance.key, v)

    def validate_day(self, v):
        if v is not None and not 1 <= v <= 28:
            raise serializers.ValidationError("Kun 1 dan 28 gacha bo'lsin")
        return v

    def validate(self, d):
        if (d.get("enabled") or (self.instance and self.instance.enabled)) and self.instance.key in auto_sms.PLANNERS:
            if not (d.get("send_time") or self.instance.send_time):
                raise serializers.ValidationError({"send_time": "Yuborish vaqtini kiriting"})
        return d


class SmsRuleViewSet(AuditedModelViewSet):
    """Avtomatik SMS qoidalari (har filialda 5 ta; ro'yxat so'ralganda yetishmaganlari o'chiq holda yaratiladi). Faqat o'qish va tahrirlash."""

    section = "sms"
    branch_field = "branch"
    queryset = SmsRule.objects.select_related("branch")
    serializer_class = SmsRuleSerializer
    http_method_names = ["get", "patch", "head", "options"]
    action_ops = {"preview": "v"}

    def list(self, request, *args, **kwargs):
        from apps.core.scoping import scope_branch
        from apps.references.models import Branch

        auto_sms.ensure_rules(scope_branch(Branch.objects.filter(is_deleted=False), request.user, "pk"))
        return super().list(request, *args, **kwargs)

    def perform_update(self, serializer):
        was = serializer.instance.enabled
        serializer.validated_data.setdefault("enabled", was)
        if serializer.validated_data["enabled"] and not was:
            serializer.validated_data["enabled_at"] = timezone.now()  # shundan oldingi voqealarga SMS ketmaydi
        super().perform_update(serializer)

    @action(detail=True)
    def preview(self, request, pk=None):
        """Qoida hozir ishlasa kimlarga nima ketardi (hech narsa yuborilmaydi)."""
        rule = self.get_object()
        out = auto_sms.preview(rule)
        out["runs_today"] = bool(rule.key in auto_sms.PLANNERS and rule.send_time and (rule.day is None or rule.day == timezone.localdate().day)
                                 and timezone.localtime().time() >= rule.send_time and rule.last_run_on != timezone.localdate())
        return Response(out)
