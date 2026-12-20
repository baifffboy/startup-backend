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


def test_telegram_generic_page_means_missing_and_photo_marker_counts():
    assert run(_nick(lambda r: httpx.Response(200, text="<title>Telegram: Contact @x</title>"), "x", "Telegram")) is None
    assert run(_nick(lambda r: httpx.Response(200, text='<img class="tgme_page_photo_image">'), "x", "Telegram"))


def test_telegram_sends_browser_user_agent():
    seen = []

    def h(r):
        seen.append(r.headers["user-agent"])
        return httpx.Response(200, text='<div class="tgme_page_title">')
    run(_nick(h, "ivan", "Telegram"))
    assert "Mozilla/5.0" in seen[0] and "Chrome" in seen[0]


def test_rate_limited_request_is_retried_once(monkeypatch):
    monkeypatch.setattr(sources, "RETRY_DELAY", 0)
    n = {"c": 0}

    def h(r):
        n["c"] += 1
        return httpx.Response(429) if n["c"] == 1 else httpx.Response(200, text='<div class="tgme_page_title">')
    assert run(_nick(h, "ivan", "Telegram")) and n["c"] == 2
    n["c"] = 0
    assert run(_nick(lambda r: (n.__setitem__("c", n["c"] + 1), httpx.Response(429))[1], "ivan", "Telegram")) is None
    assert n["c"] == 2


def test_pinterest_uses_oembed_not_the_always_200_profile_page():
    seen = []

    def h(r):
        seen.append(str(r.url))
        if "oembed" in str(r.url):
            return httpx.Response(404)
        return httpx.Response(200, text="<html>Pinterest</html>")
    assert run(_nick(h, "ghost", "Pinterest")) is None
    assert "oembed.json" in seen[0] and "pinterest.com%2Fghost%2F" in seen[0]
    assert len(seen) == 1


def test_pinterest_found_links_to_profile_and_blocked_is_unknown():
    res = run(_nick(lambda r: httpx.Response(200, json={"type": "rich"}), "ivan", "Pinterest"))
    assert res and res["url"] == "https://www.pinterest.com/ivan/"
    assert run(_nick(lambda r: httpx.Response(403), "ivan", "Pinterest")) is None


def steam_html(*rows):
    return "".join(f'<div class="search_row"><a class="searchPersonaName" href="{u}">{n}</a><br /></div>' for u, n in rows)


async def _steam(handler, nick="blue"):
    async with client_with(handler) as c:
        return await sources.check_steam(c, nick)


def steam_handler(rows, vanity=404, seen=None):
    def h(r):
        if seen is not None:
            seen.append(r)
        if "SearchCommunityAjax" in str(r.url):
            return httpx.Response(200, json={"success": 1, "html": steam_html(*rows)})
        return httpx.Response(vanity, text="ok" if vanity == 200 else "")
    return h


def test_steam_returns_all_accounts_with_same_name():
    rows = [("https://steamcommunity.com/id/blue", "blue"),
            ("https://steamcommunity.com/profiles/76561198000000001", "Blue"),
            ("https://steamcommunity.com/profiles/76561198000000002", "BLUE"),
            ("https://steamcommunity.com/profiles/76561198000000003", "blue_sky"),
            ("https://steamcommunity.com/id/other", "someone")]
    res = run(_steam(steam_handler(rows)))
    assert [i["url"] for i in res] == [r[0] for r in rows[:3]]
    assert all(i["source"] == "Steam" and i["kind"] == "profile" for i in res)


def test_steam_matches_custom_url_and_dedupes_with_vanity_page():
    rows = [("https://steamcommunity.com/id/blue", "Totally Different")]
    res = run(_steam(steam_handler(rows, vanity=200)))
    assert len(res) == 1 and res[0]["url"] == "https://steamcommunity.com/id/blue"


def test_steam_vanity_only_when_search_fails():
    def h(r):
        if "SearchCommunityAjax" in str(r.url):
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, text="profile")
    assert len(run(_steam(h))) == 1
    assert run(_steam(lambda r: httpx.Response(200, text="The specified profile could not be found"))) == []


def test_steam_session_cookie_matches_param_and_filters_users():
    seen = []
    run(_steam(steam_handler([], seen=seen)))
    req = [r for r in seen if "SearchCommunityAjax" in str(r.url)][0]
    sid = req.url.params["sessionid"]
    assert sid and req.headers["cookie"] == f"sessionid={sid}"
    assert req.url.params["filter"] == "users" and req.url.params["text"] == "blue"


def test_steam_ignores_foreign_links_unescapes_names_and_caps_results():
    rows = [("https://evil.example/id/blue", "blue"), ("https://steamcommunity.com/id/a", "R&amp;B")]
    assert run(_steam(steam_handler(rows), nick="R&B"))[0]["title"] == "Steam: R&B"
    many = [(f"https://steamcommunity.com/profiles/{i}", "blue") for i in range(30)]
    assert len(run(_steam(steam_handler(many)))) == sources.STEAM_MAX
    assert run(_steam(steam_handler([rows[0]]))) == []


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
    # Steam делает 2 запроса (личный URL + поиск), остальные площадки — по одному
    assert len(calls) == 2 * (len(sources.NICK_SITES) + 1)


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
