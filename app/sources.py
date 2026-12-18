"""Ограниченный набор открытых источников для MVP."""
import asyncio, hashlib, os
from urllib.parse import quote_plus
import httpx

UA = {"User-Agent": "Mozilla/5.0 (DigitalFootprintAudit MVP)"}

# (название, шаблон URL, как определить наличие)
NICK_SITES = [
    ("GitHub", "https://github.com/{u}", "status"),
    ("GitLab", "https://gitlab.com/{u}", "gitlab"),
    ("Habr", "https://habr.com/ru/users/{u}/", "status"),
    ("DEV", "https://dev.to/{u}", "status"),
    ("Keybase", "https://keybase.io/{u}", "status"),
    ("Telegram", "https://t.me/{u}", "telegram"),
    ("Pinterest", "https://www.pinterest.com/{u}/", "status"),
    ("Steam", "https://steamcommunity.com/id/{u}", "steam"),
]


def _item(kind, title, url, desc, source, confidence):
    return {"kind": kind, "title": title, "url": url, "description": desc,
            "source": source, "confidence": round(confidence, 2)}


async def check_nick(client, nick, name, tpl, mode):
    url = tpl.format(u=quote_plus(nick))
    try:
        if mode == "gitlab":
            r = await client.get("https://gitlab.com/api/v4/users", params={"username": nick}, headers=UA)
            if r.status_code != 200 or not r.json():
                return None
            return _item("profile", f"{name}: @{nick}", url,
                         f"Найден публичный профиль с никнеймом «{nick}». Совпадение ника не доказывает, что аккаунт ваш.",
                         name, 0.45)
        r = await client.get(url, headers=UA, follow_redirects=True)
    except (httpx.HTTPError, ValueError):
        return None
    if r.status_code != 200:
        return None
    if mode == "telegram" and "tgme_page_title" not in r.text:
        return None
    if mode == "steam" and "The specified profile could not be found" in r.text:
        return None
    return _item("profile", f"{name}: @{nick}", url,
                 f"Найден публичный профиль с никнеймом «{nick}». Совпадение ника не доказывает, что аккаунт ваш.",
                 name, 0.45)


async def check_nicks(client, nicks):
    tasks = [check_nick(client, n, s[0], s[1], s[2]) for n in nicks for s in NICK_SITES]
    return [r for r in await asyncio.gather(*tasks) if r]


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
