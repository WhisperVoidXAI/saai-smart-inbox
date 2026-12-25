"""Emails: reading them from bytes or a mailbox, and sending an approved reply."""
from __future__ import annotations

import imaplib
import re
import smtplib
from datetime import datetime, timezone
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

QUOTED = re.compile(r"^\s*(?:>|-{2,}\s*(?:Original Message|Forwarded message|الرسالة الأصلية)|On .{5,120} wrote:\s*$|(?:في|بتاريخ) .{5,120} كتب.{0,80}:\s*$|From: .+@.+)", re.I)


class _Text(HTMLParser):
    """Visible text of an HTML email, and every link with the words shown on it."""

    def __init__(self):
        super().__init__()
        self.out, self.links, self.skip, self.link = [], [], 0, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("style", "script", "head", "title"):
            self.skip += 1
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3"):
            self.out.append("\n")
        elif tag == "a":
            self.link = [a.get("href") or "", ""]

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head", "title"):
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.link:
            self.links.append(tuple(self.link))
            self.link = None

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)
            if self.link:
                self.link[1] += data


def html_text(html: str) -> tuple[str, list[tuple[str, str]]]:
    p = _Text()
    p.feed(html)
    p.close()
    return "".join(p.out), p.links


def new_part(text: str) -> str:
    """The text the sender wrote now, without the older messages quoted under it."""
    lines = text.replace("\r", "").split("\n")
    for i, line in enumerate(lines):
        if QUOTED.match(line) and any(x.strip() for x in lines[:i]):
            lines = lines[:i]
            break
    return re.sub(r"\n{3,}", "\n\n", "\n".join(x.rstrip() for x in lines)).strip()


def parse(raw: bytes) -> dict:
    msg = message_from_bytes(raw, policy=policy.default)
    name, addr = parseaddr(str(msg.get("From", "")))
    plain, html = msg.get_body(("plain",)), msg.get_body(("html",))
    text, links = "", []
    if html is not None:
        text, links = html_text(html.get_content())
    if plain is not None and plain.get_content().strip():
        text = plain.get_content()
    try:
        ts = parsedate_to_datetime(str(msg["Date"]))
        ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        ts = datetime.now(timezone.utc)
    return {"msgid": str(msg.get("Message-ID", "")).strip() or make_msgid(), "name": name or addr.split("@")[0], "addr": addr.lower(), "raw_addr": addr,
            "reply_to": parseaddr(str(msg.get("Reply-To", "")))[1].lower(), "subject": str(msg.get("Subject", "")).strip() or "بلا عنوان",
            "body": new_part(text)[:12000], "links": links[:40], "ts": min(ts, datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds"),
            "refs": re.findall(r"<[^<>\s]+>", f"{msg.get('References', '')} {msg.get('In-Reply-To', '')}"),
            "auth": " ".join(str(h) for h in msg.get_all("Authentication-Results", [])).lower(),
            "bulk": bool(msg.get("List-Unsubscribe")) or str(msg.get("Precedence", "")).lower() in ("bulk", "list"),
            "auto": str(msg.get("Auto-Submitted", "no")).lower() not in ("no", ""),
            "files": [a.get_filename() or "ملف" for a in msg.iter_attachments()]}


def compose(sender: str, company: str, to: str, subject: str, body: str, msgid: str, refs: list[str]) -> EmailMessage:
    m = EmailMessage()
    m["From"], m["To"] = formataddr((company, sender)), to
    m["Subject"] = re.sub(r"[\r\n]+", " ", subject if re.match(r"\s*(re|رد)\s*:", subject, re.I) else f"Re: {subject}")
    m["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    if msgid:
        m["In-Reply-To"], m["References"] = msgid, " ".join([*refs, msgid][-10:])
    m.set_content(body)
    return m


class Mailbox:
    """A real mailbox over IMAP and SMTP. Messages are read without marking them as read."""

    def __init__(self, s):
        self.s = s

    def fetch(self, last_uid: int) -> tuple[list[bytes], int]:
        out = []
        with imaplib.IMAP4_SSL(self.s.imap_host, timeout=30) as box:
            box.login(self.s.mail_user, self.s.mail_password)
            box.select("INBOX", readonly=True)
            if not last_uid:                            # first run: start from the unread ones
                uids = box.uid("search", None, "UNSEEN")[1][0].split()[-50:]
                newest = box.uid("search", None, "ALL")[1][0].split()[-1:]
            else:
                uids = [u for u in box.uid("search", None, f"UID {last_uid + 1}:*")[1][0].split() if int(u) > last_uid][:50]
                newest = uids[-1:]
            for u in uids:
                data = box.uid("fetch", u, "(BODY.PEEK[])")[1]
                if data and isinstance(data[0], tuple):
                    out.append(data[0][1])
        return out, max([last_uid, *map(int, newest)])

    def send(self, m: EmailMessage) -> None:
        with smtplib.SMTP_SSL(self.s.smtp_host, timeout=30) as c:
            c.login(self.s.mail_user, self.s.mail_password)
            c.send_message(m)
