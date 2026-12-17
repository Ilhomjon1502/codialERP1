"""KKN servislari: ulash, agent ma'lumotini qabul qilish (tozalash va idempotent saqlash), buyruqlar, markaz hisobi.
Agent ↔ server shartnomasi: `KKN/docs/api.md`. Agentdan kelgan hamma narsa ishonchsiz: faqat ma'lum maydonlar, tur va oraliq tekshiruvi bilan olinadi."""

import base64
import datetime
import hashlib
import json
import math
import secrets
import uuid

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.exceptions import ValidationError

from apps.core import audit
from apps.core.models import Status

from .models import CODE_RE, AppUsage, Command, Device, Event, KknSettings, Sample, Software

PAIR_MINUTES = 60
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # O/0, I/1 yo'q — qo'lda terish oson
COMMAND_TTL = datetime.timedelta(minutes=10)
SKEW_LIMIT_S = 300  # agent soati serverdan 5 daqiqadan ko'p farq qilsa, vaqtlar tuzatiladi
ONLINE_FACTOR = 3  # oxirgi aloqadan beri 3 × interval o'tmagan bo'lsa — onlayn
LIMITS = {"samples": 200, "usage": 500, "software": 2000, "events": 200}
# Agent yuboradigan hodisalar. `software_installed/removed` ni **server** o'zi farqdan yaratadi.
AGENT_EVENTS = {"agent_started", "agent_stopped", "boot", "shutdown", "power_lost", "power_restored", "usb_inserted", "usb_removed",
                "locked", "unlocked", "command_done", "tamper"}
ACK_STATES = {"done": Command.State.DONE, "failed": Command.State.FAILED, "expired": Command.State.EXPIRED, "ignored": Command.State.IGNORED}
FINAL_STATES = {Command.State.DONE, Command.State.FAILED, Command.State.EXPIRED, Command.State.IGNORED, Command.State.CANCELLED}


class AgentError(Exception):
    """Agentga `{detail, code}` shaklida qaytadigan xato (shartnoma: api.md §1)."""

    def __init__(self, status, code, detail):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def iso(dt):
    return dt.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


# ---------- Tozalash yordamchilari ----------


def _d(v):
    return v if isinstance(v, dict) else {}


def _str(v, n):
    return v.strip()[:n] if isinstance(v, str) else None


def _bool(v):
    return v if isinstance(v, bool) else None


def _num(v, lo, hi, cast=int):
    if v is None or isinstance(v, bool):
        return None
    try:
        x = cast(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if lo <= x <= hi else None  # NaN taqqoslashda False beradi


def _clean(d):
    return {k: v for k, v in d.items() if v is not None}


def _dt(v):
    if not isinstance(v, str):
        return None
    try:
        dt = parse_datetime(v)
    except ValueError:
        return None
    if dt is None:
        return None
    return timezone.make_aware(dt, datetime.UTC) if timezone.is_naive(dt) else dt


def _date(v):
    if not isinstance(v, str) or len(v) != 10:
        return None
    try:
        return parse_date(v)
    except ValueError:  # masalan 2020-13-45
        return None


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except (ValueError, AttributeError, TypeError):
        return None


def clean_sample(raw):
    """Bitta namuna → (vaqt, tozalangan dict) yoki None."""
    raw = _d(raw)
    ts = _dt(raw.get("ts"))
    if not ts:
        return None
    b, s, n, loc, u, a = (_d(raw.get(k)) for k in ("battery", "system", "net", "location", "user", "active"))
    out = {
        "battery": _clean({"percent": _num(b.get("percent"), 0, 100), "charging": _bool(b.get("charging")), "ac": _bool(b.get("ac")),
                           "minutes_left": _num(b.get("minutes_left"), 0, 100_000), "health_percent": _num(b.get("health_percent"), 0, 100)}),
        "system": _clean({"cpu": _num(s.get("cpu"), 0, 100), "ram_used_percent": _num(s.get("ram_used_percent"), 0, 100),
                          "ram_total_mb": _num(s.get("ram_total_mb"), 0, 10_000_000), "disk_free_gb": _num(s.get("disk_free_gb"), 0, 1e6, float),
                          "disk_total_gb": _num(s.get("disk_total_gb"), 0, 1e6, float), "uptime_s": _num(s.get("uptime_s"), 0, 10**9),
                          "defender": _str(s.get("defender"), 16), "updates_pending": _num(s.get("updates_pending"), 0, 10_000)}),
        "net": _clean({"ssid": _str(n.get("ssid"), 64), "bssid": _str(n.get("bssid"), 20), "signal": _num(n.get("signal"), 0, 100),
                       "ip": _str(n.get("ip"), 45)}),
        "location": _clean({"lat": _num(loc.get("lat"), -90, 90, float), "lon": _num(loc.get("lon"), -180, 180, float),
                            "accuracy_m": _num(loc.get("accuracy_m"), 0, 1e6, float),
                            "at": iso(_dt(loc.get("at")))}),
        "user": _clean({"name": _str(u.get("name"), 64), "idle_s": _num(u.get("idle_s"), 0, 10**8),
                        "session": u.get("session") if u.get("session") in ("active", "locked", "none") else None}),
        "active": _clean({"process": _str(a.get("process"), 100), "title": _str(a.get("title"), 200)}),
    }
    if not ("lat" in out["location"] and "lon" in out["location"]):
        out["location"] = {}
    return ts, {k: v for k, v in out.items() if v}


# ---------- Markaz ----------


def _distance_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6_371_000 * 2 * math.asin(math.sqrt(a))


def calc_at_center(data, cfg):
    """True — markazda, False — markazdan tashqarida, None — noma'lum.
    Joylashuv (markaz koordinatasi sozlangan bo'lsa) hal qiluvchi. Wi-Fi nomi faqat «markazda» ni tasdiqlaydi: telefon hotspotida bo'lish tashqarida degani emas."""
    loc = _d(data.get("location"))
    if cfg.center_lat is not None and cfg.center_lon is not None and "lat" in loc:
        return _distance_m(cfg.center_lat, cfg.center_lon, loc["lat"], loc["lon"]) <= max(cfg.center_radius_m, loc.get("accuracy_m", 0) or 0)
    net = _d(data.get("net"))
    ssids = {s.strip().lower() for s in cfg.center_ssids if isinstance(s, str)}
    bssids = {s.strip().upper() for s in cfg.center_bssids if isinstance(s, str)}
    if (net.get("ssid", "").lower() in ssids and net.get("ssid")) or (net.get("bssid", "").upper() in bssids and net.get("bssid")):
        return True
    return None


def is_online(device, cfg, now=None):
    if not device.last_seen_at:
        return False
    return ((now or timezone.now()) - device.last_seen_at).total_seconds() <= ONLINE_FACTOR * cfg.interval_s


# ---------- Ulash ----------


def normalize_code(v):
    code = (v or "").strip().upper() if isinstance(v, str) else ""
    if not CODE_RE.match(code):
        raise ValidationError({"code": "Kod «C» harfi va raqamdan iborat bo'lsin. Namuna: C1, C12"})
    return code


def new_pair_code(device):
    """Bir martalik ulash kodi (8 belgi, 60 daqiqa). Eski token bekor bo'ladi — agent qayta ulanadi."""
    device.pair_code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
    device.pair_expires_at = timezone.now() + datetime.timedelta(minutes=PAIR_MINUTES)
    device.token_hash = ""
    device.save(update_fields=["pair_code", "pair_expires_at", "token_hash", "updated_at"])
    return device.pair_code


@transaction.atomic
def pair(code, info):
    """Agent kodni yuboradi → doimiy token oladi (faqat shu javobda ko'rinadi)."""
    info = _d(info)
    code = (code or "").strip().upper().replace(" ", "").replace("-", "") if isinstance(code, str) else ""
    device = (Device.objects.select_for_update().select_related("branch")
              .filter(pair_code=code, pair_expires_at__gt=timezone.now(), status=Status.ACTIVE).first() if len(code) == 8 else None)
    if not device:
        raise AgentError(400, "pair_invalid", "Kod noto'g'ri yoki muddati o'tgan")
    token = secrets.token_urlsafe(32)
    now = timezone.now()
    device.token_hash, device.pair_code, device.pair_expires_at = _hash(token), "", None
    device.paired_at = device.last_seen_at = now
    device.agent_version = _str(info.get("agent_version"), 20) or ""
    device.machine_id = _str(info.get("machine_id"), 64) or ""
    device.hostname = _str(info.get("hostname"), 100) or ""
    device.os = _str(info.get("os"), 100) or ""
    device.model_name = _str(info.get("model"), 100) or ""
    device.serial = _str(info.get("serial"), 64) or ""
    device.software_hash = ""
    device.save()
    return device, token


def device_by_token(token):
    """Token bo'yicha kompyuter (holatidan qat'i nazar — `device_disabled` ni chaqiruvchi ajratadi)."""
    if not token:
        return None
    return Device.objects.select_related("branch").filter(token_hash=_hash(token)).first()


def agent_settings(cfg, device):
    return {
        "interval_s": cfg.interval_s,
        "software_hash": device.software_hash,
        "screenshot": {"enabled": cfg.screenshot_enabled, "interval_s": cfg.screenshot_interval_s},
        "exit_password": cfg.exit_password or None,
        "latest_version": cfg.latest_version,
        "min_version": cfg.min_version,
        "update_url": "",  # E6b da to'ldiriladi
    }


def set_exit_password(cfg, raw):
    salt, iters = secrets.token_bytes(16), 200_000
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode(), salt, iters)
    cfg.exit_password = {"algo": "pbkdf2_sha256", "iter": iters, "salt": base64.b64encode(salt).decode(), "hash": base64.b64encode(digest).decode()}


# ---------- Ma'lumot qabul qilish ----------


def _check_machine(device, agent, now):
    """Token boshqa kompyuterga ko'chirilgan bo'lsa (MachineGuid boshqa) — rad etiladi va `tamper` hodisasi yoziladi."""
    machine = _str(agent.get("machine_id"), 64)
    if not machine:
        return
    if not device.machine_id:
        device.machine_id = machine
        return
    if machine != device.machine_id:
        recent = Event.objects.filter(device=device, type="tamper", ts__gte=now - datetime.timedelta(minutes=10)).exists()
        if not recent:
            Event.objects.create(device=device, uid=uuid.uuid4(), ts=now, type="tamper", data={"what": "machine_mismatch"})
        raise AgentError(403, "machine_mismatch", "Token boshqa kompyuterga tegishli")


def _store_usage(device, raw, now):
    best = {}
    today = (now + datetime.timedelta(days=1)).date()
    for u in raw:
        u = _d(u)
        day = _date(u.get("day"))
        app, sec = _str(u.get("app"), 100), _num(u.get("seconds"), 0, 86_400)
        if not day or day > today or not app or sec is None:
            continue
        best[(day, app)] = max(sec, best.get((day, app), 0))
    if not best:
        return 0
    existing = {(x.day, x.app): x for x in AppUsage.objects.filter(device=device, day__in={d for d, _ in best})}
    new, upd = [], []
    for (day, app), sec in best.items():
        row = existing.get((day, app))
        if row is None:
            new.append(AppUsage(device=device, day=day, app=app, seconds=sec))
        elif sec > row.seconds:  # jami faqat o'sadi: eski paket kech kelsa ham pasaytirmaydi
            row.seconds = sec
            upd.append(row)
    AppUsage.objects.bulk_create(new, ignore_conflicts=True)
    AppUsage.objects.bulk_update(upd, ["seconds"])
    return len(best)


def _sync_software(device, sw, now):
    """Ro'yxatni bazadagi bilan solishtiradi: yangi/o'chirilgan dasturlar uchun hodisa yaratadi (birinchi yuborish — asos, hodisasiz)."""
    sw = _d(sw)
    raw_items = sw.get("items")
    if not isinstance(raw_items, list):
        return False
    new_hash = _str(sw.get("hash"), 40) or ""
    current = {(s.name, s.version): s for s in device.software.all()}
    if new_hash and new_hash == device.software_hash and current:
        return False
    first = not current
    seen, create, update, events = set(), [], [], []
    for it in raw_items:
        it = _d(it)
        name, version = _str(it.get("name"), 200), _str(it.get("version"), 60) or ""
        if not name or (name, version) in seen:
            continue
        seen.add((name, version))
        publisher, installed = _str(it.get("publisher"), 120) or "", _str(it.get("installed"), 20) or ""
        row = current.get((name, version))
        if row is None:
            create.append(Software(device=device, name=name, version=version, publisher=publisher, installed=installed, first_seen=now, last_seen=now))
            if not first:
                events.append(("software_installed", {"name": name, "version": version}))
        else:
            if row.removed_at is not None and not first:
                events.append(("software_installed", {"name": name, "version": version}))
            row.last_seen, row.removed_at, row.publisher, row.installed = now, None, publisher, installed
            update.append(row)
    for key, row in current.items():
        if key not in seen and row.removed_at is None:
            row.removed_at = now
            update.append(row)
            events.append(("software_removed", {"name": key[0], "version": key[1]}))
    Software.objects.bulk_create(create, ignore_conflicts=True)
    Software.objects.bulk_update(update, ["last_seen", "removed_at", "publisher", "installed"])
    Event.objects.bulk_create([Event(device=device, uid=uuid.uuid4(), ts=now, type=t, data=d) for t, d in events])
    device.software_hash = new_hash
    return True


def _store_events(device, raw, fix, now):
    rows, rejected = [], 0
    for e in raw:
        e = _d(e)
        uid, ts, typ = _uuid(e.get("id")), _dt(e.get("ts")), e.get("type")
        if not uid or not ts or typ not in AGENT_EVENTS:
            rejected += 1
            continue
        data = _d(e.get("data"))
        if len(json.dumps(data, default=str)) > 2000:
            data = {}
        rows.append(Event(device=device, uid=uid, ts=min(fix(ts), now), type=typ, data=data))
    Event.objects.bulk_create(rows, ignore_conflicts=True)
    return len(rows), rejected


def ingest(device, body):
    """Agent paketini qabul qiladi. Qayta yuborish xavfsiz (namuna `ts`, hodisa `id`, dastur vaqti — kalit bo'yicha). Javob: api.md §3."""
    if not isinstance(body, dict):
        raise AgentError(400, "validation", "So'rov JSON obyekt bo'lishi kerak")
    now = timezone.now()
    cfg = KknSettings.get()
    agent = _d(body.get("agent"))
    for key, lim in LIMITS.items():
        raw = _d(body.get("software")).get("items") if key == "software" else body.get(key)
        if raw is not None and not isinstance(raw, list):
            raise AgentError(400, "validation", f"«{key}» ro'yxat bo'lishi kerak")
        if raw and len(raw) > lim:
            raise AgentError(413, "too_large", f"«{key}» da {lim} tadan ko'p element bo'lmasin")
    _check_machine(device, agent, now)

    sent = _dt(agent.get("sent_at"))
    skew = round((sent - now).total_seconds()) if sent else 0
    shift = datetime.timedelta(seconds=-skew) if abs(skew) > SKEW_LIMIT_S else None

    def fix(ts):
        return ts + shift if shift else ts

    with transaction.atomic():
        rows, newest, rejected = [], None, 0
        for raw in body.get("samples") or []:
            parsed = clean_sample(raw)
            if not parsed:
                rejected += 1
                continue
            ts, data = parsed
            ts = fix(ts)
            if ts > now + datetime.timedelta(minutes=10):
                rejected += 1
                continue
            bat = data.get("battery", {})
            rows.append(Sample(device=device, ts=ts, battery_percent=bat.get("percent"), charging=bat.get("charging"), data=data))
            if newest is None or ts > newest[0]:
                newest = (ts, data)
        Sample.objects.bulk_create(rows, ignore_conflicts=True)
        if newest and (device.state_at is None or newest[0] >= device.state_at):
            ts, data = newest
            if "location" not in data and "location" in device.state:  # joylashuv ruxsati yo'qolsa ham oxirgi koordinata qoladi
                data = {**data, "location": device.state["location"]}
            device.state, device.state_at = {**data, "ts": iso(ts)}, ts
            device.at_center = calc_at_center(data, cfg)

        usage_n = _store_usage(device, body.get("usage") or [], now)
        if body.get("software") is not None:
            _sync_software(device, body["software"], now)
        events_n, ev_rejected = _store_events(device, body.get("events") or [], fix, now)

        device.last_seen_at = now
        device.agent_version = _str(agent.get("version"), 20) or device.agent_version
        device.boot_time = _dt(agent.get("boot_time")) or device.boot_time
        device.clock_skew_s = skew
        device.save()

        commands = commands_for_agent(device, now)

    return {"server_time": iso(now), "device": {"code": device.code},
            "accepted": {"samples": len(rows), "usage": usage_n, "events": events_n, "rejected": rejected + ev_rejected},
            "settings": agent_settings(cfg, device), "commands": commands}


# ---------- Buyruqlar ----------


def expire_commands(now=None):
    now = now or timezone.now()
    Command.objects.filter(state__in=[Command.State.PENDING, Command.State.SENT], expires_at__lt=now).update(state=Command.State.EXPIRED, updated_at=now)


def commands_for_agent(device, now):
    expire_commands(now)
    cmds = list(Command.objects.filter(device=device, state__in=[Command.State.PENDING, Command.State.SENT], expires_at__gte=now).order_by("created_at"))
    fresh = [c.pk for c in cmds if c.state == Command.State.PENDING]
    if fresh:
        Command.objects.filter(pk__in=fresh).update(state=Command.State.SENT, sent_at=now, updated_at=now)
    return [{"id": str(c.pk), "type": c.type, "args": c.args, "expires_at": iso(c.expires_at)} for c in cmds]


def ack(device, command_id, status, detail):
    cid = _uuid(command_id)
    cmd = Command.objects.filter(pk=cid, device=device).first() if cid else None
    if not cmd:
        raise AgentError(404, "not_found", "Buyruq topilmadi")
    if status not in ACK_STATES:
        raise AgentError(400, "validation", "status: done, failed, expired yoki ignored bo'lsin")
    if cmd.state in FINAL_STATES:  # ikkinchi marta kelsa — o'zgarishsiz
        return cmd
    cmd.state, cmd.acked_at, cmd.detail = ACK_STATES[status], timezone.now(), _str(detail, 200) or ""
    cmd.save(update_fields=["state", "acked_at", "detail", "updated_at"])
    return cmd


def normalize_args(ctype, args, cfg):
    args = _d(args)
    T = Command.Type
    if ctype == T.SHUTDOWN:
        delay = _num(args.get("delay_s", 300), 0, 3600)
        if delay is None:
            raise ValidationError({"delay_s": "0 dan 3600 gacha soniya bo'lsin"})
        text = f"Kompyuter {delay // 60} daqiqada o'chadi. Ishingizni saqlang." if delay >= 60 else f"Kompyuter {delay} soniyada o'chadi. Ishingizni saqlang."
        return {"delay_s": delay, "message": _str(args.get("message"), 200) or text, "force": args.get("force") is True}
    if ctype == T.IDENTIFY:
        sec = _num(args.get("seconds", 5), 1, 30)
        if sec is None:
            raise ValidationError({"seconds": "1 dan 30 gacha soniya bo'lsin"})
        return {"seconds": sec}
    if ctype == T.SCREENSHOT:
        if not cfg.screenshot_enabled:
            raise ValidationError({"detail": "Ekran rasmi sozlamalarda o'chirilgan"})
        return {}
    if ctype == T.CANCEL_SHUTDOWN:
        return {}
    raise ValidationError({"type": "Noma'lum buyruq turi"})


def create_command(user, device, ctype, args=None):
    if not device.token_hash or device.status != Status.ACTIVE:
        raise ValidationError({"detail": f"{device.code}: kompyuter hali ulanmagan yoki o'chirilgan"})
    cfg = KknSettings.get()
    now = timezone.now()
    cmd = Command.objects.create(device=device, type=ctype, args=normalize_args(ctype, args, cfg), expires_at=now + COMMAND_TTL,
                                 created_by=user, updated_by=user)
    audit.log_create(user, cmd, detail=f"{device.code}: {cmd.get_type_display()} {cmd.args or ''}".strip())
    return cmd


def bulk_command(user, devices, ctype, args=None):
    created, skipped = [], []
    for d in devices:
        try:
            created.append(create_command(user, d, ctype, args))
        except ValidationError as e:
            skipped.append({"device": d.code, "reason": str(next(iter(e.detail.values()))[0] if isinstance(e.detail, dict) else e.detail)})
    return created, skipped


def cancel_command(user, cmd):
    """Navbatdagi buyruq — bekor qilinadi. Allaqachon ketgan o'chirish — sanash davomida `cancel_shutdown` yuboriladi."""
    now = timezone.now()
    if cmd.state == Command.State.PENDING:
        cmd.state = Command.State.CANCELLED
        cmd.save(update_fields=["state", "updated_at"])
        audit.log_update(user, cmd, {}, detail=f"{cmd.device.code}: {cmd.get_type_display()} bekor qilindi")
        return cmd
    started = cmd.acked_at or cmd.sent_at
    if cmd.type == Command.Type.SHUTDOWN and cmd.state in (Command.State.SENT, Command.State.DONE) and started \
            and now < started + datetime.timedelta(seconds=cmd.args.get("delay_s", 0) + 60):
        return create_command(user, cmd.device, Command.Type.CANCEL_SHUTDOWN)
    raise ValidationError({"detail": "Bu buyruqni endi bekor qilib bo'lmaydi"})
