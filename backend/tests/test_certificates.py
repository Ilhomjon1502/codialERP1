"""Sertifikatlar (2026-12-17): raqam berish (eski dastur raqamlari davom etadi), PDF, takror himoyasi, ism to'g'rilash, ruxsatlar,
eski bazani import qilish va mijozlar botidan yuklab olish."""

import datetime
import shutil
import sqlite3
from pathlib import Path

import pytest
import reportlab
from django.core.management import call_command
from reportlab.pdfgen import canvas

from apps.certificates import pdf as certpdf
from apps.certificates import services
from apps.certificates.models import Certificate
from apps.clientbot import services as bot
from apps.core.models import AuditLog
from tests.test_clientbot import on  # noqa: F401 — fixtures
from tests.test_clientbot_delivery import link_phone
from tests.test_sms_auto import env  # noqa: F401 — fixtures

pytestmark = pytest.mark.django_db
D = datetime.date
URL = "/api/v1/certificates/"


@pytest.fixture(autouse=True)
def assets(settings, tmp_path):
    """Shablon va shriftlar: haqiqiy (imzo va muhrli) fayllar repoda yo'q — sinov uchun bo'sh shablon va reportlab'ning Vera shrifti."""
    d = tmp_path / "assets"
    d.mkdir()
    c = canvas.Canvas(str(d / certpdf.TEMPLATE), pagesize=(842, 595))
    c.showPage()  # bo'sh bo'lsa ham bitta sahifa bo'lsin
    c.save()
    fonts = Path(reportlab.__file__).parent / "fonts"
    for f in certpdf.FONTS.values():
        shutil.copyfile(fonts / "Vera.ttf", d / f)
    settings.CERTIFICATE_ASSETS_DIR = str(d)
    return d


def item(contract=None, name="Maqsudbek Turg'unaliyev", course="Kompyuter savodxonligi", **kw):
    return {"contract": str(contract.pk) if contract else None, "name": name, "course_name": course, "date": "2026-12-17", **kw}


def issue(cl, *items, **kw):
    return cl.post(URL + "issue/", {"items": list(items), **kw}, format="json")


def student_contract(env, i=1):  # noqa: F811
    st = env["student"](i)
    return st, env["contract"](st)


def test_numbering_starts_at_one_and_is_sequential(env, api):  # noqa: F811
    cl = api(env["user"])
    (_, c1), (_, c2) = student_contract(env, 1), student_contract(env, 2)
    r = issue(cl, item(c1, name="Ali Valiyev"), item(c2, name="Vali Aliyev"))
    assert r.status_code == 201, r.content
    assert [x["number"] for x in r.json()] == [1, 2]
    assert cl.get(URL + "summary/").json()["next_number"] == 3


def test_numbering_continues_after_imported_and_never_reuses_deleted(env, api, make_user):  # noqa: F811
    Certificate.objects.create(number=319, branch=env["branch"], name="Eski Yozuv", course_name="Backend", date=D(2026, 11, 6), legacy_id="cert:319")
    cl = api(env["user"])
    _, c = student_contract(env)
    assert issue(cl, item(c)).json()[0]["number"] == 320
    # eng katta raqam o'chirilsa ham, raqam qayta berilmaydi
    Certificate.all_objects.filter(number=320).update(is_deleted=True)
    assert services.next_number() == 321
    _, c2 = student_contract(env, 2)
    assert issue(cl, item(c2, name="Boshqa Talaba")).json()[0]["number"] == 321


def test_issue_takes_student_course_branch_from_contract_and_audits(env, api):  # noqa: F811
    st, c = student_contract(env)
    r = issue(api(env["user"]), item(c))
    assert r.status_code == 201
    cert = Certificate.objects.get()
    assert (cert.student_id, cert.course_id, cert.branch_id, cert.contract_id) == (st.pk, env["course"].pk, env["branch"].pk, c.pk)
    assert r.json()[0]["group_name"] == "Kompyuter savodxonligi / #192"
    assert AuditLog.objects.filter(action="create", object_id=str(cert.pk)).exists()


def test_validation_errors(env, api):  # noqa: F811
    cl = api(env["user"])
    _, c = student_contract(env)
    assert issue(cl, item(c, name="Al")).status_code == 400
    assert issue(cl, item(c, course="")).status_code == 400
    assert issue(cl).status_code == 400
    assert not Certificate.objects.exists()


def test_duplicate_is_blocked_unless_forced(env, api):  # noqa: F811
    cl = api(env["user"])
    _, c = student_contract(env)
    assert issue(cl, item(c)).status_code == 201
    r = issue(cl, item(c, course="kompyuter SAVODXONLIGI"))  # harf katta-kichikligi farqsiz
    assert r.status_code == 409 and r.json()["code"] == "duplicate" and r.json()["duplicates"][0]["number"] == 1
    assert Certificate.objects.count() == 1
    assert issue(cl, item(c, force=True)).json()[0]["number"] == 2


def test_manual_certificate_without_contract_needs_branch(env, api):  # noqa: F811
    cl = api(env["user"])
    r = issue(cl, item(None, name="Eski Talaba"))
    assert r.status_code == 201  # filial bitta — o'zi tanlanadi
    cert = Certificate.objects.get()
    assert cert.student_id is None and cert.branch_id == env["branch"].pk


def test_other_branch_contract_is_rejected(env, api, other_branch):  # noqa: F811
    _, c = student_contract(env)
    admin_other = env["make_user"]("ADMINISTRATOR", branches=[other_branch])
    r = issue(api(admin_other), item(c))
    assert r.status_code == 400 and not Certificate.objects.exists()


def test_rename_student_updates_card_with_audit(env, api):  # noqa: F811
    st, c = student_contract(env)
    r = issue(api(env["user"]), item(c, name="Maqsudbek Turgunaliyev", rename_student=True))
    assert r.status_code == 201, r.content
    st.refresh_from_db()
    assert (st.first_name, st.last_name) == ("Maqsudbek", "Turgunaliyev")
    assert AuditLog.objects.filter(action="update", object_id=str(st.pk)).exists()


def test_rename_student_needs_two_words_and_rolls_back(env, api):  # noqa: F811
    st, c = student_contract(env)
    r = issue(api(env["user"]), item(c, name="Maqsudbek", rename_student=True))
    assert r.status_code == 400
    assert not Certificate.objects.exists()
    st.refresh_from_db()
    assert st.first_name == "Muhsinjon"


def test_certificate_keeps_its_own_name_when_card_changes_without_flag(env, api):  # noqa: F811
    st, c = student_contract(env)
    issue(api(env["user"]), item(c, name="Boshqa Yozilish"))
    st.refresh_from_db()
    assert st.first_name == "Muhsinjon"
    assert Certificate.objects.get().name == "Boshqa Yozilish"


def test_preview_and_pdf_are_pdf_files(env, api):  # noqa: F811
    cl = api(env["user"])
    r = cl.post(URL + "preview/", {"name": "Ali Valiyev", "course_name": "Backend", "date": "2026-12-17"}, format="json")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert not Certificate.objects.exists()  # ko'rib chiqish raqam sarflamaydi
    _, c = student_contract(env)
    cert_id = issue(cl, item(c)).json()[0]["id"]
    r = cl.get(f"{URL}{cert_id}/pdf/?download=1")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "Sertifikat_1_" in r["Content-Disposition"] and "attachment" in r["Content-Disposition"]


def test_missing_template_blocks_issue_without_burning_a_number(env, api, settings, tmp_path):  # noqa: F811
    settings.CERTIFICATE_ASSETS_DIR = str(tmp_path / "yoq")
    cl = api(env["user"])
    _, c = student_contract(env)
    r = issue(cl, item(c))
    assert r.status_code == 409 and "shablon" in r.json()["detail"].lower()
    assert not Certificate.objects.exists()
    assert cl.get(URL + "summary/").json()["assets_ok"] is False


def test_prefill_for_group_and_existing_certificates(env, api):  # noqa: F811
    cl = api(env["user"])
    (st1, c1), (st2, _) = student_contract(env, 1), student_contract(env, 2)
    issue(cl, item(c1, name="Muhsinjon Karimov1"))
    rows = cl.get(URL + f"prefill/?group={env['group'].pk}").json()
    assert len(rows) == 2
    by = {r["student"]: r for r in rows}
    assert by[str(st1.pk)]["name"] == "Muhsinjon Karimov1" and by[str(st1.pk)]["course_name"] == "Kompyuter savodxonligi"
    assert by[str(st1.pk)]["existing"][0]["number"] == 1 and by[str(st2.pk)]["existing"] == []
    assert by[str(st1.pk)]["status"] == "Faol"
    assert cl.get(URL + "prefill/").status_code == 400


def test_permissions_by_role(env, api, make_user):  # noqa: F811
    _, c = student_contract(env)
    admin = api(env["user"])  # Administrator+Hisobchi: ko'radi va beradi
    cert_id = issue(admin, item(c)).json()[0]["id"]
    assert admin.get(URL).status_code == 200
    assert admin.patch(f"{URL}{cert_id}/", {"name": "Yangi Ism"}, format="json").status_code == 403  # tuzatish — faqat Admin/BM
    assert admin.delete(f"{URL}{cert_id}/").status_code == 403
    assert api(make_user("USTOZ")).get(URL).status_code == 403
    assert api(make_user("HISOBCHI")).get(URL).status_code == 403
    assert api(make_user("USTOZ")).post(URL + "preview/", {}, format="json").status_code == 403
    bm = api(make_user("BOSH_MENEJER"))
    r = bm.patch(f"{URL}{cert_id}/", {"name": "Yangi Ism", "date": "2026-12-20"}, format="json")
    assert r.status_code == 200 and r.json()["name"] == "Yangi Ism" and r.json()["number"] == 1
    assert bm.delete(f"{URL}{cert_id}/").status_code == 204
    assert services.next_number() == 2  # o'chirilgan raqam qayta berilmaydi
    assert api(make_user("ASOSCHI")).post(URL + "issue/", {"items": []}, format="json").status_code == 403


def test_direct_create_is_not_allowed(env, api):  # noqa: F811
    r = api(env["user"]).post(URL, {"name": "Ali Valiyev", "course_name": "Backend", "date": "2026-12-17"}, format="json")
    assert r.status_code == 409


def test_list_search_and_filters(env, api):  # noqa: F811
    cl = api(env["user"])
    (_, c1), (_, c2) = student_contract(env, 1), student_contract(env, 2)
    issue(cl, item(c1, name="Ali Valiyev", course="Backend"), item(c2, name="Vali Aliyev"))
    assert cl.get(URL + "?q=Ali").json()["count"] == 2
    assert cl.get(URL + "?q=№2").json()["results"][0]["name"] == "Vali Aliyev"
    assert cl.get(URL + "?course=backend").json()["count"] == 1
    assert cl.get(URL + "?year=2025").json()["count"] == 0


def test_long_name_and_apostrophes_render():
    out = certpdf.build(5, "Muhammadamin Abdurahmonovich Nazirali‘o‘g‘li Ibragimov", "Kiberxavfsizlik va tarmoq xavfsizligi asoslari kursi", D(2026, 12, 17))
    assert out.startswith(b"%PDF") and certpdf.clean("Turg‘unaliyev  O‘ktam") == "Turg'unaliyev O'ktam"
    assert certpdf.filename(320, "Turg‘unaliyev Maqsudbek", "Kompyuter savodxonligi") == "Sertifikat_320_Turgunaliyev_Maqsudbek_Kompyuter_savodxonligi.pdf"


# ---------- eski bazani import qilish ----------


def old_db(path, rows):
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE "main_certificate" ("id" integer PRIMARY KEY AUTOINCREMENT, "name" varchar(255), "date" date, "file_path" varchar(255), '
                '"created_at" datetime, "downloaded" bool, "course" varchar(255))')
    for r in rows:
        con.execute("insert into main_certificate (id, name, date, file_path, created_at, downloaded, course) values (?,?,?,?,?,?,?)", (*r[:3], "x", r[3], 1, r[4]))
    con.commit()
    con.close()


def test_import_keeps_numbers_and_gaps_and_is_idempotent(env, tmp_path):  # noqa: F811
    f = tmp_path / "db.sqlite3"
    old_db(str(f), [(1, "Akbarov Avazxo'ja", "2025-05-01", "2025-07-09 11:22:33.070143", "Kompyuter Savodxonligi"),
                    (3, "Akbarxo'jayev Abbosxo'ja", "2025-07-09", "2025-07-09 18:39:23.151093", "Backend"),
                    (319, "Muslimaxon Abduhalilova", "2026-10-01", "2026-11-06 07:31:55.638785", "Kiberxavfsizlik")])
    call_command("import_old_certificates", file=str(f))  # sinov rejimi — hech narsa yozmaydi
    assert not Certificate.objects.exists()
    call_command("import_old_certificates", file=str(f), commit=True)
    assert list(Certificate.objects.order_by("number").values_list("number", flat=True)) == [1, 3, 319]
    one = Certificate.objects.get(number=1)
    assert one.name == "Akbarov Avazxo'ja" and one.course_name == "Kompyuter Savodxonligi" and one.course_id == env["course"].pk  # nomi aynan saqlanadi, kursga bog'lanadi
    assert one.legacy_id == "cert:1" and one.student_id is None and one.created_at.year == 2025
    assert Certificate.objects.get(number=3).course_id is None  # bunday kurs ERPda yo'q — faqat matn
    call_command("import_old_certificates", file=str(f), commit=True)
    assert Certificate.objects.count() == 3
    assert services.next_number() == 320


# ---------- mijozlar boti ----------


def test_bot_certificate_button_sends_pdf_to_linked_student_only(env, api, on, monkeypatch):  # noqa: F811
    st, c = student_contract(env, 1)
    other, c2 = student_contract(env, 2)
    cl = api(env["user"])
    issue(cl, item(c, name="Muhsinjon Karimov1"), item(c2, name="Muhsinjon Karimov2"))
    link_phone(st, st.phone1, 77)

    rep = bot.handle_message(77, "🎓 Sertifikat")
    assert len(rep) == 1 and rep[0].doc and rep[0].doc[1].startswith(b"%PDF")
    assert rep[0].doc[0].startswith("Sertifikat_1_") and "№ 1" in rep[0].text and "Karimov2" not in rep[0].text

    # boshqa odamning sertifikatini callback orqali ham olib bo'lmaydi
    other_cert = Certificate.objects.get(student=other)
    ans, replies = bot.handle_callback(77, f"ce:{other_cert.pk}")
    assert ans == "Sertifikat topilmadi" and replies == []


def test_bot_no_certificate_and_menu_button(env, on):  # noqa: F811
    st, _ = student_contract(env)
    link_phone(st, st.phone1, 78)
    rep = bot.handle_message(78, "🎓 Sertifikat")
    assert len(rep) == 1 and not rep[0].doc and "tayyor emas" in rep[0].text
    labels = [b["text"] for row in bot.handle_message(78, "/menu")[0].markup["keyboard"] for b in row]
    assert "🎓 Sertifikat" in labels


def test_bot_several_certificates_offers_choice_then_sends(env, api, on):  # noqa: F811
    st, c = student_contract(env)
    cl = api(env["user"])
    issue(cl, item(c, name="Muhsinjon Karimov1"))
    issue(cl, item(c, name="Muhsinjon Karimov1", course="Backend"))
    link_phone(st, st.phone1, 79)
    rep = bot.handle_message(79, "🎓 Sertifikat")
    assert len(rep) == 1 and not rep[0].doc and len(rep[0].markup["inline_keyboard"]) == 2
    data = rep[0].markup["inline_keyboard"][0][0]["callback_data"]
    ans, replies = bot.handle_callback(79, data)
    assert ans == "✅" and replies[0].doc and replies[0].doc[1].startswith(b"%PDF")


def test_bot_sends_document_through_client_token(env, api, on, monkeypatch):  # noqa: F811
    from apps.clientbot.management.commands.run_clientbot import Command

    sent = []
    monkeypatch.setattr(bot, "send_pdf", lambda chat, name, content, caption="", markup=None: sent.append((chat, name, content[:4], caption)))
    st, c = student_contract(env)
    issue(api(env["user"]), item(c, name="Muhsinjon Karimov1"))
    link_phone(st, st.phone1, 80)
    Command.send(80, bot.handle_message(80, "🎓 Sertifikat"))
    assert sent and sent[0][0] == 80 and sent[0][2] == b"%PDF" and "№ 1" in sent[0][3]
