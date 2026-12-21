from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.reports import meta_api


def run():
    out = StringIO()
    call_command("meta_check", stdout=out)
    return out.getvalue()


def test_requires_token(settings):
    settings.META_ACCESS_TOKEN = ""
    with pytest.raises(CommandError):
        run()


def test_facebook_token_summary_never_prints_token(settings, monkeypatch):
    settings.META_ACCESS_TOKEN = "EAAB" + "x" * 40
    settings.META_APP_ID = ""

    def fake(path, params=None, host=meta_api.FB_HOST, bearer=None):
        if path == "/me":
            return {"id": "1", "name": "Codial"}
        if path == "/me/permissions":
            return {"data": [{"permission": "ads_read", "status": "granted"},
                             {"permission": "leads_retrieval", "status": "declined"}]}
        if path == "/me/accounts":
            return {"data": [{"id": "9", "name": "Codial sahifa",
                              "instagram_business_account": {"id": "7", "username": "codial", "followers_count": 10, "media_count": 3}}]}
        if path == "/7/media":
            return {"data": [{"id": "m1", "comments_count": 2}]}
        if path == "/m1/comments":
            return {"data": []}
        if path == "/me/adaccounts":
            return {"data": [{"id": "act_1", "name": "Reklama", "account_status": 1, "currency": "UZS"}]}
        if path == "/act_1/insights":
            return {"data": [{"spend": "100", "impressions": "5", "clicks": "2",
                              "actions": [{"action_type": "lead", "value": "3"}]}]}
        raise meta_api.MetaError("kutilmagan: " + path)

    monkeypatch.setattr(meta_api, "get", fake)
    text = run()
    assert "Codial" in text and "@codial" in text and "lid 3" in text
    assert "✓ ads_read" in text and "✗ leads_retrieval" in text
    assert settings.META_ACCESS_TOKEN not in text


def test_instagram_login_token(settings, monkeypatch):
    settings.META_ACCESS_TOKEN = "IGAA" + "x" * 40
    settings.META_APP_ID = ""

    def fake(path, params=None, host=meta_api.FB_HOST, bearer=None):
        assert host == meta_api.IG_HOST
        if path == "/me":
            return {"username": "codial", "account_type": "BUSINESS", "followers_count": 5, "media_count": 1}
        return {"data": []}

    monkeypatch.setattr(meta_api, "get", fake)
    text = run()
    assert "Instagram Login" in text and "@codial" in text
