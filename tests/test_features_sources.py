"""Тесты новых возможностей: ВК, регистр ников, публикации, упоминания, опубликованные контакты."""
import asyncio
import httpx
from app import sources


def run(coro):
    return asyncio.run(coro)


def client_with(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _nick(handler, nick, site):
    name, tpl, mode = next(s for s in sources.NICK_SITES if s[0] == site)
    async with client_with(handler) as c:
        return await sources.check_nick(c, nick, name, tpl, mode)


def test_vk_is_checked_by_status():
    assert any(s[0] == "ВКонтакте" and s[1] == "https://vk.com/{u}" for s in sources.NICK_SITES)
    assert run(_nick(lambda r: httpx.Response(200, text="x"), "ivan", "ВКонтакте"))["url"] == "https://vk.com/ivan"
    assert run(_nick(lambda r: httpx.Response(404), "ivan", "ВКонтакте")) is None


def test_gitlab_nick_case_does_not_matter():
    res = run(_nick(lambda r: httpx.Response(200, json=[{"username": "IvanPetrov"}]), "ivanpetrov", "GitLab"))
    assert res and res["url"] == "https://gitlab.com/IvanPetrov" and res["title"] == "GitLab: @IvanPetrov"
    assert run(_nick(lambda r: httpx.Response(200, json=[{"username": "someone_else"}]), "ivan", "GitLab")) is None


async def _call(fn, handler, *a, **k):
    async with client_with(handler) as c:
        return await fn(c, *a, **k)


def pub_handler(**over):
    def h(r):
        u = str(r.url)
        for key, val in over.items():
            if key in u:
                return val
        return httpx.Response(404)
    return h


def test_publications_from_github_dev_hn_and_telegram_channel():
    h = pub_handler(**{
        "api.github.com/search/issues": httpx.Response(200, json={"items": [{"title": "Fix bug", "html_url": "https://github.com/o/r/issues/1"}]}),
        "dev.to/api/articles": httpx.Response(200, json=[{"title": "My post", "url": "https://dev.to/ivan/my-post", "description": "about"}]),
        "hn.algolia.com": httpx.Response(200, json={"hits": [{"objectID": "7", "author": "IVAN", "comment_text": "<p>hello</p>"},
                                                              {"objectID": "8", "author": "other", "comment_text": "x"}]}),
        "t.me/s/ivan": httpx.Response(200, text='<div class="tgme_channel_info">'),
    })
    res = run(_call(sources.check_publications, h, "ivan"))
    assert {i["source"] for i in res} == {"GitHub", "DEV", "Hacker News", "Telegram"}
    assert all(i["kind"] == "publication" for i in res)
    hn = [i for i in res if i["source"] == "Hacker News"]
    assert len(hn) == 1 and hn[0]["url"].endswith("id=7")


def test_publications_survive_errors_and_garbage():
    def boom(r):
        raise httpx.ConnectError("down")
    assert run(_call(sources.check_publications, boom, "ivan")) == []
    assert run(_call(sources.check_publications, lambda r: httpx.Response(200, text="<html>no json</html>"), "ivan")) == []


def test_published_email_from_github_profile():
    res = run(_call(sources.published_contacts, pub_handler(**{"api.github.com/users/ivan": httpx.Response(
        200, json={"email": "ivan@example.com", "html_url": "https://github.com/ivan"})}), "ivan"))
    assert res and res[0]["kind"] == "contact" and "ivan@example.com" in res[0]["title"] and res[0]["confidence"] >= 0.9
    assert run(_call(sources.published_contacts, pub_handler(**{"api.github.com/users/ivan": httpx.Response(200, json={"email": None})}), "ivan")) == []


def test_hn_mentions_by_others_only_and_exact_term():
    hits = [{"objectID": "1", "author": "me", "comment_text": "I am ivan_dev"},
            {"objectID": "2", "author": "alice", "comment_text": "talked to <i>ivan_dev</i> today"},
            {"objectID": "3", "author": "bob", "comment_text": "unrelated fuzzy match"}]
    h = pub_handler(**{"hn.algolia.com": httpx.Response(200, json={"hits": hits})})
    res = run(_call(sources.hn_mentions, h, "ivan_dev", "ник", "mention", exclude="ME"))
    assert [i["url"][-1] for i in res] == ["2"] and res[0]["kind"] == "mention" and res[0]["source"] == "Hacker News (ник)"
    contact = run(_call(sources.hn_mentions, pub_handler(**{"hn.algolia.com": httpx.Response(200, json={"hits": [
        {"objectID": "5", "author": "x", "comment_text": "write to a@b.com"}]})}), "a@b.com", "email", "contact"))
    assert contact and contact[0]["kind"] == "contact" and contact[0]["confidence"] == 0.6


def test_gravatar_profile_phone_other_email_and_accounts():
    prof = {"entry": [{"phoneNumbers": [{"type": "mobile", "value": "+7 900 111-22-33"}],
                       "emails": [{"value": "a@b.com"}, {"value": "work@b.com"}],
                       "accounts": [{"name": "Telegram", "url": "https://t.me/ivan"}]}]}
    h = pub_handler(**{".json": httpx.Response(200, json=prof), "gravatar.com/avatar": httpx.Response(404)})
    res = run(_call(sources.check_email, h, "A@b.com"))
    titles = [i["title"] for i in res]
    assert any("+7 900 111-22-33" in t for t in titles) and any("work@b.com" in t for t in titles)
    assert not any(t.endswith("a@b.com") for t in titles)
    assert any(i["url"] == "https://t.me/ivan" and i["kind"] == "profile" for i in res)
