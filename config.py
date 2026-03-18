import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-me")
    SQLALCHEMY_DATABASE_URI = "sqlite:///siteupxr.db"
    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    SCREENSHOTS_DIR = os.path.join(BASE_DIR, "static", "screenshots")
    BASELINES_DIR = os.path.join(BASE_DIR, "static", "baselines")

    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "changeme123")

    SMTP_SERVER = os.getenv("SMTP_SERVER", "")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    NOTIFICATION_EMAIL = os.getenv("NOTIFICATION_EMAIL", "")

    WEBHOOK_URL = os.getenv("WEBHOOK_URL", "")

    DIFF_THRESHOLD = float(os.getenv("DIFF_THRESHOLD", "5.0"))
    CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "30"))
