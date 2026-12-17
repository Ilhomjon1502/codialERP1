"""Sertifikat mijozlar botida (2026-12-17).

1. **Testdan o'tgach avtomatik:** o'quvchi kurs testidan o'tsa (`quiz.passed`), bot sertifikatdagi ism familiyani ko'rsatib tasdiqlatadi:
   «✅ Ha, to'g'ri» — sertifikat shu zahoti beriladi va PDF shu chatga keladi; «✏️ Yo'q, tuzataman» — o'quvchi ism familiyasini yozadi, bot yana tasdiqlatadi.
   Xodim ishtirok etmaydi; sertifikat «Botdan» deb belgilanadi (`Certificate.source`), tuzatishni faqat Admin va Bosh menejer qiladi.
2. **«🎓 Sertifikat» tugmasi:** tayyor sertifikatlarni yuklab olish; testdan o'tib, ismini hali tasdiqlamagan bo'lsa — tasdiqlash so'raladi.

Faqat botga ULANGAN talabaning sertifikati ko'rinadi (`Certificate.student`); eski dasturdan ko'chirilganlar talabaga bog'lanmagan, botda chiqmaydi."""

import re
from html import escape

from apps.certificates import pdf as cert_pdf
from apps.certificates import services as cert_services
from apps.certificates.models import Certificate
from apps.education.models import Contract

from . import quiz
from .models import QuizAttempt

NONE_TEXT = ("🎓 Hozircha sertifikat tayyor emas.\nKurs testidan o'tganingizdan keyin sertifikat shu yerda avtomatik tayyorlanadi — "
             "ism familiyangizni tasdiqlaysiz va PDF faylini yuklab olasiz.")
WORD = re.compile(r"^[^\W\d_]+(?:['\-][^\W\d_]+)*$")  # harflar; ichida ' yoki - bo'lishi mumkin (O'ktam, Ali-Vali)
MAX_TRIES = 5
NAME_MAX = 60


def parse_name(text):
    """O'quvchi yozgan ism familiya → (tozalangan ism, xato matni). 2–4 so'z; hammasi kichik yoki KATTA harf bo'lsa, bosh harflarga keltiriladi."""
    name = cert_pdf.clean(text)
    words = name.split()
    if len(name) > NAME_MAX or not 2 <= len(words) <= 4:
        return None, "Ism va familiyangizni birga yozing, masalan: <b>Ali Valiyev</b>"
    if not all(len(w) >= 2 and WORD.match(w) for w in words):
        return None, "Faqat harflardan foydalaning (raqam va belgilarsiz). Masalan: <b>Ali Valiyev</b>"
    if name.islower() or name.isupper():
        name = " ".join("-".join(p[:1].upper() + p[1:].lower() for p in w.split("-")) for w in words)  # O'ktam, G'ayrat, Ali-Vali
    return name, ""


def _certs(students):
    return list(Certificate.objects.filter(student__in=students).select_related("student").order_by("-number"))


def _caption(c, show_student):
    who = f"\n{escape(c.student.first_name)} {escape(c.student.last_name)}" if show_student else ""
    return f"🎓 <b>Sertifikat № {c.number}</b>{who}\n{escape(c.course_name)} — {c.date:%d.%m.%Y}"


def _doc_reply(c, show_student=False, text=None):
    from .services import Reply

    try:
        return Reply(text or _caption(c, show_student), doc=(cert_services.pdf_name(c), cert_services.pdf_bytes(c)))
    except cert_pdf.AssetsMissing:
        return Reply("Sertifikat fayli hozir tayyorlanmayapti. Markaz administratoriga murojaat qiling.")


# ---------- testdan o'tgach: ism tasdig'i ----------


def pending_attempts(students):
    """Testdan o'tgan, lekin shu kurs bo'yicha sertifikati hali yo'q urinishlar (kurs bo'yicha eng oxirgisi)."""
    out = {}
    for at in QuizAttempt.objects.filter(student__in=students).filter(quiz.passed_q()).select_related("student", "course").order_by("finished_at"):
        out[(at.student_id, at.course_id)] = at
    return [at for at in out.values() if not cert_services.student_certificates(at.student, at.course.name).exists()]


def _offer_text(at, name):
    return (f"🎓 <b>«{escape(at.course.name)}»</b> kursi testidan o'tdingiz — sertifikatingizni tayyorlaymiz!\n\n"
            f"Sertifikatda ism familiyangiz shunday yoziladi:\n<b>{escape(name)}</b>\n\nIsm va familiya to'g'ri yozilganmi?")


def _confirm_buttons(at):
    from .services import buttons

    return buttons(("✅ Ha, to'g'ri", f"ce:ok:{at.pk}"), ("✏️ Yo'q, tuzataman", f"ce:no:{at.pk}"))


def offer(at):
    """Test tugagach o'quvchiga: ismni tasdiqlash so'rovi (faqat testdan o'tgan bo'lsa va sertifikat hali yo'q bo'lsa)."""
    from .services import Reply

    if not quiz.passed(at) or cert_services.student_certificates(at.student, at.course.name).exists():
        return []
    return [Reply(_offer_text(at, cert_services.default_name(at.student)), _confirm_buttons(at))]


def _attempt(acc, att_id):
    """O'ziga ulangan talabaning, testdan o'tgan urinishi."""
    from .services import linked_students

    at = QuizAttempt.objects.filter(pk=att_id).select_related("student", "course", "contract__branch").first()
    if not at or not quiz.passed(at) or at.student_id not in {s.pk for s in linked_students(acc)}:
        return None
    return at


def _clear(acc):
    if (acc.state or {}).get("step") == "certname":
        acc.state = {}
        acc.save(update_fields=["state"])


def _issue(acc, at, name):
    from .services import Reply

    contract = at.contract or Contract.objects.filter(student=at.student, course=at.course, is_deleted=False).order_by("-start_date").first()
    try:
        cert, created = cert_services.issue_for_bot(at.student, contract, at.course, name)
    except cert_pdf.AssetsMissing:
        return [Reply("Sertifikat fayli hozir tayyorlanmayapti. Markaz administratoriga murojaat qiling — ismingiz saqlandi, keyinroq «🎓 Sertifikat» tugmasini bosing.")]
    _clear(acc)
    head = "🎉 <b>Tabriklaymiz!</b> Sertifikatingiz tayyor." if created else "🎓 Sertifikatingiz avval tayyorlangan."
    return [_doc_reply(cert, text=f"{head}\n{_caption(cert, False)}\n{escape(cert.name)}")]


def _ok(acc, rest):
    from .services import Reply

    at = _attempt(acc, rest)
    if not at:
        return "Topilmadi", []
    st = acc.state or {}
    name = st["name"] if st.get("step") == "certname" and st.get("attempt") == str(at.pk) and st.get("name") else cert_services.default_name(at.student)
    return "✅", [Reply(f"✅ Ism familiya tasdiqlandi: <b>{escape(name)}</b>", done=True), *_issue(acc, at, name)]


def _no(acc, rest):
    from .services import Reply

    at = _attempt(acc, rest)
    if not at:
        return "Topilmadi", []
    acc.state = {"step": "certname", "attempt": str(at.pk), "tries": 0}
    acc.save(update_fields=["state"])
    return "✏️", [Reply("✏️ Ism familiya tuzatilmoqda", done=True),
                  Reply("Ism va familiyangizni to'g'ri yozib yuboring (masalan: <b>Ali Valiyev</b>). Sertifikatda aynan shunday chiqadi.")]


def name_typed(acc, text):
    """`certname` bosqichi: o'quvchi to'g'rilangan ism familiyani yozdi → yana tasdiqlatamiz."""
    from .services import Reply, buttons

    st = acc.state or {}
    at = _attempt(acc, st.get("attempt"))
    if not at:
        _clear(acc)
        return [Reply("Bu so'rov yopilgan. «🎓 Sertifikat» tugmasini bosing.")]
    name, err = parse_name(text)
    if err:
        tries = int(st.get("tries", 0)) + 1
        if tries >= MAX_TRIES:
            _clear(acc)
            return [Reply("Ism familiya qabul qilinmadi. Markaz administratoriga murojaat qiling — u sertifikatni qo'lda tayyorlaydi.")]
        acc.state = {**st, "tries": tries}
        acc.save(update_fields=["state"])
        return [Reply(err)]
    acc.state = {**st, "name": name}
    acc.save(update_fields=["state"])
    return [Reply(f"Sertifikatda ism familiyangiz shunday yoziladi:\n<b>{escape(name)}</b>\n\nTo'g'rimi?",
                  buttons(("✅ Ha, shunday yozing", f"ce:ok:{at.pk}"), ("✏️ Qayta yozish", f"ce:no:{at.pk}")))]


# ---------- menyu va yuklab olish ----------


def menu(acc, students):
    """«🎓 Sertifikat» tugmasi: tayyor sertifikat — PDF (bir nechta bo'lsa tanlash tugmalari); testdan o'tib, ismini tasdiqlamagan bo'lsa — tasdiqlash so'rovi."""
    from .services import Reply, buttons

    replies = []
    for at in pending_attempts(students):
        replies.append(Reply(_offer_text(at, cert_services.default_name(at.student)), _confirm_buttons(at)))
    certs = _certs(students)
    if len(certs) == 1:
        replies.append(_doc_reply(certs[0], show_student=len(students) > 1))
    elif certs:
        pairs = [(f"№ {c.number} · {c.course_name}" + (f" · {c.student.first_name}" if len(students) > 1 else ""), f"ce:{c.pk}") for c in certs[:20]]
        replies.append(Reply("🎓 Qaysi sertifikatni yuklab olmoqchisiz?", buttons(*pairs)))
    return replies or [Reply(NONE_TEXT)]


def callback(acc, rest):
    from .services import linked_students

    if rest.startswith("ok:"):
        return _ok(acc, rest[3:])
    if rest.startswith("no:"):
        return _no(acc, rest[3:])
    students = linked_students(acc)
    c = next((x for x in _certs(students) if str(x.pk) == rest), None)  # faqat o'ziga ulangan talabaning sertifikati
    if not c:
        return "Sertifikat topilmadi", []
    return "✅", [_doc_reply(c, show_student=len(students) > 1)]
