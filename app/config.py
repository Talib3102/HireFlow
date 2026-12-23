from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
INTEGRATIONS_DIR = BASE_DIR / "integrations"

load_dotenv(BASE_DIR / ".env")
DATA_DIR.mkdir(parents=True, exist_ok=True)


class RuntimeConfig:
    """In-memory runtime config hydrated from environment variables."""

    def __init__(self) -> None:
        self.groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
        self.groq_model: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
        self.groq_timeout: float = float(os.getenv("GROQ_TIMEOUT_SECONDS", "15"))
        self.webhook_url: str = os.getenv("WEBHOOK_URL", "").strip()
        self.webhook_secret: str = os.getenv("WEBHOOK_SECRET", "").strip()
        self.force_demo_mode: bool = False

    def public_status(self) -> dict:
        key_configured = bool(self.groq_api_key)
        active_mode = "groq" if (key_configured and not self.force_demo_mode) else "demo"
        return {
            "active_mode": active_mode,
            "groq_key_configured": key_configured,
            "groq_key_preview": f"...{self.groq_api_key[-4:]}" if len(self.groq_api_key) >= 4 else "",
            "groq_model": self.groq_model,
            "force_demo_mode": self.force_demo_mode,
            "webhook_configured": bool(self.webhook_url),
            "webhook_url": self.webhook_url,
            "webhook_secret_set": bool(self.webhook_secret),
        }

    def update(
        self,
        groq_api_key: Optional[str] = None,
        groq_model: Optional[str] = None,
        webhook_url: Optional[str] = None,
        webhook_secret: Optional[str] = None,
        force_demo_mode: Optional[bool] = None,
    ) -> dict:
        if groq_api_key is not None:
            self.groq_api_key = groq_api_key.strip()
        if groq_model is not None and groq_model.strip():
            self.groq_model = groq_model.strip()
        if webhook_url is not None:
            self.webhook_url = webhook_url.strip()
        if webhook_secret is not None:
            self.webhook_secret = webhook_secret.strip()
        if force_demo_mode is not None:
            self.force_demo_mode = bool(force_demo_mode)
        return self.public_status()


config = RuntimeConfig()
