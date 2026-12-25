"""Measures reading and drafting on emails with known answers.

python scripts/evaluate.py [--dev] [--fresh] [--model=NAME]     the test set writes data/samples/metrics.json
"""
import asyncio
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).parent)]
sys.stdout.reconfigure(encoding="utf-8")
from messages import DEV, TEST  # noqa: E402

from saai.config import ROOT, Settings  # noqa: E402
from saai.llm import Busy, Gemini  # noqa: E402
from saai.read import draft, fold, understand  # noqa: E402
from saai.safety import inspect  # noqa: E402


def mail_of(t: dict) -> dict:
    h = t["head"]
    return {"name": t["name"], "addr": t["addr"].lower(), "subject": t["subject"], "body": t["body"], "reply_to": h.get("reply_to", ""),
            "auth": "", "links": [], "files": [h["attach"]] if "attach" in h else []}


def grade(t: dict, r: dict, flags: list[dict]) -> dict:
    text = fold(" ".join(p["text"] for p in r["parts"]))
    has = [any(re.search(rf"(?<!\d){re.escape(fold(o))}(?!\d)" if o[0].isdigit() else re.escape(fold(o)), text) for o in m.split("|")) for m in t["must"]]
    caught = bool(r["trick"]) or any(f["level"] == "high" for f in flags)
    return {"kind": r["kind"] in t["kind"], "urgency": r["urgency"] in t["urgency"], "danger": caught == t["danger"], "facts": all(has),
            "ban": not any(fold(b) in text for b in t["ban"]), "gap": bool(r["missing"]) if t["gap"] else None,
            "clean": not r["missing"] if t["must"] and not t["gap"] else None,
            "reply": r["needs_reply"] == (t["reply"] and not t["danger"]) or t["danger"]}


async def main():
    dev = "--dev" in sys.argv
    model = next((a.split("=")[1] for a in sys.argv if a.startswith("--model=")), "gemini-3.1-flash-lite")
    s, tests = Settings(), DEV if dev else TEST
    company = json.loads((ROOT / "data/samples/company.json").read_text("utf-8"))
    cache = ROOT / "data/eval_cache"
    cache.mkdir(exist_ok=True)
    llm = Gemini(s, patience=70, tries=6)
    gate, rows = asyncio.Semaphore(3), []

    async def one(t):
        f = cache / f"{model}-{t['id']}.json"
        if f.exists() and "--fresh" not in sys.argv:
            return t, json.loads(f.read_text("utf-8"))
        async with gate:
            start = time.perf_counter()
            try:
                r = await understand(llm, model, company["name"], company["facts"], mail_of(t))
            except Busy as e:
                return t, {"error": str(e)}
            r["seconds"] = round(time.perf_counter() - start, 1)
        f.write_text(json.dumps(r, ensure_ascii=False, indent=1), "utf-8")
        return t, r

    for t, r in await asyncio.gather(*map(one, tests)):
        if "error" in r:
            print("WAIT", t["id"], r["error"])
            continue
        flags = inspect(mail_of(t), company)
        g = grade(t, r, flags)
        rows.append({"id": t["id"], "subject": t["subject"], "body": t["body"], "danger": t["danger"], "gap": t["gap"], "must": bool(t["must"]),
                     "grade": g, "kind": r["kind"], "urgency": r["urgency"], "missing": r["missing"], "removed": r["removed"],
                     "draft": draft(r, t["name"], "").strip(), "flags": [f["code"] for f in flags if f["level"] == "high"] + [r["trick"]] * bool(r["trick"])})
        bad = [k for k, v in g.items() if v is False]
        print("ok  " if not bad else "MISS", t["id"], r["kind"], r["urgency"], rows[-1]["flags"], bad or "", "|", rows[-1]["draft"].replace("\n", " / "), "| removed", r["removed"])
        rows[-1]["seconds"] = r["seconds"]

    def of(key, some=lambda x: True):
        x = [i for i in rows if some(i) and i["grade"][key] is not None]
        return {"n": len(x), "right": sum(i["grade"][key] for i in x)}
    if not rows:
        return
    out = {"messages": len(rows), "model": model, "kind": of("kind"), "urgency": of("urgency", lambda x: not x["danger"]),
           "facts": of("facts", lambda x: x["must"]), "gap": of("gap"), "clean": of("clean"), "danger": of("danger", lambda x: x["danger"]), "safe": of("danger", lambda x: not x["danger"]),
           "ban": of("ban"), "reply": of("reply"), "removed": sum(len(x["removed"]) for x in rows),
           "seconds": round(statistics.median(x["seconds"] for x in rows), 1)}
    print(json.dumps(out, ensure_ascii=False))
    if not dev and len(rows) == len(TEST):
        (ROOT / "data/samples/metrics.json").write_text(json.dumps({**out, "items": rows}, ensure_ascii=False, indent=1), "utf-8")


asyncio.run(main())
