from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.exceptions import Conflict
from apps.core.pagination import Pagination
from apps.core.scoping import scope_branch
from apps.core.viewsets import AuditedModelViewSet
from apps.crm.views import default_branch
from apps.education.models import Contract
from apps.education.services import period_status

from . import pdf as certpdf
from . import services
from .models import Certificate


def pdf_response(content, filename, download=False):
    res = HttpResponse(content, content_type="application/pdf")
    res["Content-Disposition"] = f'{"attachment" if download else "inline"}; filename="{filename}"'
    res["Cache-Control"] = "private, no-store"
    return res


class CertificateSerializer(serializers.ModelSerializer):
    contract_number = serializers.IntegerField(source="contract.number", read_only=True, default=None)
    group_name = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default="")
    imported = serializers.SerializerMethodField()

    class Meta:
        model = Certificate
        fields = ["id", "number", "name", "course_name", "date", "branch", "student", "contract", "contract_number", "course", "group_name",
                  "created_by_name", "created_at", "imported", "source"]
        read_only_fields = ["number", "branch", "student", "contract", "course", "created_at", "source"]

    def get_group_name(self, c):
        g = c.contract.group if c.contract_id else None
        return f"{g.course.name} / #{g.number}" if g else ""

    def get_imported(self, c):
        return bool(c.legacy_id)

    def validate_name(self, v):
        v = certpdf.clean(v)
        if not 3 <= len(v) <= services.NAME_MAX:
            raise serializers.ValidationError(f"Ism familiya kamida 3, ko'pi bilan {services.NAME_MAX} belgi bo'lsin")
        return v

    def validate_course_name(self, v):
        v = certpdf.clean(v)
        if not 2 <= len(v) <= services.COURSE_MAX:
            raise serializers.ValidationError(f"Kurs nomi kamida 2, ko'pi bilan {services.COURSE_MAX} belgi bo'lsin")
        return v


class PreviewSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=services.NAME_MAX)
    course_name = serializers.CharField(max_length=services.COURSE_MAX)
    date = serializers.DateField()


class IssueItemSerializer(serializers.Serializer):
    contract = serializers.PrimaryKeyRelatedField(queryset=Contract.objects.select_related("student", "course", "branch"), required=False, allow_null=True)
    name = serializers.CharField(max_length=services.NAME_MAX)
    course_name = serializers.CharField(max_length=services.COURSE_MAX)
    date = serializers.DateField()
    force = serializers.BooleanField(required=False, default=False)
    rename_student = serializers.BooleanField(required=False, default=False)


class IssueSerializer(serializers.Serializer):
    items = IssueItemSerializer(many=True)
    branch = serializers.UUIDField(required=False, allow_null=True)


class CertificateViewSet(AuditedModelViewSet):
    """Sertifikatlar (bo'lim «certificates»). Ro'yxat: ?q= (ism, kurs, raqam), ?course=, ?year=, ?from=, ?to=. Sahifalangan.

    Berish: `prefill` (shartnoma/guruh bo'yicha tayyor qiymatlar) → `preview` (PDF ko'rinishi) → `issue` (raqam beriladi). PDF saqlanmaydi: `pdf` har safar yasaydi."""

    section = "certificates"
    queryset = Certificate.objects.select_related("created_by", "contract__group__course")
    serializer_class = CertificateSerializer
    branch_field = "branch"
    pagination_class = Pagination
    check_usage_on_delete = False
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    action_ops = {"prefill": "v", "pdf": "v", "summary": "v", "preview": "a", "issue": "a"}

    def create(self, request, *args, **kwargs):  # berish faqat `issue` orqali (raqam, takror tekshiruvi)
        raise Conflict("Sertifikatni «Sertifikat berish» tugmasi orqali bering")

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params
        if p.get("q"):
            q = p["q"].strip()
            cond = Q(name__icontains=q) | Q(course_name__icontains=q)
            if q.lstrip("№# ").isdigit():
                cond |= Q(number=int(q.lstrip("№# ")))
            qs = qs.filter(cond)
        if p.get("course"):
            qs = qs.filter(course_name__iexact=p["course"])
        if p.get("year", "").isdigit():
            qs = qs.filter(date__year=int(p["year"]))
        if p.get("from"):
            qs = qs.filter(date__gte=p["from"])
        if p.get("to"):
            qs = qs.filter(date__lte=p["to"])
        if p.get("student"):
            qs = qs.filter(student=p["student"])
        return qs

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Raqamlash holati: jami, keyingi raqam, shablon o'rnatilganmi."""
        missing = certpdf.missing_assets()
        return Response({"total": self.get_queryset().count(), "next_number": services.next_number(), "assets_ok": not missing, "assets_missing": missing})

    @action(detail=False, methods=["get"])
    def prefill(self, request):
        """Tayyor qiymatlar: ?contracts=id,id yoki ?group=id (guruhdagi hamma shartnoma). Har qatorda talabaning avvalgi sertifikatlari ham bor."""
        p = request.query_params
        qs = scope_branch(Contract.objects.select_related("student", "course", "group__course"), request.user, "branch")
        if p.get("group"):
            qs = qs.filter(group=p["group"])
        elif p.get("contracts"):
            qs = qs.filter(pk__in=[x for x in p["contracts"].split(",") if x][:services.MAX_ITEMS])
        else:
            raise serializers.ValidationError({"detail": "Shartnoma yoki guruhni ko'rsating"})
        today = timezone.localdate()
        contracts = list(qs)
        certs = {}
        for c in Certificate.objects.filter(student__in=[c.student_id for c in contracts]).order_by("number"):
            certs.setdefault(c.student_id, []).append({"number": c.number, "date": c.date.isoformat(), "name": c.name, "course_name": c.course_name,
                                                       "course": str(c.course_id or ""), "source": c.source})
        rows = []
        for c in contracts:
            st = c.student
            rows.append({
                "contract": str(c.pk), "contract_number": c.number, "student": str(st.pk), "student_name": st.full_name, "name": services.default_name(st),
                "course": str(c.course_id), "course_name": c.course.name, "group_name": f"{c.group.course.name} / #{c.group.number}",
                "status": period_status(c.start_date, c.end_date, today), "start_date": c.start_date.isoformat(),
                "end_date": c.end_date.isoformat() if c.end_date else None, "stop_reason": c.stop_reason, "date": today.isoformat(),
                "existing": certs.get(st.pk, []),
            })
        order = {"Faol": 0, "Nofaol": 1, "Rejada": 2}
        rows.sort(key=lambda r: (order.get(r["status"], 3), r["name"].lower()))
        return Response(rows)

    @action(detail=False, methods=["post"])
    def preview(self, request):
        """Ko'rib chiqish PDF'i: raqam hali berilmagan («№ ___») — raqam «Tasdiqlash» bosilganda beriladi."""
        s = PreviewSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            content = certpdf.build(None, d["name"], d["course_name"], d["date"])
        except certpdf.AssetsMissing as e:
            raise Conflict(str(e)) from e
        return pdf_response(content, "Sertifikat_korish.pdf")

    @action(detail=False, methods=["post"])
    def issue(self, request):
        """Sertifikat(lar)ni berish: raqamlar shu yerda, ketma-ket beriladi."""
        s = IssueSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        missing = certpdf.missing_assets()
        if missing:
            raise Conflict(f"Sertifikat shabloni o'rnatilmagan ({', '.join(missing)}), shuning uchun raqam berilmadi")
        branch = default_branch(request.user, s.validated_data.get("branch")) if any(not i.get("contract") for i in s.validated_data["items"]) else None
        try:
            created = services.issue(request.user, s.validated_data["items"], branch=branch)
        except services.Duplicates as d:
            return Response({"detail": "Bu talabaga shu kurs bo'yicha sertifikat avval berilgan", "code": "duplicate", "duplicates": d.rows}, status=status.HTTP_409_CONFLICT)
        return Response(CertificateSerializer(created, many=True, context=self.get_serializer_context()).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        c = self.get_object()
        try:
            content = services.pdf_bytes(c)
        except certpdf.AssetsMissing as e:
            raise Conflict(str(e)) from e
        return pdf_response(content, services.pdf_name(c), download=request.query_params.get("download") == "1")
