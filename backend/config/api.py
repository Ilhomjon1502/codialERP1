"""/api/v1/ marshrutlari."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.accounts import views as acc
from apps.ai_assistant import views as ai
from apps.calls import views as calls
from apps.certificates import views as certs
from apps.clientbot import miniapp
from apps.clientbot import views as clientbot
from apps.core import views as core
from apps.crm import inbox_views as crm_inbox
from apps.crm import views as crm
from apps.education import views as edu
from apps.finance import views as fin
from apps.kkn import views as kkn
from apps.notifications import views as notif
from apps.payroll import views as pay
from apps.references import views as ref
from apps.reports import views as rep
from apps.tasks import views as tasks

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("users", acc.UserViewSet, basename="user")
router.register("roles", acc.RoleViewSet, basename="role")
router.register("branches", ref.BranchViewSet, basename="branch")
router.register("courses", ref.CourseViewSet, basename="course")
router.register("rooms", ref.RoomViewSet, basename="room")
router.register("day-patterns", ref.DayPatternViewSet, basename="day-pattern")
router.register("lesson-times", ref.LessonTimeViewSet, basename="lesson-time")
router.register("course-prices", ref.CoursePriceViewSet, basename="course-price")
router.register("lesson-frequencies", ref.LessonFrequencyViewSet, basename="lesson-frequency")
router.register("discount-types", ref.DiscountTypeViewSet, basename="discount-type")
router.register("expense-categories", ref.ExpenseCategoryViewSet, basename="expense-category")
router.register("lead-sources", ref.LeadSourceViewSet, basename="lead-source")
router.register("attendance-statuses", ref.AttendanceStatusViewSet, basename="attendance-status")
router.register("accounts", ref.AccountViewSet, basename="account")
router.register("audit-log", ref.AuditLogViewSet, basename="audit-log")
router.register("leads", crm.LeadViewSet, basename="lead")
router.register("inbox-leads", crm_inbox.InboxLeadViewSet, basename="inbox-lead")
router.register("students", crm.StudentViewSet, basename="student")
router.register("parents", crm.ParentViewSet, basename="parent")
router.register("groups", edu.GroupViewSet, basename="group")
router.register("contracts", edu.ContractViewSet, basename="contract")
router.register("debtors", edu.DebtorViewSet, basename="debtor")
router.register("attendance", edu.AttendanceViewSet, basename="attendance")
router.register("makeups", edu.MakeupViewSet, basename="makeup")
router.register("evaluations", edu.TeacherEvaluationViewSet, basename="evaluation")
router.register("parent-calls", edu.ParentCallViewSet, basename="parent-call")
router.register("payments", fin.PaymentViewSet, basename="payment")
router.register("payment-deletes", fin.PaymentDeleteViewSet, basename="payment-delete")
router.register("transfers", fin.TransferViewSet, basename="transfer")
router.register("exchanges", fin.ExchangeViewSet, basename="exchange")
router.register("expenses", fin.ExpenseViewSet, basename="expense")
router.register("creditors", fin.CreditorViewSet, basename="creditor")
router.register("creditor-transactions", fin.CreditorTxViewSet, basename="creditor-transaction")
router.register("kpi-rates", pay.KPIRateViewSet, basename="kpi-rate")
router.register("salary-assignments", pay.SalaryAssignmentViewSet, basename="salary-assignment")
router.register("salary-payouts", pay.SalaryPayoutViewSet, basename="salary-payout")
router.register("tasks", tasks.StaffTaskViewSet, basename="task")
router.register("certificates", certs.CertificateViewSet, basename="certificate")
router.register("calls", calls.CallRecordViewSet, basename="call")
router.register("call-suggestions", calls.CallSuggestionViewSet, basename="call-suggestion")
router.register("call-devices", calls.CallDeviceViewSet, basename="call-device")
router.register("call-recordings", calls.CallRecordingViewSet, basename="call-recording")
router.register("sms-templates", calls.SmsTemplateViewSet, basename="sms-template")
router.register("sms-rules", calls.SmsRuleViewSet, basename="sms-rule")
router.register("sms", calls.SmsMessageViewSet, basename="sms")
router.register("kkn/devices", kkn.DeviceViewSet, basename="kkn-device")
router.register("bot-links", clientbot.BotLinkViewSet, basename="bot-link")
router.register("bot-students", clientbot.BotStudentViewSet, basename="bot-student")
router.register("bot-invites", clientbot.BotInviteViewSet, basename="bot-invite")
router.register("bot-surveys", clientbot.LeadSurveyViewSet, basename="bot-survey")
router.register("bot-referrals", clientbot.ReferralViewSet, basename="bot-referral")
router.register("bot-messages", clientbot.BotMessageViewSet, basename="bot-message")
router.register("bot-questions", clientbot.SurveyQuestionViewSet, basename="bot-question")
router.register("bot-exit-surveys", clientbot.ExitSurveyViewSet, basename="bot-exit-survey")
router.register("bot-config", clientbot.BotConfigViewSet, basename="bot-config")
router.register("bot-quiz-questions", clientbot.QuizQuestionViewSet, basename="bot-quiz-question")
router.register("bot-quiz-attempts", clientbot.QuizAttemptViewSet, basename="bot-quiz-attempt")
router.register("bot-textbook-lessons", clientbot.CourseLessonViewSet, basename="bot-textbook-lesson")
router.register("bot-typing", clientbot.TypingViewSet, basename="bot-typing")
router.register("bot-lesson-submissions", clientbot.LessonSubmissionViewSet, basename="bot-lesson-submission")

urlpatterns = [
    path("auth/csrf/", acc.CsrfView.as_view()),
    path("auth/login/", acc.LoginView.as_view()),
    path("auth/logout/", acc.LogoutView.as_view()),
    path("auth/me/", acc.MeView.as_view()),
    path("auth/password/reset/", acc.PasswordResetView.as_view()),
    path("auth/password/set/", acc.PasswordSetView.as_view()),
    path("auth/telegram/", notif.TelegramLoginView.as_view()),
    path("learn/state/", miniapp.StateView.as_view()),
    path("learn/lesson/", miniapp.LessonView.as_view()),
    path("learn/submit/", miniapp.SubmitView.as_view()),
    path("learn/yoz-code/", miniapp.YozCodeView.as_view()),
    path("learn/yoz/exchange/", miniapp.YozExchangeView.as_view()),
    path("learn/yoz/login/", miniapp.YozLoginView.as_view()),
    path("learn/yoz/sessions/", miniapp.YozSessionsView.as_view()),
    path("learn/submission/<uuid:pk>/", miniapp.SubmissionView.as_view()),
    path("health/", core.health),
    path("bootstrap/", ref.bootstrap),
    path("approvals/", fin.approvals),
    path("kpi/", pay.kpi_tree),
    path("export/contracts/", edu.export_contracts),
    path("schedule/", edu.schedule),
    path("dashboard/work/", edu.dashboard_work),
    path("notifications/me/", notif.me),
    path("notifications/extra/", notif.extra),
    path("ai/", ai.info),
    path("ai/ask/", ai.ask),
    path("ai/<int:pk>/run/", ai.rerun),
    path("ai/<int:pk>/analyze/", ai.analyze),
    path("reports/profit/", rep.profit),
    path("reports/sheet/", rep.sheet),
    path("reports/stats/", rep.stats),
    path("reports/funnel/", rep.funnel),
    path("reports/first-payers/", rep.first_payers),
    path("reports/course-paths/", rep.course_paths),
    path("kpi/rows/", pay.kpi_rows),
    path("inbox/site/", crm_inbox.SiteIngestView.as_view()),
    path("calls/pair/", calls.PairView.as_view()),
    path("calls/ingest/", calls.IngestView.as_view()),
    path("calls/ping/", calls.PingView.as_view()),
    path("calls/lookup/", calls.LookupView.as_view()),
    path("calls/operator/", calls.OperatorView.as_view()),
    path("calls/history/", calls.HistoryView.as_view()),
    path("calls/audio/<str:pk>/", calls.AudioView.as_view()),
    path("calls/names/", calls.NamesView.as_view()),
    path("calls/search/", calls.SearchView.as_view()),
    path("calls/recordings/", calls.RecordingView.as_view()),
    path("calls/sms/outbox/", calls.SmsOutboxView.as_view()),
    path("calls/sms/report/", calls.SmsReportView.as_view()),
    path("calls/sms/inbox/", calls.SmsInboxView.as_view()),
    # KKN — kompyuter nazorati (agent shartnomasi: KKN/docs/api.md)
    path("kkn/pair/", kkn.PairView.as_view()),
    path("kkn/ingest/", kkn.IngestView.as_view()),
    path("kkn/ping/", kkn.PingView.as_view()),
    path("kkn/commands/", kkn.CommandListCreateView.as_view()),
    path("kkn/commands/<uuid:pk>/ack/", kkn.CommandAckView.as_view()),
    path("kkn/commands/<uuid:pk>/cancel/", kkn.CommandCancelView.as_view()),
    path("kkn/settings/", kkn.SettingsView.as_view()),
    *router.urls,
]
