"""Sertifikat mijozlar botida (2026-12-17): administrator sertifikatni tayyorlab «Tasdiqlash» bosgach (ERP → Sertifikatlar), o'quvchi yoki vasiy
botdagi «🎓 Sertifikat» tugmasi orqali PDF faylni o'zi yuklab oladi. Faqat botga ULANGAN talabaning sertifikati ko'rinadi (`Certificate.student`);
eski dasturdan ko'chirilgan sertifikatlar talabaga bog'lanmagan, shuning uchun botda chiqmaydi."""

from html import escape

from apps.certificates import services as cert_services
from apps.certificates.models import Certificate
from apps.certificates.pdf import AssetsMissing

NONE_TEXT = ("🎓 Hozircha sertifikat tayyor emas.\nKursni tugatgach markaz administratori sertifikatni tayyorlaydi — "
             "tayyor bo'lgach shu tugma orqali PDF faylini yuklab olasiz.")


def _certs(students):
    return list(Certificate.objects.filter(student__in=students).select_related("student").order_by("-number"))


def _caption(c, show_student):
    who = f"\n{escape(c.student.first_name)} {escape(c.student.last_name)}" if show_student else ""
    return f"🎓 <b>Sertifikat № {c.number}</b>{who}\n{escape(c.course_name)} — {c.date:%d.%m.%Y}"


def _doc_reply(c, show_student=False):
    from .services import Reply

    try:
        return Reply(_caption(c, show_student), doc=(cert_services.pdf_name(c), cert_services.pdf_bytes(c)))
    except AssetsMissing:
        return Reply("Sertifikat fayli hozir tayyorlanmayapti. Markaz administratoriga murojaat qiling.")


def menu(acc, students):
    """«🎓 Sertifikat» tugmasi: bitta sertifikat — darrov PDF, bir nechta — tanlash tugmalari."""
    from .services import Reply, buttons

    certs = _certs(students)
    if not certs:
        return [Reply(NONE_TEXT)]
    if len(certs) == 1:
        return [_doc_reply(certs[0], show_student=len(students) > 1)]
    pairs = [(f"№ {c.number} · {c.course_name}" + (f" · {c.student.first_name}" if len(students) > 1 else ""), f"ce:{c.pk}") for c in certs[:20]]
    return [Reply("🎓 Qaysi sertifikatni yuklab olmoqchisiz?", buttons(*pairs))]


def callback(acc, rest):
    from .services import linked_students

    students = linked_students(acc)
    c = next((x for x in _certs(students) if str(x.pk) == rest), None)  # faqat o'ziga ulangan talabaning sertifikati
    if not c:
        return "Sertifikat topilmadi", []
    return "✅", [_doc_reply(c, show_student=len(students) > 1)]
