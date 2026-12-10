"""Buyurtmachi qarori (2026-12-10): dekabrdan Administrator+Hisobchi — 1 500 000 belgilangan oylik, birinchi to'lovga 20 000,
Instagram shartnomasiga 15 000. Faol filiallarga stavka; dekabr va keyingi mavjud oyliklarga «Administrator KPI» belgisi."""

import datetime

from django.db import migrations
from django.db.models import Q

START = datetime.date(2026, 12, 1)


def seed(apps, schema_editor):
    Branch = apps.get_model("references", "Branch")
    Rate = apps.get_model("payroll", "AdminKPIRate")
    Assignment = apps.get_model("payroll", "SalaryAssignment")
    for branch in Branch._default_manager.filter(status="Faol"):
        if not Rate._default_manager.filter(branch=branch, effective_from=START).exists():
            Rate._default_manager.create(branch=branch, effective_from=START, fixed=1_500_000, first_payment=20_000, instagram=15_000)
    Assignment._default_manager.filter(user__role__code="ADMINISTRATOR_HISOBCHI").filter(Q(year__gt=START.year) | Q(year=START.year, month__gte=START.month)).update(admin_kpi_on=True)


class Migration(migrations.Migration):

    dependencies = [("payroll", "0003_admin_kpi"), ("references", "0001_initial"), ("accounts", "0003_seed_roles")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
