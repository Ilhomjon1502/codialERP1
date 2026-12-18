import logging

from django.apps import AppConfig
from django.contrib.auth.signals import user_logged_in

log = logging.getLogger(__name__)


def _on_login(sender, user, request=None, **kwargs):
    from . import operator

    try:
        operator.on_login(user)
    except Exception:  # noqa: BLE001 — operator belgilanmasa ham kirish buzilmasin
        log.exception("Telefon operatori belgilanmadi")


class CallsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.calls"
    verbose_name = "Qo'ng'iroqlar"

    def ready(self):
        user_logged_in.connect(_on_login, dispatch_uid="calls_operator_on_login")
