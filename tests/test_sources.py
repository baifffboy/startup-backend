import asyncio
import hashlib
import httpx
import pytest
from app import sources


def run(coro):
    return asyncio.run(coro)


def client_with(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _nick(handler, nick, site):
    name, tpl, mode = next(s for s in sources.NICK_SITES if s[0] == site)
    async with client_with(handler) as c:
        return await sources.check_nick(c, nick, name, tpl, mode)


def test_status_site_found_and_missing():
    ok = run(_nick(lambda r: httpx.Response(200, text="x"), "ivan", "GitHub"))
    assert ok and ok["kind"] == "profile" and ok["url"] == "https://github.com/ivan"
    assert run(_nick(lambda r: httpx.Response(404), "ivan", "GitHub")) is None


def test_gitlab_uses_api_and_empty_list_means_missing():
    seen = []

    def h(r):
        seen.append(str(r.url))
        return httpx.Response(200, json=[])
    assert run(_nick(h, "ghost", "GitLab")) is None
    assert "api/v4/users" in seen[0] and "username=ghost" in seen[0]
    found = run(_nick(lambda r: httpx.Response(200, json=[{"id": 5}]), "ivan", "GitLab"))
    assert found and found["url"] == "https://gitlab.com/ivan"


def test_gitlab_bad_json_is_handled():
    assert run(_nick(lambda r: httpx.Response(200, text="<html>login</html>"), "x", "GitLab")) is None


def test_telegram_requires_title_marker():
    assert run(_nick(lambda r: httpx.Response(200, text="<html>no</html>"), "x", "Telegram")) is None
    assert run(_nick(lambda r: httpx.Response(200, text='<div class="tgme_page_title">'), "x", "Telegram"))


def test_steam_not_found_text():
    assert run(_nick(lambda r: httpx.Response(200, text="The specified profile could not be found"), "x", "Steam")) is None
    assert run(_nick(lambda r: httpx.Response(200, text="ok"), "x", "Steam"))


def test_network_error_is_swallowed():
    def boom(r):
        raise httpx.ConnectError("down")
    assert run(_nick(boom, "ivan", "GitHub")) is None


def test_nick_is_url_encoded():
    seen = []

    def h(r):
        seen.append(str(r.url))
        return httpx.Response(404)
    run(_nick(h, "a/b?x", "GitHub"))
    assert "a%2Fb%3Fx" in seen[0]


def test_check_nicks_covers_all_sites():
    calls = []

    def h(r):
        calls.append(str(r.url))
        return httpx.Response(404)

    async def go():
        async with client_with(h) as c:
            return await sources.check_nicks(c, ["a", "b"])
    assert run(go()) == []
    assert len(calls) == 2 * len(sources.NICK_SITES)


def test_gravatar_uses_md5_of_lowercased_email():
    seen = []

    def h(r):
        seen.append(str(r.url))
        return httpx.Response(200, content=b"img")

    async def go():
        async with client_with(h) as c:
            return await sources.check_email(c, "  User@Example.COM ")
    res = run(go())
    digest = hashlib.md5(b"user@example.com").hexdigest()
    assert digest in seen[0]
    assert res and res[0]["kind"] == "photo" and res[0]["confidence"] > 0.9


def test_hibp_only_with_key_and_parses_breaches(monkeypatch):
    calls = []

    def h(r):
        calls.append(r)
        if "haveibeenpwned" in str(r.url):
            return httpx.Response(200, json=[{"Name": "Adobe", "BreachDate": "2013-10-04", "DataClasses": ["Emails", "Passwords"]}])
        return httpx.Response(404)

    async def go():
        async with client_with(h) as c:
            return await sources.check_email(c, "a@b.com")
    assert all(i["kind"] != "email_exposure" for i in run(go()))
    assert not any("haveibeenpwned" in str(r.url) for r in calls)
    monkeypatch.setenv("HIBP_API_KEY", "secret")
    res = run(go())
    breach = [i for i in res if i["kind"] == "email_exposure"]
    assert len(breach) == 1 and "Adobe" in breach[0]["title"] and "Passwords" in breach[0]["description"]
    hibp = [r for r in calls if "haveibeenpwned" in str(r.url)][0]
    assert hibp.headers["hibp-api-key"] == "secret"


def test_hibp_404_means_no_breach(monkeypatch):
    monkeypatch.setenv("HIBP_API_KEY", "k")

    async def go():
        async with client_with(lambda r: httpx.Response(404)) as c:
            return await sources.check_email(c, "a@b.com")
    assert run(go()) == []


def test_brave_disabled_without_key():
    async def go():
        async with client_with(lambda r: httpx.Response(500)) as c:
            return await sources.web_mentions(c, "q", "ФИО", "mention")
    assert run(go()) == []


def test_brave_parses_results_and_survives_errors(monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    payload = {"web": {"results": [{"title": "T", "url": "https://e.com", "description": "d" * 500}, {"url": "https://x.org"}]}}

    async def go(handler):
        async with client_with(handler) as c:
            return await sources.web_mentions(c, "q", "ФИО", "mention")
    res = run(go(lambda r: httpx.Response(200, json=payload)))
    assert [i["url"] for i in res] == ["https://e.com", "https://x.org"]
    assert len(res[0]["description"]) == 240 and res[1]["title"] == "Без названия"
    assert run(go(lambda r: httpx.Response(429))) == []
    assert run(go(lambda r: httpx.Response(200, text="not json"))) == []


def test_manual_links_are_encoded():
    links = sources.manual_links("Иван & Co")
    assert len(links) == 2 and all(l["kind"] == "manual" for l in links)
    assert all("&" not in l["url"].split("?", 1)[1].split("=", 1)[1] for l in links)
