import asyncio, os, re, time
from collections import defaultdict, deque
from typing import List, Optional
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from . import sources
from .scoring import enrich

app = FastAPI(title="Digital Footprint Audit API", version="0.1.0")
DEFAULT_ORIGINS = (
    "http://localhost:8080,http://127.0.0.1:8080,"
    "http://localhost:5173,http://127.0.0.1:5173"
)
origins = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", DEFAULT_ORIGINS).split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    allow_credentials=False,
    max_age=600,
)


NICK_RE = re.compile(r"^[\w.\-]{1,40}$")
RATE_LIMIT, RATE_WINDOW = 5, 60  # запросов на IP за окно (сек)
_hits = defaultdict(deque)


def check_rate(ip: str):
    now, q = time.monotonic(), _hits[ip]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        raise HTTPException(429, "Слишком много запросов, попробуйте через минуту.")
    q.append(now)
    if len(_hits) > 10000:  # не даём словарю расти бесконечно
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > RATE_WINDOW]:
            del _hits[k]


class AuditRequest(BaseModel):
    full_name: Optional[str] = Field(None, max_length=120)
    city: Optional[str] = Field(None, max_length=80)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, max_length=32)
    nicknames: List[str] = Field(default_factory=list, max_length=5)
    consent: bool = False


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/audit")
async def audit(req: AuditRequest, request: Request):
    check_rate(request.client.host if request.client else "unknown")
    if not req.consent:
        raise HTTPException(400, "Необходимо согласие на обработку введённых идентификаторов.")
    nicks = list(dict.fromkeys(n.strip().lstrip("@") for n in req.nicknames if n.strip()))
    if any(not NICK_RE.match(n) for n in nicks):
        raise HTTPException(400, "Никнейм: до 40 символов — буквы, цифры, _, . и -.")
    if not any([req.full_name, req.email, req.phone, nicks]):
        raise HTTPException(400, "Укажите хотя бы один идентификатор.")

    # Идентификаторы используются только внутри запроса и нигде не сохраняются.
    async with httpx.AsyncClient(timeout=8) as client:
        jobs = [sources.check_nicks(client, nicks)] if nicks else []
        if req.email:
            jobs.append(sources.check_email(client, str(req.email)))
        if req.full_name:
            q = f'"{req.full_name}"' + (f" {req.city}" if req.city else "")
            jobs.append(sources.web_mentions(client, q, "ФИО", "mention"))
        if req.phone:
            jobs.append(sources.web_mentions(client, f'"{req.phone}"', "телефон", "contact"))
        if req.email:
            jobs.append(sources.web_mentions(client, f'"{req.email}"', "email", "contact"))
        parts = await asyncio.gather(*jobs, return_exceptions=True)
        results = [i for part in parts if not isinstance(part, Exception) for i in part]

    for ident in [req.full_name, str(req.email) if req.email else None, req.phone, *nicks]:
        if ident:
            results += sources.manual_links(ident)

    items = [enrich(r) for r in results]
    for n, it in enumerate(items, 1):
        it["id"] = n
    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda x: (order[x["risk"]], -x["confidence"]))
    groups = {}
    for it in items:
        groups.setdefault(it["category"], []).append(it)
    return {
        "summary": {
            "total": len(items),
            **{k: sum(1 for i in items if i["risk"] == k) for k in order},
            "sources_checked": [s[0] for s in sources.NICK_SITES],
        },
        "groups": groups,
        "disclaimer": "Сервис не гарантирует полноту поиска и не удаляет данные: удаление вы выполняете самостоятельно. "
                      "Совпадение ника или имени не доказывает, что найденное относится к вам.",
    }
