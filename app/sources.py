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
            if r.status_code != 200 or not r.json():
                return None
            return _profile(name, nick, url)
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
