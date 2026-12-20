"""Тесты новых возможностей /api/audit: несколько email и телефонов, регистр ников, публикации, упоминания, контакты."""
import httpx
import pytest

pytest.importorskip("fastapi")
from test_audit import audit, flat, reset_limiter  # noqa: E402,F401


def test_several_emails_and_phones_are_all_checked(mock_http, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    audit(emails=["a@b.com", "c@d.org"], phones=["+7 900 000-00-01", "+7 900 000-00-02"])
    brave = [c for c in mock_http if "brave" in c]
    assert len(brave) == 4
    assert len([c for c in mock_http if "gravatar.com/avatar" in c]) == 2


def test_emails_and_phones_deduplicated_and_merged_with_single_fields(mock_http, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    audit(email="A@b.com", emails=["a@B.com", "c@d.org"], phone="+7 (900) 000-00-01", phones=["79000000001", "+7 900 000-00-02"])
    assert len([c for c in mock_http if "brave" in c]) == 4


def test_nickname_case_does_not_matter(mock_http):
    mock_http.overrides["github.com/Ivan"] = httpx.Response(200, text="profile")
    res = audit(nicknames=["Ivan", "ivan", "@IVAN"])
    assert len([c for c in mock_http if "github.com/Ivan" in c]) == 1
    assert [i["title"] for i in flat(res)].count("GitHub: @Ivan") == 1


def test_publications_and_mentions_by_others_in_report(mock_http):
    mock_http.overrides["dev.to/api/articles"] = httpx.Response(
        200, json=[{"title": "Post", "url": "https://dev.to/ivan/post", "description": "d"}])
    mock_http.overrides["hn.algolia.com/api/v1/search?"] = httpx.Response(
        200, json={"hits": [{"objectID": "9", "author": "alice", "comment_text": "met ivan at the conf"}]})
    res = audit(nicknames=["ivan"])
    assert any(i["category"] == "Публикации" and i["source"] == "DEV" for i in flat(res))
    assert any(i["category"] == "Упоминания" and i["source"].startswith("Hacker News") for i in flat(res))


def test_published_contact_in_github_profile_is_high_risk(mock_http):
    mock_http.overrides["api.github.com/users/ivan"] = httpx.Response(200, json={"email": "ivan@example.com"})
    res = audit(nicknames=["ivan"])
    hit = [i for i in flat(res) if i["kind"] == "contact"]
    assert hit and hit[0]["risk"] == "high" and hit[0]["category"] == "Контактные данные"


def test_vk_and_telegram_accounts_found_by_nick(mock_http):
    mock_http.overrides["vk.com/ivan"] = httpx.Response(200, text="page")
    titles = [i["title"] for i in flat(audit(nicknames=["ivan"]))]
    assert "ВКонтакте: @ivan" in titles and "Telegram: @ivan" in titles
