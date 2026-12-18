import asyncio, os
from typing import List, Optional
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field

from . import sources
from .scoring import enrich, CATEGORY_TITLES

app = FastAPI(title="Digital Footprint Audit API", version="0.1.0")
origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])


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
async def audit(req: AuditRequest):
    if not req.consent:
        raise HTTPException(400, "Необходимо согласие на обработку введённых идентификаторов.")
    nicks = [n.strip().lstrip("@") for n in req.nicknames if n.strip()]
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
        results = [i for part in await asyncio.gather(*jobs) for i in part]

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
