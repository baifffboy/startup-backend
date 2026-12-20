"""Ограниченный набор открытых источников для MVP."""
import asyncio, hashlib, html, os, re, secrets
from urllib.parse import quote_plus, urlparse
import httpx

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
RETRY_DELAY = 0.7  # пауза перед повтором при 429/503
STEAM_MAX = 10

# (название, шаблон URL, как определить наличие)
NICK_SITES = [
    ("GitHub", "https://github.com/{u}", "status"),
    ("GitLab", "https://gitlab.com/{u}", "gitlab"),
    ("Habr", "https://habr.com/ru/users/{u}/", "status"),
    ("DEV", "https://dev.to/{u}", "status"),
    ("Keybase", "https://keybase.io/{u}", "status"),
    ("Telegram", "https://t.me/{u}", "telegram"),
    ("ВКонтакте", "https://vk.com/{u}", "status"),
    ("Pinterest", "https://www.pinterest.com/{u}/", "pinterest"),
    ("Steam", "https://steamcommunity.com/id/{u}", "steam"),
]


def _item(kind, title, url, desc, source, confidence):
    return {"kind": kind, "title": title, "url": url, "description": desc,
            "source": source, "confidence": round(confidence, 2)}


async def _get(client, url, **kw):
    """GET с одним повтором при 429/503 (площадки ограничивают частые запросы)."""
    r = await client.get(url, **kw)
    if r.status_code in (429, 503):
        await asyncio.sleep(RETRY_DELAY)
        r = await client.get(url, **kw)
    return r


def _profile(name, nick, url):
    return _item("profile", f"{name}: @{nick}", url,
                 f"Найден публичный профиль с никнеймом «{nick}». Совпадение ника не доказывает, что аккаунт ваш.",
                 name, 0.45)


def _telegram_exists(page):
    # у существующего пользователя/канала/бота есть заголовок и фото профиля;
    # у несуществующего имени Telegram отдаёт общую страницу без них
    return "tgme_page_title" in page or "tgme_page_photo_image" in page


async def check_nick(client, nick, name, tpl, mode):
    url = tpl.format(u=quote_plus(nick))
    try:
        if mode == "gitlab":
            r = await _get(client, "https://gitlab.com/api/v4/users", params={"username": nick}, headers=UA)
            data = r.json() if r.status_code == 200 else []
            # регистр ника не важен: сравниваем без учёта регистра и берём написание с площадки
            hit = [u for u in data if str(u.get("username", nick)).casefold() == nick.casefold()]
            if not hit:
                return None
            real = hit[0].get("username", nick)
            return _profile(name, real, tpl.format(u=quote_plus(real)))
        if mode == "pinterest":
            # главная страница профиля Pinterest отвечает 200 даже для несуществующих имён,
            # поэтому проверяем через oEmbed: 200 — профиль есть, 404 — нет
            probe = "https://www.pinterest.com/oembed.json?url=" + quote_plus(url)
            r = await _get(client, probe, headers=UA, follow_redirects=True)
            return _profile(name, nick, url) if r.status_code == 200 else None
        r = await _get(client, url, headers=UA, follow_redirects=True)
    except (httpx.HTTPError, ValueError):
        return None
    if r.status_code != 200:
        return None
    if mode == "telegram" and not _telegram_exists(r.text):
        return None
    return _profile(name, nick, url)


_STEAM_LINK = re.compile(r'<a class="searchPersonaName" href="([^"]+)">([^<]*)</a>')


async def check_steam(client, nick):
    """Steam: личный URL (/id/ник) + поиск по отображаемому имени — под одним именем может быть много аккаунтов."""
    found = {}

    async def vanity():
        url = f"https://steamcommunity.com/id/{quote_plus(nick)}"
        try:
            r = await _get(client, url, headers=UA, follow_redirects=True)
        except httpx.HTTPError:
            return
        if r.status_code == 200 and "The specified profile could not be found" not in r.text:
            found[url.lower()] = (url, nick, 0.45, "личный URL")

    async def search():
        sid = secrets.token_hex(12)
        try:
            r = await _get(client, "https://steamcommunity.com/search/SearchCommunityAjax",
                           params={"text": nick, "filter": "users", "sessionid": sid, "steamid_user": "false", "page": 1},
                           headers={**UA, "Cookie": f"sessionid={sid}"})
            if r.status_code != 200:
                return
            page = r.json().get("html", "")
        except (httpx.HTTPError, ValueError, AttributeError):
            return
        for url, persona in _STEAM_LINK.findall(page):
            url, persona = html.unescape(url), html.unescape(persona).strip()
            if not url.startswith("https://steamcommunity.com/"):
                continue
            last = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
            if persona.casefold() == nick.casefold() or last.casefold() == nick.casefold():
                found.setdefault(url.lower(), (url, persona, 0.4, "имя профиля"))

    await asyncio.gather(vanity(), search())
    items = []
    for url, persona, conf, how in list(found.values())[:STEAM_MAX]:
        items.append(_item("profile", f"Steam: {persona}", url,
                           f"Найден профиль Steam ({how} совпадает с «{nick}»). С одним именем может быть несколько аккаунтов — проверьте, какой из них ваш.",
                           "Steam", conf))
    return items


async def check_nicks(client, nicks):
    tasks = [check_steam(client, n) if s[2] == "steam" else check_nick(client, n, s[0], s[1], s[2])
             for n in nicks for s in NICK_SITES]
    out = []
    for r in await asyncio.gather(*tasks):
        if isinstance(r, list):
            out.extend(r)
        elif r:
            out.append(r)
    return out


def _clean(text, n=200):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()[:n]


async def _json(client, url, **kw):
    try:
        r = await _get(client, url, headers={**UA, **kw.pop("headers", {})}, **kw)
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


async def check_publications(client, nick):
    """Публикации человека: статьи, записи, комментарии на площадках с открытым API (без ключей)."""
    async def github():
        d = await _json(client, "https://api.github.com/search/issues", params={"q": f"author:{nick}", "per_page": 5},
                        headers={"Accept": "application/vnd.github+json"})
        return [_item("publication", f"GitHub: {_clean(i.get('title'), 120)}", i["html_url"],
                      "Обсуждение или запрос на GitHub от этого автора.", "GitHub", 0.45)
                for i in (d or {}).get("items", []) if i.get("html_url")]

    async def dev():
        d = await _json(client, "https://dev.to/api/articles", params={"username": nick.lower(), "per_page": 5})
        return [_item("publication", f"DEV: {_clean(a.get('title'), 120)}", a["url"],
                      _clean(a.get("description")) or "Статья на DEV.", "DEV", 0.45)
                for a in (d if isinstance(d, list) else []) if a.get("url")]

    async def hn():
        d = await _json(client, "https://hn.algolia.com/api/v1/search_by_date",
                        params={"tags": f"author_{nick}", "hitsPerPage": 5})
        return [_item("publication", f"Hacker News: {_clean(h.get('title') or h.get('comment_text'), 120)}",
                      f"https://news.ycombinator.com/item?id={h['objectID']}",
                      "Запись или комментарий автора на Hacker News.", "Hacker News", 0.45)
                for h in (d or {}).get("hits", [])
                if h.get("objectID") and str(h.get("author", "")).casefold() == nick.casefold()]

    async def telegram():
        try:
            r = await _get(client, f"https://t.me/s/{quote_plus(nick)}", headers=UA, follow_redirects=True)
        except httpx.HTTPError:
            return []
        if r.status_code == 200 and "tgme_channel_info" in r.text:
            return [_item("publication", f"Telegram: публичные посты @{nick}", f"https://t.me/s/{quote_plus(nick)}",
                          "У этого имени есть публичный канал с открытой лентой записей.", "Telegram", 0.45)]
        return []

    parts = await asyncio.gather(github(), dev(), hn(), telegram(), return_exceptions=True)
    return [i for p in parts if isinstance(p, list) for i in p]


async def published_contacts(client, nick):
    """Email, который человек сам указал в публичном профиле GitHub."""
    d = await _json(client, f"https://api.github.com/users/{quote_plus(nick)}", headers={"Accept": "application/vnd.github+json"})
    if isinstance(d, dict) and d.get("email"):
        return [_item("contact", f"Email в профиле GitHub: {d['email']}", d.get("html_url") or f"https://github.com/{nick}",
                      "Адрес указан в открытом профиле и виден всем.", "GitHub", 0.9)]
    return []


async def check_nick_extras(client, nick):
    a, b = await asyncio.gather(check_publications(client, nick), published_contacts(client, nick), return_exceptions=True)
    return [i for p in (a, b) if isinstance(p, list) for i in p]


async def hn_mentions(client, term, label, kind="mention", exclude=None):
    """Упоминания другими людьми (комментарии и записи Hacker News), без ключей."""
    d = await _json(client, "https://hn.algolia.com/api/v1/search",
                    params={"query": f'"{term}"', "tags": "(story,comment)", "hitsPerPage": 8})
    out = []
    for h in (d or {}).get("hits", []):
        if exclude and str(h.get("author", "")).casefold() == exclude.casefold():
            continue
        blob = " ".join(str(h.get(k) or "") for k in ("title", "comment_text", "story_text", "url", "story_title"))
        if term.casefold() not in html.unescape(blob).casefold() or not h.get("objectID"):
            continue
        title = _clean(h.get("title") or h.get("story_title") or h.get("comment_text"), 120)
        out.append(_item(kind, f"Hacker News: {title}", f"https://news.ycombinator.com/item?id={h['objectID']}",
                         _clean(h.get("comment_text") or h.get("story_text")) or "Упоминание на Hacker News.",
                         f"Hacker News ({label})", 0.6 if kind == "contact" else 0.4))
    return out


async def check_email(client, email):
    out = []
    h = hashlib.md5(email.strip().lower().encode()).hexdigest()
    try:
        r = await client.get(f"https://gravatar.com/avatar/{h}?d=404", headers=UA)
        if r.status_code == 200:
            out.append(_item("photo", "Публичный Gravatar-аватар", f"https://gravatar.com/avatar/{h}",
                             "К этому email привязан публичный аватар.", "Gravatar", 0.95))
    except httpx.HTTPError:
        pass
    d = await _json(client, f"https://gravatar.com/{h}.json", follow_redirects=True)
    entry = ((d or {}).get("entry") or [{}])[0] if isinstance(d, dict) else {}
    for p in entry.get("phoneNumbers") or []:
        out.append(_item("contact", f"Телефон в профиле Gravatar: {p.get('value')}", f"https://gravatar.com/{h}",
                         "Номер указан в открытом профиле Gravatar.", "Gravatar", 0.9))
    for e in entry.get("emails") or []:
        if str(e.get("value", "")).casefold() != email.strip().casefold():
            out.append(_item("contact", f"Другой email в профиле Gravatar: {e.get('value')}", f"https://gravatar.com/{h}",
                             "Адрес указан в открытом профиле Gravatar.", "Gravatar", 0.9))
    for a in entry.get("accounts") or []:
        if str(a.get("url", "")).startswith("http"):
            out.append(_item("profile", f"Gravatar: {a.get('name') or a.get('shortname') or 'аккаунт'}", a["url"],
                             "Аккаунт привязан к открытому профилю Gravatar.", "Gravatar", 0.7))
    key = os.getenv("HIBP_API_KEY")
    if key:
        try:
            r = await client.get(
                f"https://haveibeenpwned.com/api/v3/breachedaccount/{quote_plus(email)}?truncateResponse=false",
                headers={**UA, "hibp-api-key": key})
            if r.status_code == 200:
                for b in r.json():
                    out.append(_item("email_exposure", f"Утечка: {b.get('Name')}",
                                     f"https://haveibeenpwned.com/PwnedWebsites#{b.get('Name')}",
                                     f"Email найден в утечке ({b.get('BreachDate')}). Данные: {', '.join(b.get('DataClasses', [])[:5])}.",
                                     "Have I Been Pwned", 0.95))
        except httpx.HTTPError:
            pass
    return out


async def web_mentions(client, query, label, kind):
    key = os.getenv("BRAVE_API_KEY")
    if not key:
        return []
    try:
        r = await client.get("https://api.search.brave.com/res/v1/web/search",
                             params={"q": query, "count": 8},
                             headers={"X-Subscription-Token": key, "Accept": "application/json"})
        if r.status_code != 200:
            return []
        res = r.json().get("web", {}).get("results", [])
    except (httpx.HTTPError, ValueError):
        return []
    return [_item(kind, x.get("title", "Без названия"), x["url"],
                  (x.get("description") or "")[:240], f"Поиск: {label}", 0.4) for x in res]


def manual_links(ident):
    q = quote_plus(f'"{ident}"')
    return [_item("manual", f"Поиск Google по «{ident}»", f"https://www.google.com/search?q={q}",
                  "Автоматический поиск не подключён — проверьте выдачу вручную.", "Google", 0.2),
            _item("manual", f"Поиск Яндекс по «{ident}»", f"https://yandex.ru/search/?text={q}",
                  "Автоматический поиск не подключён — проверьте выдачу вручную.", "Яндекс", 0.2)]
