"""The inbox: conversations, drafts, approval and the record of who did what."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import statistics
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import make_msgid

from . import mail as mailbox
from . import read
from .config import ROOT, Settings
from .hours import Hours
from .llm import Gemini, LLMError
from .safety import TRICKS, inspect

log = logging.getLogger("saai")
SAMPLES = ROOT / "data" / "samples"
TARGET = {"high": 60, "normal": 240, "low": 960}        # open minutes until the first reply is due
TEAM = {"sales": "المبيعات", "support": "الدعم", "complaint": "الإدارة", "billing": "المحاسبة", "job": "الموارد البشرية", "promo": "بلا متابعة", "other": "الاستقبال"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads(id INTEGER PRIMARY KEY, subject TEXT, addr TEXT, name TEXT, state TEXT DEFAULT 'open', kind TEXT, urgency TEXT, team TEXT,
  since TEXT, due TEXT, verified TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, thread INTEGER, out INTEGER, msgid TEXT UNIQUE, ts TEXT, mail TEXT, flags TEXT DEFAULT '[]',
  analysis TEXT, draft TEXT DEFAULT '', error TEXT DEFAULT '', by TEXT DEFAULT '', waited REAL, edited INTEGER);
CREATE INDEX IF NOT EXISTS by_thread ON messages(thread);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, ts TEXT, thread INTEGER, by TEXT, action TEXT, detail TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS store(key TEXT PRIMARY KEY, value TEXT);
"""


class Refused(ValueError):
    """An action that the rules do not allow, with the reason in Arabic."""


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def key_of(m: dict) -> str:
    return hashlib.sha256(f"{m['addr']}|{m['subject']}|{m['body']}".encode()).hexdigest()[:16]


def tidy(t: str) -> str:
    return re.sub(r"[ \t]+\n", "\n", t.replace("\r", "")).strip()


class Service:
    def __init__(self, s: Settings, llm: Gemini | None = None, box=None):
        self.s, self.llm, self.hours = s, llm or Gemini(s), Hours(s)
        s.data_dir.mkdir(parents=True, exist_ok=True)
        self.lock, self.reading = threading.RLock(), set()
        self.box = box or (mailbox.Mailbox(s) if s.mail_user and (s.imap_host or s.smtp_host) else None)
        self.live = bool(box or (s.smtp_host and s.mail_user))
        f = SAMPLES / "demo.json"
        self.saved = json.loads(f.read_text("utf-8")) if s.seed_demo and f.exists() else {}
        with self.db() as d:
            d.executescript(SCHEMA)
            if not d.execute("SELECT 1 FROM store WHERE key='company'").fetchone():
                self._put(d, "company", json.loads((SAMPLES / "company.json").read_text("utf-8")))
                if s.seed_demo:
                    self._seed(d)

    @contextmanager
    def db(self):
        with self.lock:
            d = sqlite3.connect(self.s.data_dir / "saai.db")
            d.row_factory = sqlite3.Row
            try:
                with d:
                    yield d
            finally:
                d.close()

    @staticmethod
    def _put(d, key, value):
        d.execute("INSERT OR REPLACE INTO store VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    @staticmethod
    def _get(d, key, default=None):
        r = d.execute("SELECT value FROM store WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def company(self) -> dict:
        with self.db() as d:
            return self._get(d, "company")

    @staticmethod
    def _log(d, thread, by, action, detail=""):
        d.execute("INSERT INTO log(ts,thread,by,action,detail) VALUES(?,?,?,?,?)", (iso(now()), thread, by, action, detail))

    # receiving

    def _seed(self, d):
        t = now()
        items = json.loads((SAMPLES / "inbox.json").read_text("utf-8"))
        for m in sorted(items, key=lambda x: -x["ago"]):
            mail = {"reply_to": "", "auth": "", "links": [], "files": [], "refs": [], "bulk": False, "auto": False, **m, "ts": iso(self.hours.back(t, m["ago"])),
                    "msgid": f"<{m['id']}@demo.example>"}
            mid = self._add(d, mail)
            if mid and (r := self.saved.get(key_of(mail))):
                self._apply(d, mid, r)
            if mid and m.get("answered"):
                row = d.execute("SELECT thread,draft FROM messages WHERE id=?", (mid,)).fetchone()
                a = m["answered"]
                self._store_reply(d, row["thread"], mail, a.get("body") or row["draft"], a["by"], self.hours.back(t, a["ago"]), make_msgid(domain="demo.example"))

    def _thread_for(self, d, m) -> int | None:
        """The conversation this email belongs to. The sender has to be the same person."""
        for ref in reversed(m.get("refs", [])):
            r = d.execute("SELECT t.id FROM messages m JOIN threads t ON t.id=m.thread WHERE m.msgid=? AND t.addr=?", (ref, m["addr"])).fetchone()
            if r:
                return r[0]
        return None

    def _add(self, d, m) -> int | None:
        if d.execute("SELECT 1 FROM messages WHERE msgid=?", (m["msgid"],)).fetchone():
            return None
        flags = inspect(m, self._get(d, "company"))
        tid = self._thread_for(d, m)
        if tid is None:
            tid = d.execute("INSERT INTO threads(subject,addr,name,since,due) VALUES(?,?,?,?,?)",
                            (m["subject"], m["addr"], m["name"], m["ts"], iso(self.hours.add(datetime.fromisoformat(m["ts"]), TARGET["normal"])))).lastrowid
        else:
            t = d.execute("SELECT state FROM threads WHERE id=?", (tid,)).fetchone()
            if t["state"] != "open":                    # written again: the clock starts now
                d.execute("UPDATE threads SET state='open',since=?,due=?,verified='' WHERE id=?",
                          (m["ts"], iso(self.hours.add(datetime.fromisoformat(m["ts"]), TARGET["normal"])), tid))
            else:
                d.execute("UPDATE threads SET verified='' WHERE id=?", (tid,))
        return d.execute("INSERT INTO messages(thread,out,msgid,ts,mail,flags) VALUES(?,0,?,?,?,?)",
                         (tid, m["msgid"], m["ts"], json.dumps(m, ensure_ascii=False), json.dumps(flags, ensure_ascii=False))).lastrowid

    def receive(self, m: dict) -> int | None:
        with self.db() as d:
            return self._add(d, m)

    def _apply(self, d, mid: int, r: dict):
        row = d.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
        m, flags = json.loads(row["mail"]), [f for f in json.loads(row["flags"]) if f["code"] not in TRICKS]
        if m.get("bulk") or m.get("auto"):
            r = {**r, "needs_reply": False}
        if r["trick"]:
            flags.append({"level": "high", "code": r["trick"], "text": f"«{r['trick_quote']}»: {TRICKS[r['trick']]}"})
        if any(f["level"] == "high" for f in flags):
            r = {**r, "needs_reply": False}             # the draft must not reach whoever wrote this
        company = self._get(d, "company")
        d.execute("UPDATE messages SET analysis=?,flags=?,draft=?,error='' WHERE id=?",
                  (json.dumps(r, ensure_ascii=False), json.dumps(flags, ensure_ascii=False), read.draft(r, m["name"], company["signature"]), mid))
        t = d.execute("SELECT * FROM threads WHERE id=?", (row["thread"],)).fetchone()
        rank = list(TARGET)
        urgency = r["urgency"] if not t["urgency"] or t["state"] != "open" else min(r["urgency"], t["urgency"], key=rank.index)
        due = iso(self.hours.add(datetime.fromisoformat(t["since"]), TARGET[urgency]))
        d.execute("UPDATE threads SET kind=?,urgency=?,team=?,due=? WHERE id=?", (r["kind"], urgency, t["team"] or TEAM[r["kind"]], due, t["id"]))

    async def analyse(self, mid: int) -> None:
        if mid in self.reading:
            return
        self.reading.add(mid)
        try:
            with self.db() as d:
                row = d.execute("SELECT * FROM messages WHERE id=? AND out=0", (mid,)).fetchone()
                if not row:
                    return
                past = [{"out": x["out"], "body": json.loads(x["mail"])["body"]} for x in
                        d.execute("SELECT * FROM messages WHERE thread=? AND id<? ORDER BY id", (row["thread"], mid))]
                company = self._get(d, "company")
            m = json.loads(row["mail"])
            try:
                r = await read.understand(self.llm, self.s.model, company["name"], company["facts"], m, past)
            except LLMError as e:
                with self.db() as d:
                    d.execute("UPDATE messages SET error=? WHERE id=?", (str(e), mid))
                return
            with self.db() as d:
                self._apply(d, mid, r)
        finally:
            self.reading.discard(mid)

    async def analyse_waiting(self) -> None:
        with self.db() as d:
            ids = [r[0] for r in d.execute("SELECT m.id FROM messages m JOIN threads t ON t.id=m.thread WHERE m.out=0 AND m.analysis IS NULL AND t.state='open' ORDER BY m.id LIMIT 10")]
        for i in ids:
            await self.analyse(i)

    async def poll(self) -> int:
        """Fetches new email from the real mailbox."""
        with self.db() as d:
            last = self._get(d, "last_uid", 0)
        raws, newest = await asyncio.to_thread(self.box.fetch, last)
        n = 0
        for raw in raws:
            try:
                m = mailbox.parse(raw)
            except Exception:                           # one broken email must not stop the others
                log.exception("could not read an email")
                continue
            n += self.receive(m) is not None
        with self.db() as d:
            self._put(d, "last_uid", newest)
        return n

    # reading

    def _card(self, d, t, full=False) -> dict:
        rows = d.execute("SELECT * FROM messages WHERE thread=? ORDER BY id", (t["id"],)).fetchall()
        last = [r for r in rows if not r["out"]][-1]
        a, flags = json.loads(last["analysis"] or "null"), json.loads(last["flags"])
        c = {**{k: t[k] for k in ("id", "subject", "name", "addr", "state", "kind", "urgency", "team", "since", "due", "verified")}, "last": last["id"],
             "danger": any(f["level"] == "high" for f in flags), "summary": a["summary"] if a else "", "read": bool(a), "error": last["error"],
             "blanks": len(a["missing"]) if a and last["draft"] else 0, "needs_reply": bool(a and a["needs_reply"]), "files": len(json.loads(last["mail"])["files"])}
        if t["state"] == "open":
            c["left"] = round(self.hours.between(now(), datetime.fromisoformat(t["due"])))
            c["waited"] = round(self.hours.between(datetime.fromisoformat(t["since"]), now()))
        if full:
            facts = {f["id"]: f for f in self._get(d, "company")["facts"]}
            c.update(analysis=a, flags=flags, draft=last["draft"], facts={i: facts[i] for p in (a or {}).get("parts", []) for i in p["facts"] if i in facts},
                     messages=[{"id": r["id"], "out": bool(r["out"]), "ts": r["ts"], "by": r["by"], **{k: json.loads(r["mail"]).get(k) for k in ("name", "addr", "subject", "body", "files")}} for r in rows],
                     log=[dict(x) for x in d.execute("SELECT ts,by,action,detail FROM log WHERE thread=? ORDER BY id", (t["id"],))])
        return c

    def threads(self) -> list[dict]:
        """Urgent first, then by how soon the reply is due. Advertising last."""
        with self.db() as d:
            cards = [self._card(d, t) for t in d.execute("SELECT * FROM threads")]
        opened = sorted((c for c in cards if c["state"] == "open"), key=lambda c: (c["kind"] == "promo", c["urgency"] != "high", c["due"]))
        return opened + sorted((c for c in cards if c["state"] != "open"), key=lambda c: c["since"], reverse=True)

    def thread(self, tid: int) -> dict:
        with self.db() as d:
            return self._card(d, self._row(d, tid), full=True)

    @staticmethod
    def _row(d, tid):
        t = d.execute("SELECT * FROM threads WHERE id=?", (tid,)).fetchone()
        if not t:
            raise KeyError(tid)
        return t

    # decisions

    def _store_reply(self, d, tid, m, body, by, at: datetime, msgid):
        t = d.execute("SELECT * FROM threads WHERE id=?", (tid,)).fetchone()
        drafted = d.execute("SELECT draft FROM messages WHERE thread=? AND out=0 ORDER BY id DESC", (tid,)).fetchone()[0]
        edited = None if not drafted or read.BLANK.search(drafted) else int(tidy(drafted) != tidy(body))
        reply = {"name": self._get(d, "company")["name"], "addr": self._get(d, "company")["address"], "subject": m["subject"], "body": body, "files": []}
        d.execute("INSERT INTO messages(thread,out,msgid,ts,mail,by,waited,edited) VALUES(?,1,?,?,?,?,?,?)",
                  (tid, msgid, iso(at), json.dumps(reply, ensure_ascii=False), by, self.hours.between(datetime.fromisoformat(t["since"]), at), edited))
        d.execute("UPDATE threads SET state='answered' WHERE id=?", (tid,))
        d.execute("INSERT INTO log(ts,thread,by,action) VALUES(?,?,?,?)", (iso(at), tid, by, "موافقة على الرد وإرساله"))

    def send(self, tid: int, body: str, by: str, seen: int) -> dict:
        """The only way an email leaves. It needs a named person who saw the newest message."""
        body, by = tidy(body), by.strip()
        if not by:
            raise Refused("اختر اسم الموظف الذي يوافق على الرد.")
        if not body:
            raise Refused("الرد فارغ.")
        if read.BLANK.search(body):
            raise Refused("في الرد فراغ لم يكتمل. أكمله أو احذفه قبل الإرسال.")
        with self.lock, self.db() as d:                 # held while sending, so two people cannot answer together
            t = self._row(d, tid)
            c = self._card(d, t)
            if c["state"] != "open":
                raise Refused("هذه المحادثة مغلقة أو رُد عليها.")
            if c["last"] != seen:
                raise Refused("وصلت رسالة أحدث في هذه المحادثة. اقرأها ثم أرسل.")
            if c["danger"] and not t["verified"]:
                raise Refused("الرسالة مشبوهة. تأكد من المرسل بطريقة أخرى وسجّل ذلك قبل الرد.")
            last = json.loads(d.execute("SELECT mail FROM messages WHERE id=?", (seen,)).fetchone()[0])
            company = self._get(d, "company")
            out = mailbox.compose(self.s.mail_from or self.s.mail_user or company["address"], company["name"], t["addr"], last["subject"], body, last["msgid"], last.get("refs", []))
            if self.live:
                self.box.send(out)
            self._store_reply(d, tid, last, body, by, now(), str(out["Message-ID"]))
        return self.thread(tid)

    def verify(self, tid: int, by: str, how: str) -> dict:
        if not by.strip() or len(how.strip()) < 5:
            raise Refused("اكتب اسمك وكيف تأكدت من المرسل.")
        with self.db() as d:
            self._row(d, tid)
            d.execute("UPDATE threads SET verified=? WHERE id=?", (by.strip(), tid))
            self._log(d, tid, by.strip(), "تأكيد هوية المرسل", how.strip())
        return self.thread(tid)

    def close(self, tid: int, by: str) -> dict:
        if not by.strip():
            raise Refused("اختر اسم الموظف.")
        with self.db() as d:
            if self._row(d, tid)["state"] == "open":
                d.execute("UPDATE threads SET state='closed' WHERE id=?", (tid,))
                self._log(d, tid, by.strip(), "إغلاق المحادثة بلا رد")
        return self.thread(tid)

    def assign(self, tid: int, by: str, team: str) -> dict:
        if team not in TEAM.values():
            raise Refused("قسم غير معروف.")
        with self.db() as d:
            self._row(d, tid)
            d.execute("UPDATE threads SET team=? WHERE id=?", (team, tid))
            self._log(d, tid, by.strip() or "موظف", "تحويل المحادثة", team)
        return self.thread(tid)

    # company information

    def save_fact(self, topic: str, text: str, fid: str = "") -> dict:
        with self.db() as d:
            c = self._get(d, "company")
            f = next((x for x in c["facts"] if x["id"] == fid), None)
            if f:
                f.update(topic=topic.strip(), text=text.strip())
            else:
                c["facts"].append({"id": f"k{1 + max([int(x['id'][1:]) for x in c['facts']], default=0)}", "topic": topic.strip(), "text": text.strip()})
            self._put(d, "company", c)
            return c

    def delete_fact(self, fid: str) -> dict:
        with self.db() as d:
            c = self._get(d, "company")
            c["facts"] = [f for f in c["facts"] if f["id"] != fid]
            self._put(d, "company", c)
            return c

    # numbers

    def stats(self) -> dict:
        cards = self.threads()
        waiting = [c for c in cards if c["state"] == "open" and c["kind"] != "promo" and not c["danger"]]
        with self.db() as d:
            sent = d.execute("SELECT waited,edited FROM messages WHERE out=1").fetchall()
            recent = [dict(r) for r in d.execute("SELECT l.ts,l.by,l.action,l.detail,l.thread,t.name,t.subject FROM log l JOIN threads t ON t.id=l.thread ORDER BY l.ts DESC,l.id DESC LIMIT 30")]
        kept = [r["edited"] for r in sent if r["edited"] is not None]
        teams = {}
        for c in waiting:
            x = teams.setdefault(c["team"] or "لم تُقرأ بعد", {"waiting": 0, "late": 0})
            x["waiting"] += 1
            x["late"] += c["left"] < 0
        kinds = {}
        for c in cards:
            if c["kind"]:
                kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
        return {"waiting": len(waiting), "late": sum(c["left"] < 0 for c in waiting), "danger": sum(c["danger"] and c["state"] == "open" for c in cards),
                "oldest": max(waiting, key=lambda c: c["waited"], default=None), "answered": len(sent), "teams": teams, "kinds": kinds, "log": recent,
                "response": round(statistics.median(r["waited"] for r in sent)) if sent else None, "kept": {"n": len(kept), "same": kept.count(0)}}
