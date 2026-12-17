"""KKN (kompyuter nazorati): ulash, agent ma'lumotini qabul qilish (tozalash, idempotent), buyruqlar, markaz hisobi, ruxsatlar, sozlamalar.
Shartnoma: KKN/docs/api.md."""

import base64
import datetime
import hashlib
import uuid

import pytest
from django.utils import timezone

from apps.core.models import AuditLog
from apps.kkn import services
from apps.kkn.models import AppUsage, Command, Device, Event, KknSettings, Sample, Software

pytestmark = pytest.mark.django_db
URL = "/api/v1/kkn/"


def iso(dt):
    return services.iso(dt)


def ago(**kw):
    return timezone.now() - datetime.timedelta(**kw)


@pytest.fixture
def bm(make_user):
    return make_user("BOSH_MENEJER")


@pytest.fixture
def device(branch):
    return Device.objects.create(code="C1", name="C1", branch=branch)


@pytest.fixture
def paired(api, device):
    r = api().post(URL + "pair/", {"code": services.new_pair_code(device).lower(), "agent_version": "0.1.0", "machine_id": "M-1", "hostname": "PC1"}, format="json")
    assert r.status_code == 200, r.data
    return r.data["token"]


def post(api, token, body, path="ingest/"):
    return api().post(URL + path, body, format="json", HTTP_AUTHORIZATION=f"Device {token}")


def sample(minutes=1, **extra):
    return {"ts": iso(ago(minutes=minutes)), "battery": {"percent": 80, "charging": True, "ac": True}, **extra}


# ---------- Ulash ----------


def test_pair_flow(api, bm, branch):
    c = api(bm)
    r = c.post(URL + "devices/", {"code": "c5", "branch": str(branch.pk)}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["code"] == "C5" and r.data["name"] == "C5" and len(r.data["pair_code"]) == 8 and r.data["paired"] is False
    code = r.data["pair_code"]
    info = {"code": code.lower(), "agent_version": "0.1.0", "machine_id": "M-9", "hostname": "DESKTOP-1", "os": "Windows 11", "model": "Dell", "serial": "S1"}
    p = api().post(URL + "pair/", info, format="json")
    assert p.status_code == 200 and p.data["device"]["code"] == "C5" and p.data["token"]
    assert p.data["settings"]["interval_s"] == 30
    d = Device.objects.get(code="C5")
    assert d.token_hash and not d.pair_code and d.machine_id == "M-9" and d.hostname == "DESKTOP-1"
    assert d.token_hash != p.data["token"]  # faqat xesh saqlanadi
    again = api().post(URL + "pair/", {"code": code}, format="json")  # kod bir martalik
    assert again.status_code == 400 and again.data["code"] == "pair_invalid"
    assert api().get(URL + "ping/", HTTP_AUTHORIZATION=f"Device {p.data['token']}").data["code"] == "C5"


def test_pair_code_expires_and_regenerates(api, bm, device, paired):
    c = api(bm)
    r = c.post(f"{URL}devices/{device.pk}/pair-code/")
    assert r.status_code == 200 and len(r.data["pair_code"]) == 8
    device.refresh_from_db()
    assert not device.token_hash  # eski token bekor
    assert post(api, paired, {}).status_code == 401
    Device.objects.filter(pk=device.pk).update(pair_expires_at=ago(minutes=1))
    assert api().post(URL + "pair/", {"code": r.data["pair_code"]}, format="json").status_code == 400


def test_device_code_validation(api, bm, branch, device):
    c = api(bm)
    for bad in ("X1", "C", "C1234", "1", ""):
        assert c.post(URL + "devices/", {"code": bad, "branch": str(branch.pk)}, format="json").status_code == 400
    assert c.post(URL + "devices/", {"code": "c1", "branch": str(branch.pk)}, format="json").status_code == 400  # takror
    device.is_deleted = True
    device.save()
    assert c.post(URL + "devices/", {"code": "C1", "branch": str(branch.pk)}, format="json").status_code == 201  # o'chirilgan kod qayta ishlatiladi


def test_auth_errors(api, device, paired):
    assert api().post(URL + "ingest/", {}, format="json").status_code == 401
    r = post(api, "noto'g'ri-token", {})
    assert r.status_code == 401 and r.data["code"] == "device_unauthorized"
    Device.objects.filter(pk=device.pk).update(status="Nofaol")
    r = post(api, paired, {})
    assert r.status_code == 403 and r.data["code"] == "device_disabled"


# ---------- Qabul qilish ----------


def test_ingest_stores_sample_and_state(api, device, paired):
    r = post(api, paired, {"agent": {"version": "0.1.0", "boot_time": iso(ago(hours=2))},
                           "samples": [sample(system={"cpu": 12, "ram_used_percent": 55}, net={"ssid": "Codial", "ip": "192.168.1.45"},
                                              user={"name": "Admin", "session": "active", "idle_s": 42},
                                              active={"process": "chrome.exe", "title": "Dars - Chrome"})]})
    assert r.status_code == 200, r.data
    assert r.data["accepted"] == {"samples": 1, "usage": 0, "events": 0, "rejected": 0}
    assert r.data["device"]["code"] == "C1" and r.data["commands"] == [] and r.data["settings"]["interval_s"] == 30
    device.refresh_from_db()
    assert device.last_seen_at and device.agent_version == "0.1.0" and device.boot_time
    assert device.state["battery"]["percent"] == 80 and device.state["active"]["process"] == "chrome.exe" and device.state["net"]["ip"] == "192.168.1.45"
    s = Sample.objects.get(device=device)
    assert s.battery_percent == 80 and s.charging is True


def test_ingest_is_idempotent(api, device, paired):
    body = {"samples": [sample()], "events": [{"id": str(uuid.uuid4()), "ts": iso(ago(minutes=1)), "type": "boot", "data": {}}],
            "usage": [{"day": timezone.localdate().isoformat(), "app": "chrome.exe", "seconds": 100}]}
    post(api, paired, body)
    post(api, paired, body)  # internet uzilib, paket qayta yuborildi
    assert Sample.objects.filter(device=device).count() == 1
    assert Event.objects.filter(device=device, type="boot").count() == 1
    assert AppUsage.objects.filter(device=device).count() == 1


def test_ingest_sanitizes(api, device, paired):
    r = post(api, paired, {"samples": [
        {"ts": iso(ago(minutes=2)), "battery": {"percent": 150, "charging": "ha", "evil": 1}, "hack": {"x": 1},
         "location": {"lat": 95, "lon": 71.0}, "active": {"title": "x" * 500, "process": "a.exe"}},
        {"ts": "kecha", "battery": {"percent": 5}},
        {"battery": {"percent": 5}},
        "matn",
    ]})
    assert r.status_code == 200 and r.data["accepted"]["samples"] == 1 and r.data["accepted"]["rejected"] == 3
    d = Sample.objects.get(device=device).data
    assert "battery" not in d  # percent oraliqdan tashqari, charging bool emas, `evil` ruxsat etilmagan
    assert "hack" not in d and "location" not in d  # lat=95 yaroqsiz → butun joylashuv tashlanadi
    assert len(d["active"]["title"]) == 200


def test_ingest_rejects_bad_structure(api, paired):
    assert post(api, paired, [1, 2]).status_code == 400
    assert post(api, paired, {"samples": "x"}).status_code == 400
    r = post(api, paired, {"samples": [sample()] * 201})
    assert r.status_code == 413 and r.data["code"] == "too_large"
    assert post(api, paired, {}).status_code == 200  # bo'sh paket — «yurak urishi»


def test_old_queued_sample_does_not_override_state(api, device, paired):
    post(api, paired, {"samples": [sample(minutes=1, battery={"percent": 70})]})
    post(api, paired, {"samples": [sample(minutes=30, battery={"percent": 99})]})  # offline navbatdan kelgan eski namuna
    device.refresh_from_db()
    assert device.state["battery"]["percent"] == 70
    assert Sample.objects.filter(device=device).count() == 2


def test_location_survives_when_permission_lost(api, device, paired):
    loc = {"lat": 40.47, "lon": 71.72, "accuracy_m": 100, "at": iso(ago(minutes=3))}
    post(api, paired, {"samples": [sample(minutes=3, location=loc)]})
    post(api, paired, {"samples": [sample(minutes=1)]})
    device.refresh_from_db()
    assert device.state["location"]["lat"] == 40.47 and device.state["ts"] == iso(Sample.objects.order_by("-ts").first().ts)


def test_clock_skew_corrects_timestamps(api, device, paired):
    now = timezone.now()
    post(api, paired, {"agent": {"sent_at": iso(now + datetime.timedelta(hours=1))},
                       "samples": [{"ts": iso(now + datetime.timedelta(hours=1, minutes=-1)), "battery": {"percent": 50}}]})
    s = Sample.objects.get(device=device)
    assert abs((s.ts - (now - datetime.timedelta(minutes=1))).total_seconds()) < 10
    device.refresh_from_db()
    assert abs(device.clock_skew_s - 3600) < 10


def test_future_sample_rejected_without_clock_info(api, paired):
    r = post(api, paired, {"samples": [{"ts": iso(timezone.now() + datetime.timedelta(hours=1)), "battery": {"percent": 5}}]})
    assert r.data["accepted"]["samples"] == 0 and r.data["accepted"]["rejected"] == 1


def test_machine_mismatch_blocks_and_records_tamper(api, device, paired):
    r = post(api, paired, {"agent": {"machine_id": "BOSHQA"}, "samples": [sample()]})
    assert r.status_code == 403 and r.data["code"] == "machine_mismatch"
    assert Sample.objects.filter(device=device).count() == 0
    post(api, paired, {"agent": {"machine_id": "BOSHQA"}})
    assert Event.objects.filter(device=device, type="tamper").count() == 1  # 10 daqiqada bitta
    assert post(api, paired, {"agent": {"machine_id": "M-1"}}).status_code == 200


def test_usage_total_only_grows(api, device, paired):
    day = timezone.localdate().isoformat()
    post(api, paired, {"usage": [{"day": day, "app": "chrome.exe", "seconds": 600}, {"day": day, "app": "word.exe", "seconds": 60}]})
    post(api, paired, {"usage": [{"day": day, "app": "chrome.exe", "seconds": 900}]})
    post(api, paired, {"usage": [{"day": day, "app": "chrome.exe", "seconds": 300}, {"day": "2020-13-45", "app": "x", "seconds": 1},
                                 {"day": day, "app": "y", "seconds": 99999}]})  # eski paket va yaroqsizlar
    got = {u.app: u.seconds for u in AppUsage.objects.filter(device=device)}
    assert got == {"chrome.exe": 900, "word.exe": 60}


def test_software_baseline_then_diff_events(api, device, paired):
    item = lambda n, v="1.0": {"name": n, "version": v, "publisher": "P"}  # noqa: E731
    post(api, paired, {"software": {"hash": "h1", "items": [item("Chrome"), item("Word")]}})
    assert Software.objects.filter(device=device).count() == 2
    assert not Event.objects.filter(device=device, type__startswith="software_").exists()  # birinchi yuborish — asos
    post(api, paired, {"software": {"hash": "h2", "items": [item("Chrome"), item("Word"), item("Steam")]}})
    assert Event.objects.get(device=device, type="software_installed").data["name"] == "Steam"
    post(api, paired, {"software": {"hash": "h3", "items": [item("Chrome"), item("Steam")]}})
    assert Event.objects.get(device=device, type="software_removed").data["name"] == "Word"
    assert Software.objects.get(device=device, name="Word").removed_at is not None
    device.refresh_from_db()
    assert device.software_hash == "h3"
    post(api, paired, {"software": {"hash": "h3", "items": []}})  # xesh o'zgarmagan — e'tiborga olinmaydi
    assert Software.objects.filter(device=device, removed_at__isnull=True).count() == 2


def test_events_dedupe_and_types(api, device, paired):
    uid = str(uuid.uuid4())
    ev = lambda t, i=None: {"id": i or str(uuid.uuid4()), "ts": iso(ago(minutes=1)), "type": t, "data": {"percent": 87}}  # noqa: E731
    r = post(api, paired, {"events": [ev("power_lost", uid), ev("power_lost", uid), ev("software_installed"), ev("ixtiyoriy"), {"id": "x", "type": "boot"}]})
    assert r.data["accepted"]["events"] == 2  # takroriy id ham yaroqli deb sanaladi, lekin bazaga bitta tushadi
    assert r.data["accepted"]["rejected"] == 3  # server yaratadigan tur, noma'lum tur, id yo'q
    assert Event.objects.filter(device=device).count() == 1


# ---------- Markaz ----------


def test_at_center():
    cfg = KknSettings(center_lat=40.4700, center_lon=71.7200, center_radius_m=300, center_ssids=["Codial"], center_bssids=["AA:BB:CC:DD:EE:FF"])
    near = {"location": {"lat": 40.4710, "lon": 71.7200, "accuracy_m": 50}, "net": {"ssid": "Redmi"}}
    far = {"location": {"lat": 40.4800, "lon": 71.7200, "accuracy_m": 50}, "net": {"ssid": "Codial"}}
    assert services.calc_at_center(near, cfg) is True  # ~111 m, hotspotda bo'lsa ham
    assert services.calc_at_center(far, cfg) is False  # joylashuv hal qiluvchi, wifi nomi emas
    assert services.calc_at_center({"location": {"lat": 40.5, "lon": 71.7, "accuracy_m": 50000}}, cfg) is True  # aniqlik past — shubha foydasiga
    nowhere = KknSettings(center_ssids=["Codial"], center_bssids=["AA:BB:CC:DD:EE:FF"])
    assert services.calc_at_center({"net": {"ssid": "codial"}}, nowhere) is True
    assert services.calc_at_center({"net": {"bssid": "aa:bb:cc:dd:ee:ff"}}, nowhere) is True
    assert services.calc_at_center({"net": {"ssid": "Redmi Note"}}, nowhere) is None  # telefon hotspoti — «tashqarida» emas, noma'lum
    assert services.calc_at_center({}, KknSettings()) is None


def test_ingest_sets_at_center(api, device, paired):
    cfg = KknSettings.get()
    cfg.center_lat, cfg.center_lon = 40.47, 71.72
    cfg.save()
    post(api, paired, {"samples": [sample(location={"lat": 41.5, "lon": 71.72, "accuracy_m": 30})]})
    device.refresh_from_db()
    assert device.at_center is False


def test_online_flag(api, bm, device, paired):
    post(api, paired, {})
    assert api(bm).get(f"{URL}devices/{device.pk}/").data["online"] is True
    Device.objects.filter(pk=device.pk).update(last_seen_at=ago(minutes=5))
    assert api(bm).get(f"{URL}devices/{device.pk}/").data["online"] is False  # 3 × 30 s = 90 s dan o'tgan


# ---------- Buyruqlar ----------


def test_command_delivery_ack_flow(api, bm, device, paired):
    r = api(bm).post(f"{URL}devices/{device.pk}/command/", {"type": "shutdown", "args": {"delay_s": 120}}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["args"]["delay_s"] == 120 and "2 daqiqada" in r.data["args"]["message"] and r.data["state"] == "Navbatda"
    got = post(api, paired, {}).data["commands"]
    assert len(got) == 1 and got[0]["type"] == "shutdown" and got[0]["id"] == r.data["id"] and got[0]["expires_at"].endswith("Z")
    assert Command.objects.get(pk=r.data["id"]).state == "Yuborildi"
    assert len(post(api, paired, {}).data["commands"]) == 1  # ack kelguncha qayta beriladi (agent id bo'yicha takrorni o'tkazadi)
    ack = post(api, paired, {"status": "done", "detail": "ok"}, path=f"commands/{r.data['id']}/ack/")
    assert ack.status_code == 200 and ack.data["state"] == "Bajarildi"
    assert post(api, paired, {}).data["commands"] == []
    assert post(api, paired, {"status": "failed"}, path=f"commands/{r.data['id']}/ack/").data["state"] == "Bajarildi"  # ikkinchi ack — o'zgarishsiz
    assert AuditLog.objects.filter(action="create", object_id=r.data["id"]).exists()


def test_command_expires(api, bm, device, paired):
    r = api(bm).post(f"{URL}devices/{device.pk}/command/", {"type": "identify"}, format="json")
    assert r.data["args"] == {"seconds": 5}
    Command.objects.filter(pk=r.data["id"]).update(expires_at=ago(minutes=1))
    assert post(api, paired, {}).data["commands"] == []
    assert Command.objects.get(pk=r.data["id"]).state == "Eskirdi"


def test_ack_errors(api, bm, branch, device, paired):
    other = Device.objects.create(code="C2", branch=branch)
    r = api(bm).post(f"{URL}devices/{other.pk}/command/", {"type": "identify"}, format="json")
    assert r.status_code == 400  # ulanmagan kompyuterga buyruq berib bo'lmaydi
    mine = api(bm).post(f"{URL}devices/{device.pk}/command/", {"type": "identify"}, format="json").data["id"]
    assert post(api, paired, {"status": "ajoyib"}, path=f"commands/{mine}/ack/").status_code == 400
    assert post(api, paired, {"status": "done"}, path=f"commands/{uuid.uuid4()}/ack/").status_code == 404


def test_command_validation(api, bm, device, paired):
    c = api(bm)
    url = f"{URL}devices/{device.pk}/command/"
    assert c.post(url, {"type": "format_c"}, format="json").status_code == 400
    assert c.post(url, {"type": "shutdown", "args": {"delay_s": 99999}}, format="json").status_code == 400
    assert c.post(url, {"type": "identify", "args": {"seconds": 0}}, format="json").status_code == 400
    assert c.post(url, {"type": "screenshot"}, format="json").status_code == 400  # sozlamada o'chiq
    cfg = KknSettings.get()
    cfg.screenshot_enabled = True
    cfg.save()
    assert c.post(url, {"type": "screenshot"}, format="json").status_code == 201


def test_bulk_shutdown_and_cancel(api, bm, branch, device, paired):
    Device.objects.create(code="C2", branch=branch)  # ulanmagan — hammaga buyruqda e'tiborga olinmaydi
    c = api(bm)
    r = c.post(URL + "commands/", {"type": "shutdown", "all": True, "args": {"delay_s": 300}}, format="json")
    assert r.status_code == 201 and len(r.data["created"]) == 1 and r.data["created"][0]["device_code"] == "C1"
    assert c.post(URL + "commands/", {"type": "shutdown"}, format="json").status_code == 400  # all yoki device_ids kerak
    cid = r.data["created"][0]["id"]
    # navbatda turgan buyruq — oddiy bekor qilinadi
    assert c.post(f"{URL}commands/{cid}/cancel/").data["state"] == "Bekor qilindi"
    assert post(api, paired, {}).data["commands"] == []
    # agent olib bo'lgan o'chirish — `cancel_shutdown` yuboriladi
    cid2 = c.post(URL + "commands/", {"type": "shutdown", "all": True}, format="json").data["created"][0]["id"]
    assert len(post(api, paired, {}).data["commands"]) == 1
    back = c.post(f"{URL}commands/{cid2}/cancel/")
    assert back.status_code == 200 and back.data["type"] == "cancel_shutdown"
    assert [x["type"] for x in post(api, paired, {}).data["commands"]] == ["shutdown", "cancel_shutdown"]
    log = c.get(URL + "commands/?limit=2").data
    assert len(log) == 2 and log[0]["device_code"] == "C1"


def test_cancel_not_possible_after_done_window(api, bm, device, paired):
    c = api(bm)
    cid = c.post(f"{URL}devices/{device.pk}/command/", {"type": "shutdown", "args": {"delay_s": 60}}, format="json").data["id"]
    post(api, paired, {})
    Command.objects.filter(pk=cid).update(sent_at=ago(minutes=5), state="Bajarildi", acked_at=ago(minutes=5))
    assert c.post(f"{URL}commands/{cid}/cancel/").status_code == 400


# ---------- Ruxsatlar va sozlamalar ----------


def test_only_manager_and_admin_have_access(api, make_user, device):
    for role in ("ADMINISTRATOR", "FILIAL_MENEJERI", "HISOBCHI"):
        c = api(make_user(role))
        assert c.get(URL + "devices/").status_code == 403, role
        assert c.get(URL + "settings/").status_code == 403, role
        assert c.post(URL + "commands/", {"type": "shutdown", "all": True}, format="json").status_code == 403, role
    assert api(make_user("ADMIN")).get(URL + "devices/").status_code == 200


def test_founder_only_views(api, make_user, device, paired):
    founder = api(make_user("ASOSCHI"))
    assert founder.get(URL + "devices/").status_code == 200 and founder.get(URL + "settings/").status_code == 200
    assert founder.post(URL + "commands/", {"type": "shutdown", "all": True}, format="json").status_code == 403  # asoschi buyruq bera olmaydi
    assert founder.put(URL + "settings/", {"interval_s": 60}, format="json").status_code == 403
    assert founder.post(f"{URL}devices/{device.pk}/command/", {"type": "identify"}, format="json").status_code == 403
    assert api().get(URL + "devices/").status_code in (401, 403)


def test_manager_sees_all_branches(api, bm, other_branch, device):
    Device.objects.create(code="C9", branch=other_branch)
    assert {d["code"] for d in api(bm).get(URL + "devices/").data} == {"C1", "C9"}


def test_settings_get_put(api, bm, device, paired):
    c = api(bm)
    cur = c.get(URL + "settings/").data
    assert cur["interval_s"] == 30 and cur["exit_password_set"] is False and "exit_password" not in cur
    r = c.put(URL + "settings/", {"exit_password": "1234", "center_ssids": [" Codial "], "interval_s": 45,
                                  "auto_shutdown": {"enabled": True, "time": "21:30", "days": [5, 1, 1, 3]}}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["exit_password_set"] is True and "exit_password" not in r.data and "hash" not in str(r.data)
    assert r.data["center_ssids"] == ["Codial"] and r.data["interval_s"] == 45
    assert r.data["auto_shutdown"] == {"enabled": True, "time": "21:30", "days": [1, 3, 5], "skip_date": None}
    # agent parolni internetsiz tekshira oladigan xeshni oladi
    ep = post(api, paired, {}).data["settings"]["exit_password"]
    digest = hashlib.pbkdf2_hmac("sha256", b"1234", base64.b64decode(ep["salt"]), ep["iter"])
    assert ep["algo"] == "pbkdf2_sha256" and base64.b64decode(ep["hash"]) == digest
    assert AuditLog.objects.filter(model__icontains="sozlama").exists()


@pytest.mark.parametrize("bad", [
    {"auto_shutdown": {"time": "25:00"}}, {"auto_shutdown": {"days": [0, 8]}}, {"auto_shutdown": {"skip_date": "ertaga"}}, {"auto_shutdown": "ha"},
    {"interval_s": 1}, {"center_ssids": "Codial"}, {"exit_password": "12"}, {"latest_version": "yangi"}, {"retention_days": 1},
])
def test_settings_validation(api, bm, bad):
    assert api(bm).put(URL + "settings/", bad, format="json").status_code == 400


def test_permission_section_is_registered():
    from apps.core import roles

    assert "kkn" in roles.SECTION_KEYS
    assert roles.DEFAULT_PERMISSIONS["BOSH_MENEJER"]["kkn"] == "vaed" and roles.DEFAULT_PERMISSIONS["ADMIN"]["kkn"] == "vaed"
    assert roles.DEFAULT_PERMISSIONS["ADMINISTRATOR"]["kkn"] == "" and roles.DEFAULT_PERMISSIONS["ASOSCHI"]["kkn"] == "v"
