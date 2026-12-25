from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def env(name: str, default: str = ""):
    return field(default_factory=lambda: os.getenv(name, default))


@dataclass
class Settings:
    gemini_api_key: str = env("GEMINI_API_KEY")
    model: str = env("MODEL", "gemini-3.1-flash-lite,gemini-3.5-flash-lite")     # the next one is used when the first is busy
    base_url: str = env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
    imap_host: str = env("IMAP_HOST")
    smtp_host: str = env("SMTP_HOST")                  # without it, approved replies stay in the local outbox
    mail_user: str = env("MAIL_USER")
    mail_password: str = env("MAIL_PASSWORD")
    mail_from: str = env("MAIL_FROM")
    check_every: int = field(default_factory=lambda: int(os.getenv("CHECK_EVERY", "60")))
    users: str = env("SAAI_USERS")                     # name:key,name:key. When set, the API needs one of the keys
    timezone: str = env("TIMEZONE", "Asia/Amman")
    work_days: str = env("WORK_DAYS", "6,0,1,2,3")     # Monday is 0
    work_from: int = field(default_factory=lambda: int(os.getenv("WORK_FROM", "9")))
    work_to: int = field(default_factory=lambda: int(os.getenv("WORK_TO", "17")))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SAAI_DATA_DIR", ROOT / "data")))
    seed_demo: bool = field(default_factory=lambda: os.getenv("SAAI_DEMO", "1") == "1")
