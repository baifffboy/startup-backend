"""Тесты логики эндпоинта /api/audit: вызываем функцию напрямую, внешние сервисы — заглушки."""
import asyncio
import pytest

pytest.importorskip("fastapi")
from fastapi import HTTPException, Request  # noqa: E402
import httpx  # noqa: E402
from app import main  # noqa: E402


class FakeRequest(Request):
    def __init__(self, ip="1.1.1.1"):
        super().__init__({"type": "http", "client": (ip, 1), "headers": [], "method": "POST", "path": "/"})


@pytest.fixture(autouse=True)
def reset_limiter():
    main._hits.clear()
    yield
    main._hits.clear()


def audit(**kw):
    kw.setdefault("consent", True)
    ip = kw.pop("_ip", "1.1.1.1")
    return asyncio.run(main.audit(main.AuditRequest(**kw), FakeRequest(ip)))


def flat(res):
    return [i for g in res["groups"].values() for i in g]


def test_requires_consent(mock_http):
    with pytest.raises(HTTPException) as e:
        audit(nicknames=["ivan"], consent=False)
    assert e.value.status_code == 400 and not mock_http


def test_requires_some_identifier(mock_http):
    with pytest.raises(HTTPException) as e:
        audit()
    assert e.value.status_code == 400


@pytest.mark.parametrize("nick", ["bad nick", "a/b", "x" * 41, "!", "a;b"])
def test_rejects_bad_nicknames(mock_http, nick):
    with pytest.raises(HTTPException) as e:
        audit(nicknames=[nick])
    assert e.value.status_code == 400 and not mock_http


def test_accepts_cyrillic_dotted_nicknames(mock_http):
    res = audit(nicknames=["иван.петров-1"])
    assert res["summary"]["total"] >= 2


def test_nickname_search_end_to_end(mock_http):
    res = audit(nicknames=["@ivan"])
    titles = [i["title"] for i in flat(res)]
    assert "GitHub: @ivan" in titles and "GitLab: @ivan" in titles and "Telegram: @ivan" in titles
    assert res["summary"]["total"] == len(flat(res))
    assert set(res["summary"]) >= {"total", "high", "medium", "low", "sources_checked"}
    assert res["disclaimer"]


def test_steam_accounts_with_same_name_are_all_reported(mock_http):
    rows = "".join(f'<a class="searchPersonaName" href="https://steamcommunity.com/profiles/{i}">ivan</a>' for i in (1, 2, 3))
    mock_http.overrides["SearchCommunityAjax"] = httpx.Response(200, json={"success": 1, "html": rows})
    res = audit(nicknames=["ivan"])
    assert len([i for i in flat(res) if i["source"] == "Steam"]) == 3


def test_duplicate_nicknames_checked_once(mock_http):
    res = audit(nicknames=["ivan", "@ivan", "ivan"])
    assert len([c for c in mock_http if "github.com/ivan" in c]) == 1
    assert [i["title"] for i in flat(res)].count("GitHub: @ivan") == 1


def test_results_sorted_by_risk_and_ids_unique(mock_http, monkeypatch):
    monkeypatch.setenv("HIBP_API_KEY", "k")
    mock_http.overrides["haveibeenpwned"] = httpx.Response(
        200, json=[{"Name": "X", "BreachDate": "2020", "DataClasses": ["Emails"]}])
    res = audit(nicknames=["ivan"], email="a@b.com")
    items = flat(res)
    ids = sorted(i["id"] for i in items)
    assert ids == list(range(1, len(items) + 1))
    order = {"high": 0, "medium": 1, "low": 2}
    for group in res["groups"].values():
        ranks = [order[i["risk"]] for i in group]
        assert ranks == sorted(ranks)
    first_group = next(iter(res["groups"].values()))
    assert order[first_group[0]["risk"]] == min(order[i["risk"]] for i in items)
    assert res["summary"]["high"] >= 1


def test_every_item_has_required_fields(mock_http):
    res = audit(full_name="Иван Иванов", city="Москва", email="a@b.com", phone="+79001112233", nicknames=["ivan"])
    for i in flat(res):
        assert {"id", "category", "title", "url", "description", "source", "confidence", "risk", "recommendation"} <= set(i)
        assert i["url"].startswith("http") and i["risk"] in {"low", "medium", "high"}
        assert 0 <= i["confidence"] <= 1 and i["recommendation"]["text"]


def test_one_failing_service_does_not_break_audit(mock_http, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    mock_http.overrides["brave"] = httpx.Response(200, json={"web": {"results": [{"title": "no url"}]}})
    res = audit(full_name="Иван", nicknames=["ivan"])
    assert any(i["title"] == "GitHub: @ivan" for i in flat(res))


def test_all_services_down_still_returns_manual_links(mock_http):
    def boom(r):
        raise httpx.ConnectError("offline")
    for site in ("github", "gitlab", "gravatar", "t.me", "habr", "dev.to", "keybase", "pinterest", "steam"):
        mock_http.overrides[site] = boom
    res = audit(email="a@b.com", nicknames=["ivan"])
    assert flat(res) and all(i["kind"] == "manual" for i in flat(res))


def test_brave_mentions_for_name_phone_email(mock_http, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    mock_http.overrides["brave"] = httpx.Response(200, json={"web": {"results": [{"title": "T", "url": "https://e.com", "description": "d"}]}})
    res = audit(full_name="Иван", phone="+7900", email="a@b.com")
    cats = {i["category"] for i in flat(res)}
    assert "Упоминания" in cats and "Контактные данные" in cats
    queries = [c for c in mock_http if "brave" in c]
    assert len(queries) == 3


def test_name_with_city_is_in_query(mock_http, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    audit(full_name="Иван Иванов", city="Казань")
    q = [c for c in mock_http if "brave" in c][0]
    assert "%D0%9A%D0%B0%D0%B7%D0%B0%D0%BD%D1%8C" in q or "Казань" in q


def test_rate_limit_per_ip(mock_http):
    for _ in range(main.RATE_LIMIT):
        main.check_rate("9.9.9.9")
    with pytest.raises(HTTPException) as e:
        main.check_rate("9.9.9.9")
    assert e.value.status_code == 429
    main.check_rate("8.8.8.8")


def test_rate_limit_window_expires(monkeypatch):
    t = {"now": 1000.0}
    monkeypatch.setattr(main.time, "monotonic", lambda: t["now"])
    for _ in range(main.RATE_LIMIT):
        main.check_rate("1.2.3.4")
    t["now"] += main.RATE_WINDOW + 1
    main.check_rate("1.2.3.4")


def test_rate_limiter_purges_idle_ips(monkeypatch):
    t = {"now": 0.0}
    monkeypatch.setattr(main.time, "monotonic", lambda: t["now"])
    for i in range(10001):
        main._hits[f"ip{i}"].append(0.0)
    t["now"] = main.RATE_WINDOW + 5
    main.check_rate("fresh")
    assert len(main._hits) < 10001 and "fresh" in main._hits


def test_sixth_audit_request_from_same_ip_is_limited(mock_http):
    for _ in range(5):
        audit(nicknames=["ivan"])
    with pytest.raises(HTTPException) as e:
        audit(nicknames=["ivan"])
    assert e.value.status_code == 429
