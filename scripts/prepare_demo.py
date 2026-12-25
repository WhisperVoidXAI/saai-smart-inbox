"""Reads the demo inbox once and keeps the results, so the demo opens without a key."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")
from saai.config import Settings  # noqa: E402
from saai.llm import Gemini  # noqa: E402
from saai.read import draft, understand  # noqa: E402
from saai.service import SAMPLES, key_of  # noqa: E402


async def main():
    s, company = Settings(), json.loads((SAMPLES / "company.json").read_text("utf-8"))
    f, items = SAMPLES / "demo.json", json.loads((SAMPLES / "inbox.json").read_text("utf-8"))
    saved = json.loads(f.read_text("utf-8")) if f.exists() else {}
    todo = {m["id"] for m in items if "--fresh" in sys.argv or key_of(m) not in saved}      # an interrupted run keeps the older results
    llm, by_id = Gemini(s, patience=70, tries=6), {f"<{m['id']}@demo.example>": m for m in items}
    for m in items:
        if m["id"] not in todo:
            continue
        past = []
        for ref in m.get("refs", []):
            first = by_id[ref]
            r = saved[key_of(first)]
            past = [{"out": 0, "body": first["body"]}, {"out": 1, "body": draft(r, first["name"], company["signature"])}]
        saved[key_of(m)] = r = await understand(llm, s.model, company["name"], company["facts"], m, past)
        f.write_text(json.dumps(saved, ensure_ascii=False, indent=1), "utf-8")
        print(m["id"], r["kind"], r["urgency"], r["trick"], "|", draft(r, m["name"], "").replace("\n", " / "), "| removed", r["removed"])


asyncio.run(main())
