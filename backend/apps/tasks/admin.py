from django.contrib import admin

from .models import StaffTask


@admin.register(StaffTask)
class StaffTaskAdmin(admin.ModelAdmin):
    list_display = ("title", "assignee", "created_by", "due_at", "status")
    list_filter = ("status",)


from .models import DailyPlan, DailyPlanMember  # noqa: E402


@admin.register(DailyPlanMember)
class DailyPlanMemberAdmin(admin.ModelAdmin):
    list_display = ("user", "active")


@admin.register(DailyPlan)
class DailyPlanAdmin(admin.ModelAdmin):
    list_display = ("user", "date", "state")
    list_filter = ("state",)
