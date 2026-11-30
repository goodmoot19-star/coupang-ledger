"""설정 읽기. .env 파일과 환경 변수를 합친다(환경 변수가 우선)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path


def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def split_order_numbers(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(number for number in re.split(r"[,\s]+", value) if number))


@dataclass(frozen=True)
class Config:
    mode: str = "mock"
    db_path: str = "ledger.sqlite3"
    refetch_days: int = 14
    initial_backfill_days: int = 90
    snapshot_path: str = "../web/data/snapshot.json"
    vendor_id: str = ""
    access_key: str = ""
    secret_key: str = ""
    registered_ip: str = ""
    key_issued_at: date | None = None
    supabase_url: str = ""
    supabase_secret_key: str = ""
    collect_every_minutes: int = 30
    helper_name: str = ""
    web_url: str = ""
    discord_webhook: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    namhae_member_id: str = ""
    namhae_api_key: str = ""
    namhae_order_numbers: tuple[str, ...] = ()

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_secret_key)

    @property
    def has_coupang_keys(self) -> bool:
        return bool(self.vendor_id and self.access_key and self.secret_key)

    @property
    def has_namhae_keys(self) -> bool:
        return bool(self.namhae_member_id and self.namhae_api_key)


def load_config(env_path: str | Path = ".env") -> Config:
    file_values = load_env_file(Path(env_path))

    def get(name: str, default: str = "") -> str:
        return os.environ.get(name, file_values.get(name, default))

    issued = get("KEY_ISSUED_AT")
    return Config(
        mode=get("LEDGER_MODE", "mock").lower(),
        db_path=get("LEDGER_DB_PATH", "ledger.sqlite3"),
        refetch_days=int(get("REFETCH_DAYS", "14") or 14),
        initial_backfill_days=int(get("INITIAL_BACKFILL_DAYS", "90") or 90),
        snapshot_path=get("SNAPSHOT_PATH", "../web/data/snapshot.json"),
        vendor_id=get("COUPANG_VENDOR_ID"),
        access_key=get("COUPANG_ACCESS_KEY"),
        secret_key=get("COUPANG_SECRET_KEY"),
        registered_ip=get("REGISTERED_IP"),
        key_issued_at=date.fromisoformat(issued) if issued else None,
        supabase_url=get("SUPABASE_URL").removesuffix("/").removesuffix("/rest/v1"),
        supabase_secret_key=get("SUPABASE_SECRET_KEY"),
        collect_every_minutes=max(10, int(get("COLLECT_EVERY_MINUTES", "30") or 30)),
        helper_name=get("HELPER_NAME"),
        web_url=get("LEDGER_WEB_URL"),
        discord_webhook=get("ALERT_DISCORD_WEBHOOK"),
        telegram_bot_token=get("ALERT_TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=get("ALERT_TELEGRAM_CHAT_ID"),
        namhae_member_id=get("NAMHAE_MEMBER_ID").strip(),
        namhae_api_key=get("NAMHAE_API_KEY").strip(),
        namhae_order_numbers=split_order_numbers(get("NAMHAE_ORDER_NUMBERS")),
    )
