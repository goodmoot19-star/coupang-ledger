"""한 번의 수집 실행.

1. 실행 시작을 기록하고, 끝나지 않은 이전 실행이 있으면 알린다.
2. 최근 N일(기본 14일)을 다시 가져온다. PC가 꺼져 있던 기간도 이렇게 따라잡는다.
3. 장부 칸만 골라 덮어쓴다. 주문이 실패하면 이번 실행의 쓰기는 모두 취소한다.
   취소·반품·매출·지급은 응답이 예상과 다르면 그 부분만 건너뛰고 진단 파일을 남긴다.
4. 끝을 기록한다. 실패했을 때만 알린다.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from . import fetch, normalize
from .alerts import Notifier
from .config import Config
from .coupang_client import AuthError, CoupangError, PermanentError, RateLimitedError, TransientError
from .diagnose import redact
from .store import Store
from .timeutil import KST, now_kst

KEY_LIFETIME_DAYS = 180
KEY_WARN_DAYS = 14


@dataclass
class RunResult:
    run_id: str
    status: str
    started_at: str = ""
    counts: dict = field(default_factory=dict)
    error: str | None = None
    warnings: list[str] = field(default_factory=list)


def key_expiry_warning(issued_at: date | None, today: date) -> str | None:
    if issued_at is None:
        return None
    expires = issued_at + timedelta(days=KEY_LIFETIME_DAYS)
    left = (expires - today).days
    if left < 0:
        return f"쿠팡 API 키가 {expires.isoformat()}에 만료됐습니다. WING에서 재발급하세요."
    if left <= KEY_WARN_DAYS:
        return f"쿠팡 API 키가 {left}일 뒤({expires.isoformat()}) 만료됩니다. WING에서 재발급하세요."
    return None


def current_public_ip(timeout: float = 5.0) -> str | None:
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=timeout) as response:
            return response.read().decode("ascii").strip()
    except Exception:
        return None


def ip_warning(registered_ip: str, current_ip: str | None) -> str | None:
    if not registered_ip or not current_ip:
        return None
    registered = {ip.strip() for ip in registered_ip.split(",") if ip.strip()}
    if current_ip not in registered:
        return (f"이 PC의 공인 IP가 {current_ip}(으)로 바뀌었습니다. "
                f"WING > 추가판매정보 > OPEN API 연동정보에 새 IP를 등록하세요.")
    return None


class ResponseShapeError(CoupangError):
    """쿠팡 응답에 장부가 기대한 칸이 없다(필드 이름이 다름). 진단 파일을 남긴다."""


def _collect_section(table: str, label: str, load, to_rows, source: str, written_at: str,
                     diag_dir: Path, *, include_sample: bool = True) -> list[dict]:
    """한 부분을 가져와 장부 줄로 바꾼다. 응답 모양이 다르면 구매자 정보를 지운 견본을 남긴다."""
    try:
        raw = list(load())
    except PermanentError as exc:   # 경로가 틀렸거나 쿠팡이 요청을 거부
        _write_diagnostic(diag_dir, table, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        raise
    try:
        result = [row for record in raw for row in to_rows(record, source, written_at)]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        sample = {"sample": redact(raw[:3])} if include_sample else {}
        _write_diagnostic(diag_dir, table, {"ok": False, "error": f"{type(exc).__name__}: {exc}", **sample})
        raise ResponseShapeError(f"쿠팡 {label} 응답 형식이 예상과 달라요 ({type(exc).__name__}: {exc})") from exc
    (diag_dir / f"{table}.json").unlink(missing_ok=True)   # 고쳐졌으면 예전 진단은 지운다
    return result


def _write_diagnostic(diag_dir: Path, table: str, payload: dict) -> None:
    try:
        diag_dir.mkdir(parents=True, exist_ok=True)
        payload = {"saved_at": now_kst().isoformat(), **payload}
        (diag_dir / f"{table}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    except OSError:
        pass


def explain_error(exc: Exception) -> str:
    if isinstance(exc, AuthError):
        return f"인증 실패: 키 만료 또는 IP 미등록을 확인하세요. ({exc})"
    if isinstance(exc, RateLimitedError):
        return f"쿠팡 호출 한도에 걸렸습니다. 다음 실행에서 다시 시도합니다. ({exc})"
    if isinstance(exc, TransientError):
        return f"쿠팡 쪽 일시 오류가 계속됐습니다. 다음 실행에서 다시 시도합니다. ({exc})"
    if isinstance(exc, ResponseShapeError):
        return f"{exc}. 개발자 확인이 필요합니다."
    if isinstance(exc, PermanentError):
        return f"요청 형식 오류입니다. 개발자 확인이 필요합니다. ({exc})"
    if isinstance(exc, CoupangError):
        return str(exc)
    return f"예상하지 못한 오류: {type(exc).__name__}: {exc}"


def run_sync(config: Config, client, store: Store, notifier: Notifier, *,
             today: date, mode: str,
             ip_lookup: Callable[[], str | None] | None = None) -> RunResult:
    run_id = uuid.uuid4().hex
    first_run = store.last_success() is None
    days = config.initial_backfill_days if first_run else config.refetch_days
    window_from = today - timedelta(days=days)
    window_to = today
    earliest = today - timedelta(days=config.initial_backfill_days)

    def section_from(name: str) -> date:
        """부분마다 마지막으로 성공한 날을 기억해, 실패했던 기간까지 거슬러 다시 가져온다.
        한 번도 성공 못 한 부분(예: 예전 버전에서 늘 건너뛴 매출·지급)은 처음처럼 길게 가져온다."""
        last_ok = store.get_state(f"section_ok:{name}")
        if not last_ok:
            return earliest
        try:
            since = date.fromisoformat(last_ok) - timedelta(days=config.refetch_days)
        except ValueError:
            return earliest
        return max(earliest, min(window_from, since))
    started = now_kst().isoformat()
    # 이번 실행에서 쓴 줄 표시. 마이크로초까지 넣어 실행끼리 겹치지 않게 한다.
    written_at = datetime.now(KST).isoformat()
    store.start_run(run_id, mode, started, window_from.isoformat(), window_to.isoformat())
    result = RunResult(run_id=run_id, status="running", started_at=written_at)

    for stale in store.mark_interrupted_runs(run_id, started):
        notifier.send("이전 수집이 중간에 멈췄습니다",
                      f"{stale['started_at']}에 시작한 수집이 끝나지 않았습니다. 이번 실행에서 다시 가져옵니다.")

    for warning in (key_expiry_warning(config.key_issued_at, today),
                    ip_warning(config.registered_ip, ip_lookup() if ip_lookup else None)):
        if warning:
            result.warnings.append(warning)
            notifier.send("확인이 필요합니다", warning)

    source = "mock" if mode == "mock" else "api"
    revenue_to = min(window_to, today - timedelta(days=1))
    diag_dir = Path(config.db_path).resolve().parent / "diagnostics"
    froms = {name: section_from(name) for name in ("orders", "claims", "cancels", "sales", "payouts")}
    sections = [
        # (부분 이름, 쉬운 이름, 가져오기, 한 줄로 바꾸기, 꼭 필요한가)
        ("orders", "주문", lambda: fetch.iter_ordersheets(client, froms["orders"], window_to),
         normalize.order_rows, True),
        ("claims", "반품", lambda: fetch.iter_return_requests(client, froms["claims"], window_to),
         normalize.claim_rows, False),
        ("cancels", "즉시취소",
         lambda: fetch.iter_return_requests(client, froms["cancels"], window_to, cancel_type="CANCEL"),
         normalize.claim_rows, False),
        ("sales", "매출", lambda: fetch.iter_revenue_history(client, froms["sales"], revenue_to),
         normalize.sale_rows, False),
        ("payouts", "지급", lambda: fetch.iter_settlements(client, froms["payouts"], window_to),
         lambda record, src, at: [normalize.payout_row(record, src, at)], False),
    ]
    table_of = {"cancels": "claims"}   # 즉시취소도 취소·반품 표에 들어간다
    rows: dict[str, list[dict]] = {}
    succeeded: list[str] = []
    problems: list[str] = []
    try:
        for name, label, load, to_rows, required in sections:
            try:
                rows[name] = _collect_section(name, label, load, to_rows, source, written_at, diag_dir)
                succeeded.append(name)
            except (AuthError, TransientError, RateLimitedError):
                raise   # 키·IP·인터넷 문제는 모든 부분에 해당하므로 실행 전체를 실패로 둔다
            except Exception as exc:
                if required:
                    raise
                # 발주서 외 경로는 첫 실제 연결 전까지 미검증이다. 주문은 살리고 이 부분만 건너뛴다.
                problems.append(label)
                rows[name] = []
                print(f"{label} 건너뜀: {exc}")

        counts: dict[str, int] = {}
        if mode == "live" and hasattr(client, "list_rocket_growth_orders"):
            label = "로켓그로스 주문"
            try:
                growth_rows = _collect_section(
                    "rocket_growth_orders", label,
                    lambda: fetch.iter_rocket_growth_orders(client, section_from("rocket_growth_orders"), window_to),
                    lambda record, _source, at: normalize.rocket_growth_order_rows(record, at),
                    source, written_at, diag_dir, include_sample=False,
                )
                growth_rows = list({row["order_item_key"]: row for row in growth_rows}.values())
                rows["orders"].extend(growth_rows)
                counts["rocket_growth_orders"] = len(growth_rows)
                succeeded.append("rocket_growth_orders")
            except (CoupangError, ValueError) as exc:
                counts["rocket_growth_failed"] = 1
                problems.append(label)
                print(f"{label} 건너뜀: {exc}")
        for name, section_rows in rows.items():
            target = table_of.get(name, name)
            counts[target] = counts.get(target, 0) + store.upsert(target, section_rows)
        store.touch_products(rows["orders"] + rows["sales"], today.isoformat())
        stamp = now_kst().isoformat()
        for name in succeeded:
            store.set_state(f"section_ok:{name}", today.isoformat(), stamp)
        store.set_state("section_problems", ", ".join(problems), stamp)
        store.conn.commit()
    except Exception as exc:
        store.conn.rollback()
        message = explain_error(exc)
        store.finish_run(run_id, now_kst().isoformat(), "failed", error=message)
        notifier.send("수집 실패", message)
        result.status = "failed"
        result.error = message
        return result

    if problems:
        warning = f"{', '.join(problems)} 정보는 가져오지 못했어요. 판매자배송 주문은 가져왔어요."
        result.warnings.append(warning)
        notifier.send("일부 정보를 가져오지 못했습니다", warning)
    store.finish_run(run_id, now_kst().isoformat(), "success", counts=counts)
    result.status = "success"
    result.counts = counts
    return result
