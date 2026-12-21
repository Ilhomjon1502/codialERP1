"""Meta (Instagram/Facebook) tokenini tekshiradi: kim, qaysi ruxsatlar, qaysi sahifa, Instagram va reklama akkaunti.

Faqat o'qiydi, hech narsa yozmaydi va tokenni chiqarmaydi.
"""

from datetime import UTC, datetime

from django.core.management.base import BaseCommand, CommandError

from apps.reports import meta_api as meta

# Ishimiz uchun kerakli ruxsatlar: (nomi, nima uchun)
WANTED = [
    ("pages_show_list", "sahifalar ro'yxati"),
    ("pages_read_engagement", "sahifa postlari va izohlari"),
    ("leads_retrieval", "Lead Ads lidlarini olish"),
    ("ads_read", "reklama sarfi va natijalari"),
    ("ads_management", "reklama izohlari"),
    ("instagram_basic", "Instagram profil va postlar"),
    ("instagram_manage_comments", "Instagram izohlari"),
    ("instagram_manage_insights", "Instagram statistikasi"),
    ("instagram_manage_messages", "Instagram direct"),
    ("business_management", "Business Manager"),
    ("instagram_business_basic", "Instagram Login: profil"),
    ("instagram_business_manage_comments", "Instagram Login: izohlar"),
    ("instagram_business_manage_insights", "Instagram Login: statistika"),
]


def _try(fn, *a, **kw):
    try:
        return fn(*a, **kw), None
    except meta.MetaError as e:
        return None, str(e)


class Command(BaseCommand):
    help = "Meta tokenini tekshirish (profil, ruxsatlar, sahifa, Instagram, reklama akkaunti)"

    def line(self, text=""):
        self.stdout.write(text)

    def handle(self, *args, **opts):
        try:
            t = meta.token()
        except meta.MetaError as e:
            raise CommandError(str(e)) from e
        if meta.is_instagram_login_token(t):
            self.instagram_login(t)
        else:
            self.facebook_login(t)
        self.token_info(t)

    # ---- Facebook Login tokeni (sahifa, reklama, Instagram Business) ----
    def facebook_login(self, t):
        me, err = _try(meta.get, "/me", {"fields": "id,name"})
        if err:
            raise CommandError(f"Token qabul qilinmadi: {err}")
        self.line(f"Token turi: Facebook ({me.get('name')}, id {me.get('id')})")

        perms, err = _try(meta.get, "/me/permissions")
        if err:
            self.line(f"Ruxsatlar o'qilmadi (sahifa tokeni bo'lishi mumkin): {err}")
        else:
            given = {p["permission"] for p in perms.get("data", []) if p.get("status") == "granted"}
            self.line("")
            self.line("Ruxsatlar:")
            for name, why in WANTED:
                if name.startswith("instagram_business_"):
                    continue
                self.line(f"  {'✓' if name in given else '✗'} {name} — {why}")
            extra = sorted(given - {n for n, _ in WANTED})
            if extra:
                self.line("  Boshqa berilganlar: " + ", ".join(extra))

        pages, err = _try(
            meta.get,
            "/me/accounts",
            {"fields": "id,name,tasks,instagram_business_account{id,username,followers_count,media_count}", "limit": 25},
        )
        self.line("")
        if err:
            self.line(f"Sahifalar: o'qilmadi — {err}")
        else:
            data = pages.get("data", [])
            self.line(f"Facebook sahifalar: {len(data)} ta")
            for p in data:
                ig = p.get("instagram_business_account")
                ig_txt = (
                    f"Instagram @{ig.get('username')} ({ig.get('followers_count', '?')} obunachi, "
                    f"{ig.get('media_count', '?')} post)"
                    if ig
                    else "Instagram ulanmagan"
                )
                self.line(f"  • {p.get('name')} — {ig_txt}")
                if ig:
                    self.recent_media(ig["id"], meta.FB_HOST, "/media")

        ads, err = _try(
            meta.get, "/me/adaccounts", {"fields": "id,name,account_status,currency,amount_spent", "limit": 25}
        )
        self.line("")
        if err:
            self.line(f"Reklama akkauntlari: o'qilmadi — {err}")
        else:
            data = ads.get("data", [])
            self.line(f"Reklama akkauntlari: {len(data)} ta")
            for a in data:
                st = {1: "faol", 2: "o'chirilgan", 3: "to'lov muammosi", 7: "ko'rib chiqilmoqda"}.get(
                    a.get("account_status"), a.get("account_status")
                )
                self.line(f"  • {a.get('name')} ({a.get('id')}) — {st}, {a.get('currency')}")
                self.insights(a["id"])

    # ---- Instagram Login tokeni (to'g'ridan-to'g'ri profil) ----
    def instagram_login(self, t):
        me, err = _try(
            meta.get,
            "/me",
            {"fields": "user_id,username,account_type,media_count,followers_count"},
            host=meta.IG_HOST,
        )
        if err:
            raise CommandError(f"Token qabul qilinmadi: {err}")
        self.line(
            f"Token turi: Instagram Login — @{me.get('username')} ({me.get('account_type')}), "
            f"{me.get('followers_count', '?')} obunachi, {me.get('media_count', '?')} post"
        )
        self.line("Reklama (Marketing API) va Lead Ads bu token bilan ochilmaydi — ular uchun Facebook tokeni kerak.")
        self.line("")
        self.recent_media("me", meta.IG_HOST, "/media")

    def recent_media(self, ig_id, host, suffix):
        path = f"/{ig_id}{suffix}"
        media, err = _try(
            meta.get,
            path,
            {"fields": "id,timestamp,media_type,comments_count,like_count,permalink", "limit": 5},
            host=host,
        )
        if err:
            self.line(f"    postlar o'qilmadi — {err}")
            return
        items = media.get("data", [])
        total_comments = sum(m.get("comments_count") or 0 for m in items)
        self.line(f"    oxirgi {len(items)} post, jami izoh: {total_comments}")
        for m in items:
            if m.get("comments_count"):
                _, cerr = _try(meta.get, f"/{m['id']}/comments", {"fields": "id,text,username", "limit": 1}, host=host)
                self.line(
                    "    izohlarni o'qish: " + ("✓ ishlaydi" if not cerr else f"✗ {cerr}")
                )
                break

    def insights(self, ad_account_id):
        ins, err = _try(
            meta.get,
            f"/{ad_account_id}/insights",
            {"fields": "spend,impressions,clicks,actions", "date_preset": "last_7d"},
        )
        if err:
            self.line(f"    sarf o'qilmadi — {err}")
            return
        data = ins.get("data", [])
        if not data:
            self.line("    oxirgi 7 kunda reklama sarfi yo'q")
            return
        d = data[0]
        leads = sum(
            int(float(a.get("value", 0))) for a in d.get("actions", []) if a.get("action_type") in ("lead", "onsite_conversion.lead_grouped")
        )
        self.line(
            f"    oxirgi 7 kun: sarf {d.get('spend')}, ko'rish {d.get('impressions')}, "
            f"klik {d.get('clicks')}, lid {leads}"
        )

    # ---- Token muddati (App ID/Secret bo'lsa) ----
    def token_info(self, t):
        info, err = _try(meta.debug_token, t)
        self.line("")
        if err:
            self.line(f"Token muddati: aniqlanmadi ({err})")
            return
        exp = info.get("expires_at") or 0
        if not exp:
            self.line("Token muddati: tugamaydi")
        else:
            when = datetime.fromtimestamp(exp, tz=UTC)
            days = (when - datetime.now(UTC)).days
            self.line(f"Token muddati: {when:%d.%m.%Y} ({days} kun qoldi)")
        self.line(f"Token egasi turi: {info.get('type')}, ilova: {info.get('application')}")
