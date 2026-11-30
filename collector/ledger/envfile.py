"""설정 창에서 .env 파일을 고친다. 있던 줄과 설명은 그대로 두고 값만 바꾼다."""

from __future__ import annotations

from pathlib import Path

TEMPLATE = """# 쿠팡 장부 설정 파일. 보통은 프로그램의 설정 창에서 바꾼다.
LEDGER_MODE=mock
LEDGER_DB_PATH=ledger.sqlite3
REFETCH_DAYS=14
INITIAL_BACKFILL_DAYS=90
SNAPSHOT_PATH=snapshot.json
COLLECT_EVERY_MINUTES=30

COUPANG_VENDOR_ID=
COUPANG_ACCESS_KEY=
COUPANG_SECRET_KEY=
REGISTERED_IP=
KEY_ISSUED_AT=

NAMHAE_MEMBER_ID=
NAMHAE_API_KEY=
NAMHAE_ORDER_NUMBERS=

SUPABASE_URL=
SUPABASE_SECRET_KEY=

HELPER_NAME=
LEDGER_WEB_URL=
"""


def _clean(value: str) -> str:
    # 줄바꿈이 섞이면 다른 설정을 덮어쓸 수 있으므로 한 줄로 만든다
    return value.replace("\r", "").replace("\n", "").strip()


def update_env(path: Path, values: dict[str, str]) -> None:
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig") if path.exists() else TEMPLATE
    lines = text.splitlines()
    remaining = {k: _clean(v) for k, v in values.items()}
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)
    for key, value in remaining.items():
        out.append(f"{key}={value}")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(path)


def ensure_env(path: Path) -> None:
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8")
