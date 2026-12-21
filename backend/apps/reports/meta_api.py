"""Meta (Facebook / Instagram) Graph API: faqat o'qish so'rovlari.

Token `settings.META_ACCESS_TOKEN` dan olinadi (deploy/set-meta.sh). U so'rov manziliga emas,
`Authorization: Bearer` sarlavhasiga qo'yiladi — log va xato xabarlarida ko'rinmaydi.
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

FB_HOST = "https://graph.facebook.com"
IG_HOST = "https://graph.instagram.com"
TIMEOUT = 20


class MetaError(Exception):
    """Meta xato qaytardi yoki ulanib bo'lmadi."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def token():
    t = (settings.META_ACCESS_TOKEN or "").strip()
    if not t:
        raise MetaError("META_ACCESS_TOKEN kiritilmagan (deploy/set-meta.sh).")
    return t


def is_instagram_login_token(t):
    """«Instagram API with Instagram Login» tokenlari IGAA... bilan boshlanadi."""
    return t.startswith("IG")


def get(path, params=None, host=FB_HOST, bearer=None):
    """GET so'rovi. `path` — «/me», «/<id>/media» ko'rinishida (versiya o'zi qo'shiladi)."""
    bearer = bearer or token()
    url = f"{host}/{settings.META_GRAPH_VERSION}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (https, o'zimizning host)
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8")).get("error", {})
        except Exception:
            err = {}
        raise MetaError(err.get("message") or f"HTTP {e.code}", err.get("code")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise MetaError(f"Ulanib bo'lmadi: {e}") from None


def debug_token(t):
    """Token turi, muddati va ruxsatlari. App ID va Secret kerak (ixtiyoriy sozlama)."""
    if not (settings.META_APP_ID and settings.META_APP_SECRET):
        raise MetaError("META_APP_ID/META_APP_SECRET kiritilmagan")
    app = f"{settings.META_APP_ID}|{settings.META_APP_SECRET}"
    return get("/debug_token", {"input_token": t}, bearer=app).get("data", {})
