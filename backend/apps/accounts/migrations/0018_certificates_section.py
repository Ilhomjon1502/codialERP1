"""Yangi bo'lim «Sertifikatlar» (2026-12-17): sertifikat berish — Admin va Bosh menejer to'liq, filial menejeri va administratorlar ko'radi va beradi
(tuzatish/o'chirish faqat Admin va Bosh menejerda), asoschi faqat ko'radi."""

from django.db import migrations

OPS = {"ADMIN": "vaed", "BOSH_MENEJER": "vaed", "FILIAL_MENEJERI": "va", "ADMINISTRATOR": "va", "ADMINISTRATOR_HISOBCHI": "va", "ASOSCHI": "v"}


def forwards(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Perm = apps.get_model("accounts", "RolePermission")
    for role in Role.objects.all():
        Perm.objects.update_or_create(role=role, section="certificates", defaults={"ops": OPS.get(role.code, "")})


def backwards(apps, schema_editor):
    apps.get_model("accounts", "RolePermission").objects.filter(section="certificates").delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0016_kkn_section")]
    operations = [migrations.RunPython(forwards, backwards)]
