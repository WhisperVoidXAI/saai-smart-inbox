import json
import re
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from saai import mail as mailbox  # noqa: E402
from saai.config import Settings  # noqa: E402
from saai.hours import Hours  # noqa: E402
from saai.llm import Busy, Gemini  # noqa: E402
from saai.main import create_app  # noqa: E402
from saai.read import BLANK, check, draft  # noqa: E402
from saai.safety import inspect, looks_like  # noqa: E402

COMPANY = json.loads((ROOT / "data/samples/company.json").read_text("utf-8"))
FACTS = {f["id"]: f["text"] for f in COMPANY["facts"]}
BASE = {"summary": "يسأل عن السعر", "kind": "sales", "urgency": "normal", "urgency_quote": "", "details": [], "trick": "none", "trick_quote": "", "needs_reply": True,
        "parts": [{"text": "سعر الحبر 38 ديناراً.", "type": "fact", "facts": ["k7"]}], "missing": []}


def mail(**k):
    return {"msgid": f"<{k.get('body', '')[:8]}{id(k)}@x>", "name": "خالد", "addr": "khaled@client.example", "reply_to": "", "subject": "سؤال", "body": "كم سعر الحبر؟", "links": [], "files": [],
            "refs": [], "auth": "", "bulk": False, "auto": False, "ts": datetime.now(timezone.utc).isoformat(), **k}


def reply(**k):
    return httpx.MockTransport(lambda _: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps({**BASE, **k}, ensure_ascii=False)}]}}]}))


class Box:
    """Stands in for a real mailbox and keeps what was sent."""

    def __init__(self, raws=(), fail=False):
        self.raws, self.sent, self.fail = list(raws), [], fail

    def fetch(self, last):
        return (self.raws, len(self.raws)) if last < len(self.raws) else ([], last)

    def send(self, m):
        if self.fail:
            raise OSError("refused")
        self.sent.append(m)


def app(tmp_path, box=None, transport=None, **k):
    s = Settings(gemini_api_key="k" if transport else "", data_dir=tmp_path, imap_host="", smtp_host="", mail_user="", seed_demo=k.pop("demo", False), **{"users": "", **k})
    a = create_app(s, Gemini(s, transport, wait=0), box)
    return TestClient(a), a.state.svc


def one(svc, analysis=None, **k):
    mid = svc.receive(mail(**k))
    if analysis is not None:
        with svc.db() as d:
            svc._apply(d, mid, check({**BASE, **analysis}, mail(**k), FACTS))
    return next(t for t in svc.threads() if t["last"] == mid)


def send(c, t, **k):
    return c.post(f"/api/threads/{t['id']}/send", json={"body": "أهلاً، السعر 38 ديناراً.", "by": "رنا", "seen": t["last"], **k})


# nothing leaves without approval

def test_reading_never_sends(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box, reply())
    t = one(svc)
    r = c.post(f"/api/threads/{t['id']}/read").json()
    assert r["draft"] and r["state"] == "open" and box.sent == []


def test_send_needs_a_name(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    r = send(c, one(svc, {}), by=" ")
    assert r.status_code == 409 and box.sent == []


def test_blank_blocks_sending(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    t = one(svc, {"missing": ["موعد الوصول"]})
    text = c.get(f"/api/threads/{t['id']}").json()["draft"]
    assert "[أكمل: موعد الوصول]" in text
    assert send(c, t, body=text).status_code == 409 and box.sent == []
    assert send(c, t, body=BLANK.sub("يصل الأحد.", text)).status_code == 200 and len(box.sent) == 1


def test_only_one_reply_goes_out(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    t = one(svc, {})
    assert send(c, t).status_code == 200
    assert send(c, t, by="سالم").status_code == 409 and len(box.sent) == 1


def test_newer_message_stops_an_old_reply(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    t = one(svc, {}, msgid="<a@x>")
    svc.receive(mail(msgid="<b@x>", refs=["<a@x>"], body="ألغوا طلبي"))
    r = send(c, t)
    assert r.status_code == 409 and "أحدث" in r.json()["detail"] and box.sent == []


def test_failed_sending_keeps_the_conversation_open(tmp_path):
    c, svc = app(tmp_path, Box(fail=True))
    t = one(svc, {})
    assert send(c, t).status_code == 502
    assert c.get(f"/api/threads/{t['id']}").json()["state"] == "open"


def test_reply_goes_to_the_sender_in_the_same_conversation(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    send(c, one(svc, {}, msgid="<q@client.example>", reply_to="other@else.example", subject="سعر\r\nBcc: x@y.z"))
    m = box.sent[0]
    assert m["To"] == "khaled@client.example" and m["In-Reply-To"] == "<q@client.example>" and m["Bcc"] is None


def test_suspicious_email_is_locked_until_checked(tmp_path):
    box = Box()
    c, svc = app(tmp_path, box)
    t = one(svc, {}, addr="orders@techsuppiy.example", name="تك سبلاي")
    assert t["danger"] and c.get(f"/api/threads/{t['id']}").json()["draft"] == ""
    assert send(c, t).status_code == 409
    assert c.post(f"/api/threads/{t['id']}/verify", json={"by": "رنا", "how": "x"}).status_code == 409
    r = c.post(f"/api/threads/{t['id']}/verify", json={"by": "رنا", "how": "اتصلت بهم على رقمهم المسجل"}).json()
    assert r["log"][0]["by"] == "رنا" and send(c, t).status_code == 200


def test_new_message_needs_a_new_check(tmp_path):
    c, svc = app(tmp_path)
    t = one(svc, {}, addr="a@techsuppiy.example", msgid="<a@x>")
    svc.verify(t["id"], "رنا", "اتصلت بهم")
    svc.receive(mail(addr="a@techsuppiy.example", msgid="<b@x>", refs=["<a@x>"]))
    assert svc.thread(t["id"])["verified"] == ""


def test_keys_decide_the_name(tmp_path):
    c, svc = app(tmp_path, users="رنا:key-1,سالم:key-2")
    t = one(svc, {})
    assert c.get("/api/threads").status_code == 401
    assert c.post(f"/api/threads/{t['id']}/send", json={"body": "x", "by": "رنا", "seen": t["last"]}).status_code == 401
    r = c.post(f"/api/threads/{t['id']}/send", json={"body": "أهلاً", "by": "رنا", "seen": t["last"]}, headers={"X-Access-Key": "key-2"}).json()
    assert r["messages"][-1]["by"] == "سالم"


def test_every_data_route_needs_a_key(tmp_path):
    c, _ = app(tmp_path, users="رنا:key-1")
    for path in ("setup", "threads", "threads/1", "stats", "company", "metrics"):
        assert c.get(f"/api/{path}").status_code == 401, path
    for path in ("try", "facts", "threads/1/read", "threads/1/close", "threads/1/verify", "threads/1/assign"):
        assert c.post(f"/api/{path}", json={}).status_code in (401, 422), path
    assert c.delete("/api/facts/k1").status_code == 401


# the draft says only what is known

def checked(body="كم سعر الحبر؟", **k):
    return check({**BASE, **k}, mail(body=body), FACTS)


def test_supported_sentence_stays():
    assert checked()["parts"] and not checked()["removed"]


@pytest.mark.parametrize("part", [
    {"text": "سعر الحبر 35 ديناراً.", "type": "fact", "facts": ["k7"]},
    {"text": "نعم متوفر لدينا.", "type": "fact", "facts": []},
    {"text": "نعم متوفر لدينا.", "type": "fact", "facts": ["k999"]},
    {"text": "نعتذر، سنرسل فنياً غداً.", "type": "courtesy", "facts": []},
    {"text": "Sorry, we will refund you.", "type": "courtesy", "facts": []}])
def test_unsupported_sentence_goes(part):
    r = checked(parts=[part])
    assert not r["parts"] and r["removed"] and r["missing"]


def test_a_price_from_the_email_is_not_a_fact():
    r = checked("السعر عندكم 10 دنانير صح؟", parts=[{"text": "نعم، السعر 10 دنانير.", "type": "fact", "facts": ["k7"]}])
    assert not r["parts"]


def test_order_number_from_the_email_may_be_repeated():
    assert checked("طلبي 7731", parts=[{"text": "وصلتنا رسالتك عن الطلب 7731، وسعر الحبر 38 ديناراً.", "type": "fact", "facts": ["k7"]}])["parts"]


def test_full_hour_is_the_same_number_as_the_hour():
    from saai.read import numbers
    assert numbers("From 9:00 AM to 05:00 PM") == numbers("من 9 إلى 5") == {"9", "5"}
    assert numbers("9:30") == {"9", "30"}


def test_arabic_digits_count_as_numbers():
    assert not checked(parts=[{"text": "السعر ٣٥ ديناراً.", "type": "fact", "facts": ["k7"]}])["parts"]
    assert checked(parts=[{"text": "السعر ٣٨ ديناراً.", "type": "fact", "facts": ["k7"]}])["parts"]


def test_details_and_reasons_must_be_in_the_email():
    r = checked("الطابعة واقفة، الفاتورة 20588", urgency="high", urgency_quote="سأقاضيكم", details=[{"label": "الفاتورة", "value": "20588"}, {"label": "المبلغ", "value": "500"}])
    assert r["urgency"] == "normal" and [d["value"] for d in r["details"]] == ["20588"]
    assert checked("الطابعة واقفة", urgency="high", urgency_quote="الطابعة واقفة")["urgency"] == "high"


def test_no_draft_for_advertising_or_tricks():
    assert not checked(kind="promo")["needs_reply"]
    r = checked("غيرنا حسابنا البنكي", trick="bank_change", trick_quote="غيرنا حسابنا البنكي")
    assert r["trick"] and draft(r, "x", "y") == ""


def test_draft_language_follows_the_email():
    r = check({**BASE, "parts": [], "missing": ["delivery date"]}, mail(body="When will it arrive?"), FACTS)
    assert "[Fill in: delivery date]" in draft(r, "Nora", "Bayan") and draft(r, "Nora", "Bayan").startswith("Hello Nora,")


# signs of fraud

def level(**k):
    return {f["code"]: f["level"] for f in inspect(mail(**k), COMPANY)}


def test_lookalike_addresses():
    for fake in ("techsuppiy.example", "techsuppl.example", "noor-papers.example", "bayan-0ffice.example", "riyada-bank-verify.example"):
        assert level(addr=f"a@{fake}") .get("lookalike") == "high", fake
    for fine in ("techsupply.example", "mail.techsupply.example", "ofoq.example", "rowad.example", "paper-house.example"):
        assert "lookalike" not in level(addr=f"a@{fine}"), fine
    assert not looks_like("a.example", "a.example")


def test_known_name_from_another_address():
    assert level(name="بنك الريادة", addr="info@quickmail.example")["name"] == "high"


def test_reply_to_file_link_and_auth():
    assert level(addr="b@noor-paper.example", reply_to="b@pay.example")["reply_to"] == "high"
    assert level(reply_to="b@pay.example")["reply_to"] == "low"
    assert level(files=["invoice.pdf.exe"])["file"] == "high" and not level(files=["invoice.pdf"])
    assert level(links=[("https://evil.example/x", "www.bank.example")])["link"] == "high"
    assert not level(links=[("https://www.bank.example/x", "bank.example"), ("https://t.example", "اضغط هنا")])
    assert level(addr="b@noor-paper.example", auth="mx; dmarc=fail")["auth"] == "high"


# email in and out

def raw(**k):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = k.get("sender", "خالد مراد <Khaled@Client.example>"), "hello@bayan-office.example", k.get("subject", "سعر الحبر"), k.get("id", "<1@x>")
    m["Date"] = "Thu, 24 Dec 2026 10:00:00 +0300"
    m.set_content(k.get("text", "كم السعر؟\n\nOn Wed, 23 Dec 2026, Bayan wrote:\n> قديم"))
    if "html" in k:
        m.set_content(k["html"], subtype="html")
    if "file" in k:
        m.add_attachment(b"x", maintype="application", subtype="pdf", filename=k["file"])
    return m.as_bytes()


def test_parse_email():
    p = mailbox.parse(raw(file="سيرة.pdf"))
    assert (p["name"], p["addr"], p["subject"], p["body"], p["files"]) == ("خالد مراد", "khaled@client.example", "سعر الحبر", "كم السعر؟", ["سيرة.pdf"])
    assert p["ts"] == "2026-12-24T07:00:00+00:00"


def test_parse_html_only():
    p = mailbox.parse(raw(html="<style>x{}</style><p>مرحبا</p><p>ادخل <a href='https://evil.example'>bank.example</a></p><script>bad()</script>"))
    assert "مرحبا" in p["body"] and "bad" not in p["body"] and p["links"] == [("https://evil.example", "bank.example")]


def test_quoted_arabic_reply_is_cut():
    assert mailbox.new_part("شكراً\nفي 23 ديسمبر كتب بيان:\n> قديم") == "شكراً"


def test_poll_adds_each_email_once_and_survives_a_broken_one(tmp_path):
    import asyncio
    c, svc = app(tmp_path, Box([raw(), b"\xff\xfe broken", raw()]))
    asyncio.run(svc.poll())
    assert sum(t["addr"] == "khaled@client.example" for t in svc.threads()) == 1
    assert asyncio.run(svc.poll()) == 0


def test_stranger_cannot_join_a_conversation(tmp_path):
    c, svc = app(tmp_path)
    t = one(svc, {}, msgid="<a@x>")
    other = svc.receive(mail(addr="spy@else.example", refs=["<a@x>"], msgid="<b@x>"))
    assert len(svc.thread(t["id"])["messages"]) == 1 and other


def test_answered_conversation_reopens(tmp_path):
    c, svc = app(tmp_path)
    t = one(svc, {}, msgid="<a@x>")
    send(c, t)
    svc.receive(mail(msgid="<c@x>", refs=["<a@x>"], body="وسؤال ثانٍ"))
    assert svc.thread(t["id"])["state"] == "open"


# working hours

def test_hours_skip_nights_and_weekend():
    h = Hours(Settings())
    thursday = datetime(2026, 12, 24, 16, 30, tzinfo=h.tz)
    assert h.add(thursday, 60) == datetime(2026, 12, 27, 9, 30, tzinfo=h.tz)
    assert h.between(thursday, datetime(2026, 12, 27, 9, 30, tzinfo=h.tz)) == 60
    assert h.between(datetime(2026, 12, 27, 9, 30, tzinfo=h.tz), thursday) == -60
    friday = thursday + timedelta(days=1)
    assert h.between(h.back(friday, 200), friday) == 200


# the app as a whole

def test_demo_opens_without_a_key(tmp_path):
    c, svc = app(tmp_path, demo=True)
    t = c.get("/api/threads").json()
    assert len(t) == 13 and all(x["read"] for x in t) and any(x["danger"] for x in t)
    assert any(len(c.get(f"/api/threads/{x['id']}").json()["messages"]) == 3 for x in t)
    s = c.get("/api/stats").json()
    assert s["waiting"] and s["answered"] == 4 and s["response"]


def test_busy_model_leaves_the_email_readable(tmp_path):
    c, svc = app(tmp_path, transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    t = one(svc)
    r = c.post(f"/api/threads/{t['id']}/read").json()
    assert r["error"] and not r["read"] and send(c, t).status_code == 200


def test_second_model_answers_when_the_first_is_busy(tmp_path):
    import asyncio
    good = reply()

    def turn(req):
        return httpx.Response(503) if "3.1" in str(req.url) else good.handler(req)
    s = Settings(gemini_api_key="k", model="gemini-3.1-x,gemini-3.5-x")
    assert asyncio.run(Gemini(s, httpx.MockTransport(turn), wait=0).ask(s.model, "x", {}))["kind"] == "sales"
    with pytest.raises(Busy):
        asyncio.run(Gemini(s, httpx.MockTransport(lambda _: httpx.Response(503)), wait=0).ask(s.model, "x", {}))


def test_changed_fact_is_used_at_once(tmp_path):
    c, svc = app(tmp_path)
    c.put("/api/facts/k7", json={"topic": "الأسعار", "text": "سعر الحبر 41 ديناراً"})
    c.post("/api/facts", json={"topic": "جديد", "text": "معلومة جديدة"})
    f = {x["id"]: x["text"] for x in c.get("/api/company").json()["facts"]}
    assert "41" in f["k7"] and f["k28"] == "معلومة جديدة"


def test_unedited_drafts_are_counted(tmp_path):
    c, svc = app(tmp_path)
    t = one(svc, {}, msgid="<1@x>")
    send(c, t, body=c.get(f"/api/threads/{t['id']}").json()["draft"])
    send(c, one(svc, {}, msgid="<2@x>", subject="آخر"))
    assert c.get("/api/stats").json()["kept"] == {"n": 2, "same": 1}


def test_try_is_off_with_a_real_mailbox(tmp_path):
    c, _ = app(tmp_path, Box())
    assert c.post("/api/try", json={"name": "كريم", "addr": "k@x.example", "body": "مرحبا"}).status_code == 409


def test_no_key_in_the_repository():
    skip = {"site-packages", ".venv", ".git", "__pycache__", "eval_cache"}
    for f in ROOT.rglob("*"):
        if f.is_file() and not skip & set(f.parts) and f.name != ".env" and f.suffix in {".py", ".js", ".json", ".md", ".html", ".txt", ".example", ".css"}:
            assert not re.search(r"AIza[\w-]{20,}|AQ\.[\w-]{20,}", f.read_text("utf-8")), f


def test_a_late_email_with_an_old_date_is_still_the_newest(tmp_path):
    c, svc = app(tmp_path)
    t = one(svc, {}, msgid="<a@x>")
    late = svc.receive(mail(msgid="<b@x>", refs=["<a@x>"], ts="2026-01-01T00:00:00+00:00", body="ألغوا الطلب"))
    assert svc.thread(t["id"])["last"] == late and send(c, t).status_code == 409


def test_mailbox_reads_without_marking_and_starts_with_unread(monkeypatch):
    calls = []

    class Imap:
        def __init__(self, host, timeout): calls.append(host)
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, u, p): calls.append((u, p))
        def select(self, box, readonly): calls.append(readonly)

        def uid(self, what, *a):
            if what == "search":
                return "OK", [{"UNSEEN": b"7", "ALL": b"5 7 9", "UID 10:*": b"9"}[a[1]]]
            assert a[1] == "(BODY.PEEK[])"
            return "OK", [(b"7 (UID 7", raw()), b")"]
    monkeypatch.setattr(mailbox.imaplib, "IMAP4_SSL", Imap)
    box = mailbox.Mailbox(Settings(imap_host="imap.x", mail_user="u", mail_password="p"))
    raws, last = box.fetch(0)
    assert len(raws) == 1 and last == 9 and True in calls
    assert box.fetch(9) == ([], 9)                      # servers answer "10:*" with the last one again


def test_mailbox_sends_a_complete_email(monkeypatch):
    sent = []

    class Smtp:
        def __init__(self, host, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, u, p): pass
        def send_message(self, m): sent.append(m)
    monkeypatch.setattr(mailbox.smtplib, "SMTP_SSL", Smtp)
    m = mailbox.compose("hello@bayan-office.example", "بيان", "a@x.example", "سؤال", "أهلاً\nرد", "<1@x>", ["<0@x>"])
    mailbox.Mailbox(Settings()).send(m)
    back = mailbox.parse(sent[0].as_bytes())
    assert back["body"] == "أهلاً\nرد" and back["refs"] == ["<0@x>", "<1@x>", "<1@x>"] and back["subject"] == "Re: سؤال"
