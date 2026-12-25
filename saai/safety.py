"""Signs of fraud that code can prove from the email itself."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

RISKY = re.compile(r"\.(exe|scr|js|jse|vbs|bat|cmd|com|msi|iso|img|lnk|hta|jar|ps1|html?|xlsm|docm)$", re.I)
TITLES = re.compile(r"المدير|الإدارة العليا|الدعم التقني|قسم تقنية|\b(CEO|IT support|administrator)\b", re.I)


def domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower().strip(" >.")


def same_org(a: str, b: str) -> bool:
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def shape(d: str) -> str:
    """Letters that look alike on screen become one letter."""
    return d.lower().replace("rn", "m").replace("vv", "w").translate(str.maketrans("i1|0", "lllo"))


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def looks_like(d: str, known: str) -> bool:
    if same_org(d, known):
        return False
    a, b = shape(d.split(".")[0]), shape(known.split(".")[0])
    return a == b or (len(b) >= 7 and distance(a, b) <= (2 if len(b) >= 10 else 1)) or (len(b) >= 7 and b in a)


def inspect(mail: dict, company: dict) -> list[dict]:
    """level: high locks the reply until a person confirms the sender, low only informs."""
    out = []

    def flag(level, code, text):
        out.append({"level": level, "code": code, "text": text})

    d, own = domain(mail["addr"]), domain(company["address"])
    known = [{"name": company["name"], "domain": own}, *company["contacts"]]
    trusted = next((k for k in known if same_org(d, k["domain"])), None)
    for k in known:
        if trusted:
            break
        if looks_like(d, k["domain"]):
            flag("high", "lookalike", f"العنوان {d} يشبه عنوان «{k['name']}» الحقيقي {k['domain']} لكنه مختلف عنه.")
            break
        if k["name"] in mail["name"]:
            flag("high", "name", f"الاسم الظاهر «{mail['name']}» لجهة تعرفونها، لكن الرسالة من {d} وليس من {k['domain']}.")
            break
    if not trusted and TITLES.search(mail["name"]):
        flag("low", "title", f"المرسل يسمي نفسه «{mail['name']}»، وعنوانه من خارج الشركة.")
    r = domain(mail.get("reply_to") or "")
    if r and not same_org(r, d):
        flag("high" if trusted else "low", "reply_to", f"الرد سيذهب إلى {r}، وهو غير العنوان الذي أُرسلت منه الرسالة {d}.")
    if re.search(r"\b(dmarc|spf)=fail", mail.get("auth", "")):
        flag("high" if trusted else "low", "auth", "خادم البريد لم يستطع إثبات أن الرسالة من هذا العنوان فعلاً.")
    for f in mail.get("files", []):
        if RISKY.search(f):
            flag("high", "file", f"المرفق «{f}» من نوع يمكن أن يشغّل برنامجاً على الجهاز. لا تفتحه.")
    for href, words in mail.get("links", []):
        shown = re.search(r"([a-z0-9-]+(?:\.[a-z0-9-]+)+)", words.lower())
        real = (urlsplit(href).hostname or "").lower()
        if shown and real and not same_org(re.sub(r"^www\.", "", shown[1]), re.sub(r"^www\.", "", real)):
            flag("high", "link", f"رابط مكتوب عليه {shown[1]} لكنه يفتح {real}.")
            break
    return out


TRICKS = {"bank_change": "تطلب تغيير الحساب البنكي الذي تدفعون إليه. تأكدوا بالهاتف على رقم تعرفونه من قبل، لا على رقم في الرسالة.",
          "urgent_transfer": "تستعجل تحويل مال. تأكدوا من صاحب الطلب بمكالمة قبل أي تحويل.",
          "secrets": "تطلب كلمة مرور أو بيانات دخول. لا تعطوها لأحد عبر البريد."}
