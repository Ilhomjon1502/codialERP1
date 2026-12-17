"""Yangi bo'lim «Kompyuterlar (KKN)» (2026-11-24): notebooklar nazorati — Admin va Bosh menejer boshqaradi, Asoschi faqat ko'radi (u hamma bo'limni ko'radi)."""

from django.db import migrations

OPS = {"ADMIN": "vaed", "BOSH_MENEJER": "vaed", "ASOSCHI": "v"}


def forwards(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Perm = apps.get_model("accounts", "RolePermission")
    for role in Role.objects.all():
        Perm.objects.update_or_create(role=role, section="kkn", defaults={"ops": OPS.get(role.code, "")})


def backwards(apps, schema_editor):
    apps.get_model("accounts", "RolePermission").objects.filter(section="kkn").delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0017_marketolog_stats_calls")]
    operations = [migrations.RunPython(forwards, backwards)]
