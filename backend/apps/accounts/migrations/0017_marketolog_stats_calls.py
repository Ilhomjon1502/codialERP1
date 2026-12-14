"""Marketolog uchun ruxsatlar (2026-12-14, buyurtmachi so'rovi): alohida «Statistika» bo'limi (foydadan ajratildi),
suhbat yozuvlarini eshitish va qo'ng'iroqlarni tahrirlash (izoh, «qo'ng'iroq qilindi»)."""

from django.db import migrations

STATS = {"ADMIN": "v", "BOSH_MENEJER": "v", "MARKETOLOG": "v", "ASOSCHI": "v"}
SET = {"call_audio": {"MARKETOLOG": "v"}, "calls": {"MARKETOLOG": "ve"}}


def forwards(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Perm = apps.get_model("accounts", "RolePermission")
    for role in Role.objects.all():
        Perm.objects.update_or_create(role=role, section="stats", defaults={"ops": STATS.get(role.code, "")})
        for section, ops in SET.items():
            if role.code in ops:
                Perm.objects.update_or_create(role=role, section=section, defaults={"ops": ops[role.code]})


def backwards(apps, schema_editor):
    apps.get_model("accounts", "RolePermission").objects.filter(section="stats").delete()
    Perm = apps.get_model("accounts", "RolePermission")
    Perm.objects.filter(role__code="MARKETOLOG", section="call_audio").update(ops="")
    Perm.objects.filter(role__code="MARKETOLOG", section="calls").update(ops="v")


class Migration(migrations.Migration):
    dependencies = [("accounts", "0015_call_audio_section")]
    operations = [migrations.RunPython(forwards, backwards)]
