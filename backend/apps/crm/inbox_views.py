"""Kiruvchi lidlar API (Instagram/Facebook/sayt): faqat Admin, Bosh menejer va Administrator+Hisobchi."""

import hmac

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, serializers
from rest_framework import status as http
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet

from apps.calls.services import normalize
from apps.core.pagination import Pagination

from . import inbox, outcomes, site_sync
from .models import InboxLead, Lead


class InboxPermission(BasePermission):
    message = "Bu bo'lim faqat Bosh menejer, Administrator+Hisobchi va Marketolog uchun"

    def has_permission(self, request, view):
        return inbox.allowed(request.user)


class InboxSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    notes = serializers.SerializerMethodField()
    known = serializers.SerializerMethodField()
    lead_name = serializers.SerializerMethodField()
    calls = serializers.SerializerMethodField()
    outcome_label = serializers.SerializerMethodField()
    has_contract = serializers.SerializerMethodField()
    has_payment = serializers.SerializerMethodField()

    class Meta:
        model = InboxLead
        fields = ["id", "kind", "name", "phone", "course_name", "info", "received_at", "status", "status_label", "outcome", "outcome_label", "callback_at", "lead", "lead_name",
                  "notes", "known", "calls", "has_contract", "has_payment"]

    def get_has_contract(self, o):
        return bool(getattr(o, "has_contract", False))

    def get_has_payment(self, o):
        return bool(getattr(o, "has_payment", False))

    def get_outcome_label(self, o):
        """Faqat gaplashib tanlangan holat (yangi/bog'langan lidlarda bo'sh — ular holati yozuv holatidan ma'lum)."""
        return outcomes.LABEL.get(o.outcome, "") if o.status in (InboxLead.Status.CALLBACK, InboxLead.Status.REJECTED) else ""

    def get_calls(self, o):
        return (self.context.get("calls") or {}).get(o.pk)

    def get_notes(self, o):
        return [{"id": str(n.pk), "comment": n.comment, "by": str(n.created_by) if n.created_by else "", "at": n.created_at} for n in o.notes.all()]

    def get_known(self, o):
        return (self.context.get("known") or {}).get(o.phone)

    def get_lead_name(self, o):
        return o.lead.student.full_name if o.lead_id else ""


class InboxLeadViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, GenericViewSet):
    permission_classes = [InboxPermission]
    serializer_class = InboxSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return inbox.with_deal(InboxLead.objects.select_related("lead__student", "branch").prefetch_related("notes__created_by"))

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["known"] = getattr(self, "_known", {})
        ctx["calls"] = getattr(self, "_calls", {})
        return ctx

    def _prepare(self, rows):
        self._known = inbox.known_map({o.phone for o in rows})
        self._calls = inbox.calls_map(rows)

    @staticmethod
    def _search(qs, p):
        """Manba va qidiruv filtri (ro'yxat va kategoriya sonlari uchun bir xil)."""
        if p.get("kind"):
            qs = qs.filter(kind=p["kind"])
        for word in str(p.get("search", "")).split():
            qs = qs.filter(Q(name__icontains=word) | Q(phone__contains=word) | Q(course_name__icontains=word))
        return qs

    def list(self, request, *args, **kwargs):
        p, qs = request.query_params, self.get_queryset()
        st = p.get("status") or "open"
        if st == "open":
            qs = qs.filter(status__in=[InboxLead.Status.NEW, InboxLead.Status.CALLBACK])
        elif st != "all":
            qs = qs.filter(status=st)
        qs = self._search(qs, p)
        codes = [c for c in str(p.get("outcome", "")).split(",") if c]
        if codes and st in (InboxLead.Status.CALLBACK, InboxLead.Status.REJECTED):
            qs = inbox.filter_outcomes(qs, st, codes)
        elif codes and st == InboxLead.Status.LINKED:
            qs = inbox.filter_deal(qs, codes)
        qs = qs.order_by("callback_at", "-received_at") if st == InboxLead.Status.CALLBACK else qs.order_by("-received_at")
        page = self.paginate_queryset(qs)
        self._prepare(page)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        return Response(inbox.summary())

    @action(detail=False, methods=["get"])
    def categories(self, request):
        """«Qayta aloqa», «Lidga qo'shilgan» va «Yopilgan» tablaridagi kategoriyalar soni."""
        return Response(inbox.categories(self._search(InboxLead.objects.all(), request.query_params)))

    @action(detail=False, methods=["get"])
    def due(self, request):
        """Bosh sahifa: yangilar va qayta aloqa vaqti kelganlar (oxirgi 30 tasi)."""
        now = timezone.now()
        qs = self.get_queryset()
        due = list(qs.filter(status=InboxLead.Status.CALLBACK, callback_at__lte=now).order_by("callback_at")[:30])
        new = list(qs.filter(status=InboxLead.Status.NEW).order_by("-received_at")[:30])
        self._prepare(due + new)
        ser = lambda rows: self.get_serializer(rows, many=True).data  # noqa: E731
        return Response({"summary": inbox.summary(now), "due": ser(due), "new": ser(new)})

    def _item_response(self, item):
        item = self.get_queryset().get(pk=item.pk)
        self._prepare([item])
        return Response(self.get_serializer(item).data)

    @action(detail=True, methods=["post"])
    def talk(self, request, pk=None):
        """{comment, callback_at} yoki {comment, close: true}."""
        item = self.get_object()
        at = None
        if request.data.get("callback_at"):
            f = serializers.DateTimeField()
            try:
                at = f.to_internal_value(request.data["callback_at"])
            except serializers.ValidationError:
                raise ValidationError({"callback_at": "Sana va vaqt noto'g'ri"}) from None
        inbox.talk(request.user, item, request.data.get("comment"), callback_at=at, close=bool(request.data.get("close")),
                   outcome=str(request.data.get("outcome") or ""))
        return self._item_response(item)

    @action(detail=False, methods=["get"])
    def outcomes(self, request):
        """«Gaplashdim» formasi uchun hisobot holatlari: qayta aloqada va yopishda tanlanadiganlar."""
        return Response({"callback": outcomes.options(outcomes.CALLBACK_OUTCOMES), "close": outcomes.options(outcomes.CLOSE_OUTCOMES)})

    @action(detail=True, methods=["post"])
    def link(self, request, pk=None):
        """{lead: <lid ID>} — haqiqiy lid yaratilgach (yoki bazadagi lidga) bog'laydi."""
        item = self.get_object()
        lead = Lead.objects.select_related("student").filter(pk=request.data.get("lead")).first()
        if not lead:
            raise ValidationError({"lead": "Lid topilmadi"})
        inbox.link(request.user, item, lead)
        return self._item_response(item)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        item = self.get_object()
        inbox.reopen(request.user, item)
        return self._item_response(item)


class SiteIngestView(APIView):
    """Saytdagi forma serveridan: POST {name, phone, course, message} + sarlavha `X-Inbox-Key` (deploy/.env: INBOX_SITE_KEY)."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        key = settings.INBOX_SITE_KEY
        if not key or not hmac.compare_digest(str(request.headers.get("X-Inbox-Key", "")), key):
            return Response({"detail": "Kalit noto'g'ri"}, status=http.HTTP_403_FORBIDDEN)
        phone = normalize(str(request.data.get("phone", "")))
        if not phone:
            return Response({"phone": ["Telefon 9 raqamdan iborat bo'lsin"]}, status=http.HTTP_400_BAD_REQUEST)
        # Saytning ariza ID'si («site:<id>») — holat o'zgarganda sayt shu ID bo'yicha topadi (idempotent: qayta yuborilsa takror yozuv ochilmaydi)
        ext = str(request.data.get("id", ""))
        ext = ext if site_sync.EXTERNAL_ID.match(ext) else None
        item, created = inbox.add(InboxLead.Kind.SITE, phone=phone, name=str(request.data.get("name", "")), course_name=str(request.data.get("course", "")),
                                  info=str(request.data.get("message", "")), external_id=ext)
        return Response({"ok": True, "created": created}, status=http.HTTP_201_CREATED if created else http.HTTP_200_OK)
