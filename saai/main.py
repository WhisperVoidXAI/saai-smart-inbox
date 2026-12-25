from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from email.utils import make_msgid

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import mail as mailbox
from .config import ROOT, Settings
from .llm import Gemini
from .read import KINDS, URGENCY
from .service import SAMPLES, TEAM, Refused, Service, iso, now

log = logging.getLogger("saai")


class By(BaseModel):
    by: str = Field(default="", max_length=60)


class Send(By):
    body: str = Field(max_length=20000)
    seen: int


class Verify(By):
    how: str = Field(max_length=300)


class Assign(By):
    team: str


class Fact(BaseModel):
    topic: str = Field(min_length=2, max_length=40)
    text: str = Field(min_length=5, max_length=600)


class Try(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    addr: str = Field(pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$", max_length=120)
    subject: str = Field(default="", max_length=150)
    body: str = Field(min_length=3, max_length=6000)


def create_app(settings: Settings | None = None, llm: Gemini | None = None, box=None) -> FastAPI:
    s = settings or Settings()
    svc = Service(s, llm, box)
    users = dict(reversed(u.strip().split(":", 1)) for u in s.users.split(",") if ":" in u)      # key -> name

    async def watch():
        while True:
            try:
                if s.imap_host and svc.box:
                    await svc.poll()
                if svc.llm.enabled:
                    await svc.analyse_waiting()
            except Exception:                           # a dropped connection must not end the watch
                log.exception("could not check the mailbox")
            await asyncio.sleep(max(15, s.check_every))

    @asynccontextmanager
    async def life(app):
        task = asyncio.create_task(watch())
        yield
        task.cancel()

    app = FastAPI(title="Saai", docs_url="/api/docs", redoc_url=None, lifespan=life)
    app.state.svc = svc
    static = ROOT / "static"

    def user(x_access_key: str = Header(default="")) -> str:
        """Empty when no keys are set: then the name chosen on screen is used."""
        if not users:
            return ""
        for key, name in users.items():
            if hmac.compare_digest(x_access_key.encode(), key.encode()):
                return name
        raise HTTPException(401, "أدخل مفتاح الدخول الخاص بك.")

    @app.exception_handler(Refused)
    async def refused(_: Request, e: Refused):
        return JSONResponse({"detail": str(e)}, 409)

    @app.exception_handler(KeyError)
    async def missing(_: Request, e: KeyError):
        return JSONResponse({"detail": "هذه المحادثة غير موجودة."}, 404)

    @app.middleware("http")
    async def headers(req: Request, call):
        r = await call(req)
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        if not req.url.path.startswith("/api/docs"):
            r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        if not req.url.path.startswith("/api/"):
            r.headers["Cache-Control"] = "no-cache"
        return r

    @app.get("/api/setup")
    def setup(me: str = Depends(user)):
        c = svc.company()
        return {"company": c["name"], "address": c["address"], "me": me, "live": svc.live, "model": svc.llm.enabled, "kinds": KINDS, "urgency": URGENCY,
                "teams": list(TEAM.values()), "people": [] if users else ["رنا", "سالم", "هدى"]}

    @app.get("/api/threads", dependencies=[Depends(user)])
    def threads():
        return svc.threads()

    @app.get("/api/threads/{tid}", dependencies=[Depends(user)])
    def thread(tid: int):
        return svc.thread(tid)

    @app.post("/api/threads/{tid}/send")
    def send(tid: int, b: Send, me: str = Depends(user)):
        try:
            return svc.send(tid, b.body, me or b.by, b.seen)
        except OSError:                                 # covers every smtplib error
            log.exception("could not send")
            raise HTTPException(502, "رفض خادم البريد الإرسال. لم يُرسل الرد، ونصه ما زال أمامك.")

    @app.post("/api/threads/{tid}/verify")
    def verify(tid: int, b: Verify, me: str = Depends(user)):
        return svc.verify(tid, me or b.by, b.how)

    @app.post("/api/threads/{tid}/close")
    def close(tid: int, b: By, me: str = Depends(user)):
        return svc.close(tid, me or b.by)

    @app.post("/api/threads/{tid}/assign")
    def assign(tid: int, b: Assign, me: str = Depends(user)):
        return svc.assign(tid, me or b.by, b.team)

    @app.post("/api/threads/{tid}/read", dependencies=[Depends(user)])
    async def read_again(tid: int):
        await svc.analyse(svc.thread(tid)["last"])
        return svc.thread(tid)

    @app.post("/api/try", dependencies=[Depends(user)])
    async def try_message(b: Try):
        """Puts a message in the inbox as if a customer had sent it."""
        if svc.live:
            raise HTTPException(409, "البريد الحقيقي موصول. أرسل رسالة إلى عنوان الشركة بدلاً من ذلك.")
        mid = svc.receive({"msgid": make_msgid(domain="try.example"), "name": b.name.strip(), "addr": b.addr.lower(), "reply_to": "", "subject": b.subject.strip() or "بلا عنوان",
                           "body": mailbox.new_part(b.body), "links": [], "files": [], "refs": [], "auth": "", "bulk": False, "auto": False, "ts": iso(now())})
        await svc.analyse(mid)
        return next(t for t in svc.threads() if t["last"] == mid)

    @app.get("/api/stats", dependencies=[Depends(user)])
    def stats():
        return svc.stats()

    @app.get("/api/company", dependencies=[Depends(user)])
    def company():
        return svc.company()

    @app.post("/api/facts", dependencies=[Depends(user)])
    def add_fact(b: Fact):
        return svc.save_fact(b.topic, b.text)

    @app.put("/api/facts/{fid}", dependencies=[Depends(user)])
    def edit_fact(fid: str, b: Fact):
        return svc.save_fact(b.topic, b.text, fid)

    @app.delete("/api/facts/{fid}", dependencies=[Depends(user)])
    def delete_fact(fid: str):
        return svc.delete_fact(fid)

    @app.get("/api/metrics", dependencies=[Depends(user)])
    def metrics():
        f = SAMPLES / "metrics.json"
        if not f.exists():
            raise HTTPException(404, "لم تُقس الدقة بعد.")
        return json.loads(f.read_text("utf-8"))

    @app.get("/")
    def home():
        return FileResponse(static / "index.html")

    app.mount("/static", StaticFiles(directory=static), name="static")
    return app
