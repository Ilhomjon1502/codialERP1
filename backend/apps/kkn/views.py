"""KKN API. Agent uchun (sessiyasiz, `Authorization: Device <token>`) va menejer paneli uchun (ERP sessiyasi, bo'lim `kkn`).
Agent shartnomasi: KKN/docs/api.md."""

import datetime
import re

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.core import audit
from apps.core.models import Status
from apps.core.permissions import SectionPermission
from apps.core.scoping import scope_branch
from apps.core.viewsets import AuditedModelViewSet, BranchScopedSerializerMixin

from . import services
from .models import Command, Device, KknSettings

# ---------- Agent uchun ----------


def _device(request):
    auth = request.headers.get("Authorization", "")
    return services.device_by_token(auth[7:].strip()) if auth.startswith("Device ") else None


def _err(e):
    return Response({"detail": e.detail, "code": e.code}, status=e.status)


class AgentAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def authed(self, request):
        """(kompyuter, xato javobi). Token noto'g'ri → 401; menejer o'chirib qo'ygan → 403."""
        device = _device(request)
        if not device:
            return None, Response({"detail": "Kompyuter ulanmagan", "code": "device_unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
        if device.status != Status.ACTIVE or device.is_deleted:
            return None, Response({"detail": "Kompyuter o'chirib qo'yilgan", "code": "device_disabled"}, status=status.HTTP_403_FORBIDDEN)
        return device, None


class PairView(AgentAPIView):
    """POST {code, agent_version, machine_id, hostname, os, model, serial} → {token, device, settings, server_time}."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        try:
            device, token = services.pair(request.data.get("code"), request.data)
        except services.AgentError as e:
            return _err(e)
        return Response({"token": token, "settings": services.agent_settings(KknSettings.get(), device), "server_time": services.iso(timezone.now()),
                         "device": {"id": str(device.pk), "code": device.code, "name": device.name or device.code, "branch": device.branch.name}})


class IngestView(AgentAPIView):
    def post(self, request):
        device, err = self.authed(request)
        if err:
            return err
        try:
            return Response(services.ingest(device, request.data))
        except services.AgentError as e:
            return _err(e)


class PingView(AgentAPIView):
    def get(self, request):
        device, err = self.authed(request)
        if err:
            return err
        return Response({"code": device.code, "server_time": services.iso(timezone.now())})


class CommandAckView(AgentAPIView):
    """POST {status: done|failed|expired|ignored, detail, at}."""

    def post(self, request, pk):
        device, err = self.authed(request)
        if err:
            return err
        try:
            cmd = services.ack(device, pk, request.data.get("status"), request.data.get("detail"))
        except services.AgentError as e:
            return _err(e)
        return Response({"id": str(cmd.pk), "state": cmd.state})


# ---------- Menejer paneli ----------


class DeviceSerializer(BranchScopedSerializerMixin, serializers.ModelSerializer):
    paired = serializers.SerializerMethodField()
    online = serializers.SerializerMethodField()
    pair_code = serializers.SerializerMethodField()

    class Meta:
        model = Device
        fields = ["id", "code", "name", "branch", "status", "paired", "paired_at", "online", "last_seen_at", "agent_version", "hostname", "os",
                  "model_name", "serial", "boot_time", "state", "state_at", "at_center", "pair_code", "pair_expires_at"]
        read_only_fields = ["paired_at", "last_seen_at", "agent_version", "hostname", "os", "model_name", "serial", "boot_time", "state", "state_at",
                            "at_center", "pair_expires_at"]

    def validate_code(self, v):
        code = services.normalize_code(v)
        qs = Device.objects.filter(code=code)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Bunday kodli kompyuter bor")
        return code

    def get_paired(self, d):
        return bool(d.token_hash)

    def get_online(self, d):
        return services.is_online(d, self.context.get("cfg") or KknSettings.get())

    def get_pair_code(self, d):
        return d.pair_code if d.pair_code and d.pair_expires_at and d.pair_expires_at > timezone.now() else ""


class CommandSerializer(serializers.ModelSerializer):
    device_code = serializers.CharField(source="device.code", read_only=True)
    type_label = serializers.CharField(source="get_type_display", read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Command
        fields = ["id", "device", "device_code", "type", "type_label", "args", "state", "created_at", "created_by_name", "expires_at", "sent_at",
                  "acked_at", "detail"]

    def get_created_by_name(self, c):
        return c.created_by.full_name if c.created_by_id else ""


class DeviceViewSet(AuditedModelViewSet):
    section = "kkn"
    branch_field = "branch"
    queryset = Device.objects.select_related("branch")
    serializer_class = DeviceSerializer
    action_ops = {"pair_code": "a", "command": "e"}
    check_usage_on_delete = False

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "cfg": KknSettings.get()}

    def perform_create(self, serializer):
        super().perform_create(serializer)
        if not serializer.instance.name:
            serializer.instance.name = serializer.instance.code
            serializer.instance.save(update_fields=["name", "updated_at"])
        services.new_pair_code(serializer.instance)

    @action(detail=True, methods=["post"], url_path="pair-code")
    def pair_code(self, request, pk=None):
        """Yangi ulash kodi (eski token bekor bo'ladi)."""
        d = self.get_object()
        services.new_pair_code(d)
        audit.record(request.user, "update", "Kompyuter", str(d.pk), d.code, detail="Yangi ulash kodi yaratildi (eski token bekor)")
        return Response(self.get_serializer(d).data)

    @action(detail=True, methods=["post"])
    def command(self, request, pk=None):
        """POST {type, args} — shu kompyuterga buyruq."""
        cmd = services.create_command(request.user, self.get_object(), request.data.get("type"), request.data.get("args"))
        return Response(CommandSerializer(cmd).data, status=status.HTTP_201_CREATED)


class PanelAPIView(APIView):
    permission_classes = [SectionPermission]
    section = "kkn"


class CommandListCreateView(PanelAPIView):
    """GET /kkn/commands/?device=<id>&limit=50 — so'nggi buyruqlar (jurnal).
    POST {type, args, all: true | device_ids: […]} — bir nechta kompyuterga bir vaqtda buyruq (masalan hammasini o'chirish)."""

    def get(self, request):
        services.expire_commands()
        qs = Command.objects.select_related("device", "created_by").filter(device__in=scope_branch(Device.objects.all(), request.user, "branch"))
        if request.query_params.get("device"):
            qs = qs.filter(device_id=request.query_params["device"])
        raw = request.query_params.get("limit", "50")
        limit = min(max(int(raw), 1), 200) if raw.isdigit() else 50
        return Response(CommandSerializer(qs[:limit], many=True).data)

    def post(self, request):
        devices = scope_branch(Device.objects.filter(status=Status.ACTIVE).exclude(token_hash=""), request.user, "branch")
        if request.data.get("all") is not True:
            ids = request.data.get("device_ids")
            if not isinstance(ids, list) or not ids:
                raise serializers.ValidationError({"device_ids": "Kompyuterlarni tanlang yoki all: true yuboring"})
            devices = devices.filter(pk__in=ids)
        created, skipped = services.bulk_command(request.user, list(devices), request.data.get("type"), request.data.get("args"))
        return Response({"created": CommandSerializer(created, many=True).data, "skipped": skipped}, status=status.HTTP_201_CREATED)


class CommandCancelView(PanelAPIView):
    def post(self, request, pk):
        cmd = get_object_or_404(Command.objects.select_related("device"), pk=pk, device__in=scope_branch(Device.objects.all(), request.user, "branch"))
        return Response(CommandSerializer(services.cancel_command(request.user, cmd)).data)


class SettingsSerializer(serializers.ModelSerializer):
    exit_password = serializers.CharField(write_only=True, required=False, min_length=4, max_length=64)
    exit_password_set = serializers.SerializerMethodField()

    class Meta:
        model = KknSettings
        fields = ["interval_s", "screenshot_enabled", "screenshot_interval_s", "center_ssids", "center_bssids", "center_lat", "center_lon",
                  "center_radius_m", "battery_alert_percent", "offline_minutes", "outage_min_devices", "retention_days", "auto_shutdown",
                  "latest_version", "min_version", "exit_password", "exit_password_set", "updated_at"]
        read_only_fields = ["updated_at"]
        extra_kwargs = {"interval_s": {"min_value": 10, "max_value": 600}, "screenshot_interval_s": {"max_value": 3600},
                        "center_radius_m": {"min_value": 50, "max_value": 5000}, "battery_alert_percent": {"min_value": 1, "max_value": 50},
                        "offline_minutes": {"min_value": 1, "max_value": 120}, "outage_min_devices": {"min_value": 2, "max_value": 50},
                        "retention_days": {"min_value": 7, "max_value": 730}}

    def get_exit_password_set(self, s):
        return bool(s.exit_password)

    def _list(self, v, name):
        if not isinstance(v, list) or len(v) > 20 or not all(isinstance(x, str) and 0 < len(x) <= 64 for x in v):
            raise serializers.ValidationError(f"{name}: matnlar ro'yxati bo'lsin (20 tagacha)")
        return [x.strip() for x in v]

    def validate_center_ssids(self, v):
        return self._list(v, "Wi-Fi nomlari")

    def validate_center_bssids(self, v):
        return self._list(v, "BSSID lar")

    def validate_auto_shutdown(self, v):
        if not isinstance(v, dict):
            raise serializers.ValidationError("Obyekt bo'lsin")
        t = v.get("time", "21:30")
        days, skip = v.get("days", [1, 2, 3, 4, 5, 6, 7]), v.get("skip_date")
        if not isinstance(t, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise serializers.ValidationError("Vaqt HH:MM ko'rinishida bo'lsin. Namuna: 21:30")
        if not isinstance(days, list) or not days or not all(isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7 for d in days):
            raise serializers.ValidationError("Hafta kunlari 1 (dushanba) dan 7 (yakshanba) gacha sonlar ro'yxati bo'lsin")
        if skip is not None:
            try:
                datetime.date.fromisoformat(skip)
            except (TypeError, ValueError):
                raise serializers.ValidationError("«Bugun o'chirmaslik» sanasi YYYY-MM-DD bo'lsin") from None
        return {"enabled": v.get("enabled") is True, "time": t, "days": sorted(set(days)), "skip_date": skip}

    def validate_latest_version(self, v):
        if not re.fullmatch(r"\d+\.\d+\.\d+", v):
            raise serializers.ValidationError("Versiya 1.2.3 ko'rinishida bo'lsin")
        return v

    validate_min_version = validate_latest_version

    def update(self, instance, validated):
        raw = validated.pop("exit_password", None)
        if raw:
            services.set_exit_password(instance, raw)
        return super().update(instance, validated)


class SettingsView(PanelAPIView):
    """GET /kkn/settings/ (ko'rish), PUT/PATCH (tahrir). Parol faqat yoziladi, javobda `exit_password_set` (bor/yo'q)."""

    def get(self, request):
        return Response(SettingsSerializer(KknSettings.get()).data)

    def put(self, request):
        cfg = KknSettings.get()
        before = audit.snapshot(cfg)
        ser = SettingsSerializer(cfg, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        obj = ser.save(updated_by=request.user)
        audit.log_update(request.user, obj, before, detail="KKN sozlamalari" + (" (agent paroli o'zgardi)" if "exit_password" in request.data else ""))
        return Response(SettingsSerializer(obj).data)

    patch = put
