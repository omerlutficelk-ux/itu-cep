from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", "").strip().strip("\"'")
SQLITE_PATH = DATA_DIR / "itu_cep.db"

# App access PIN/password (protects your personal cloud URL)
APP_PIN = os.getenv("APP_PIN", "").strip().strip("\"'")

# Secret key used for signing auth tokens & encrypting credentials at rest
APP_SECRET = os.getenv("APP_SECRET", "").strip().strip("\"'")

# Secret token for external cron triggers (e.g. cron-job.org every 2 mins)
CRON_SECRET = os.getenv("CRON_SECRET", "").strip().strip("\"'")

# Optional pre-configured ITU credentials via env vars
ENV_ITU_USERNAME = os.getenv("ITU_USERNAME", "").strip()
ENV_ITU_PASSWORD = os.getenv("ITU_PASSWORD", "").strip()
ENV_ITU_STUDENT_NO = os.getenv("ITU_STUDENT_NO", "").strip()

# Background loop intervals (when running in-process background task)
HALISAHA_INTERVAL_SECONDS = int(os.getenv("HALISAHA_INTERVAL_SECONDS", "120"))
GRADES_INTERVAL_SECONDS = int(os.getenv("GRADES_INTERVAL_SECONDS", "120"))
MAIL_INTERVAL_SECONDS = int(os.getenv("MAIL_INTERVAL_SECONDS", "180"))
PROFILE_INTERVAL_SECONDS = int(os.getenv("PROFILE_INTERVAL_SECONDS", "1800"))
CALENDAR_INTERVAL_SECONDS = int(os.getenv("CALENDAR_INTERVAL_SECONDS", "7200"))
ENABLE_INTERNAL_SCHEDULER = os.getenv("ENABLE_INTERNAL_SCHEDULER", "true").lower() in ("1", "true", "yes")

VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:itucep@example.com")
