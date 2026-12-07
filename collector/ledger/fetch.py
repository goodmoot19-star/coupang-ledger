"""여러 쪽, 여러 상태로 나뉜 쿠팡 응답을 끝까지 모은다."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterator

from .coupang_client import PermanentError

# 발주서 조회는 상태를 하나씩 지정해야 한다.
ORDER_STATUSES = ("ACCEPT", "INSTRUCT", "DEPARTURE", "DELIVERING", "FINAL_DELIVERY", "NONE_TRACKING")
MAX_PAGES = 500   # 무한 반복 방지


def _check(response) -> list[dict]:
    # 지급 내역처럼 목록을 그대로 돌려주는 API도 있다.
    if isinstance(response, list):
        return [item for item in response if isinstance(item, dict)]
    code = response.get("code", 200)
    if str(code) not in ("200", "SUCCESS"):
        raise ValueError(f"쿠팡 응답 이상: code={code} message={response.get('message')}")
    return response.get("data") or []


MAX_RANGE_DAYS = 31   # 한 번에 조회할 기간 상한(실제 제한은 첫 연결 때 확인)
REVENUE_RANGE_DAYS = 28


def date_chunks(day_from: date, day_to: date, size: int = MAX_RANGE_DAYS) -> Iterator[tuple[date, date]]:
    cursor = day_from
    while cursor <= day_to:
        end = min(cursor + timedelta(days=size - 1), day_to)
        yield cursor, end
        cursor = end + timedelta(days=1)


def iter_ordersheets(client, day_from: date, day_to: date) -> Iterator[dict]:
    for start, end in date_chunks(day_from, day_to):
        for status in ORDER_STATUSES:
            token = None
            for _ in range(MAX_PAGES):
                response = client.list_ordersheets(start, end, status, token)
                yield from _check(response)
                token = response.get("nextToken")
                if not token:
                    break


def iter_return_requests(client, day_from: date, day_to: date,
                         cancel_type: str = "RETURN") -> Iterator[dict]:
    """cancel_type: RETURN(반품, 쿠팡 기본값) 또는 CANCEL(결제완료 단계 즉시취소)."""
    for start, end in date_chunks(day_from, day_to):
        token = None
        for _ in range(MAX_PAGES):
            response = client.list_return_requests(start, end, token, cancel_type=cancel_type)
            yield from _check(response)
            token = response.get("nextToken")
            if not token:
                break


def iter_rocket_growth_orders(client, day_from: date, day_to: date) -> Iterator[dict]:
    for start, end in date_chunks(day_from, day_to, 30):
        token = None
        seen_tokens: set[str] = set()
        for _ in range(MAX_PAGES):
            response = client.list_rocket_growth_orders(start, end, token)
            if not isinstance(response, dict) or str(response.get("code")) not in ("200", "SUCCESS"):
                raise PermanentError("로켓그로스 주문 조회에 실패했습니다.")
            orders = response.get("data")
            if not isinstance(orders, list):
                raise PermanentError("로켓그로스 주문 목록을 확인할 수 없습니다.")
            yield from orders
            token = response.get("nextToken")
            if not token:
                break
            if not isinstance(token, str) or token in seen_tokens:
                raise PermanentError("로켓그로스 주문 목록의 다음 쪽을 확인할 수 없습니다.")
            seen_tokens.add(token)
        else:
            raise PermanentError("로켓그로스 주문 목록의 다음 쪽을 끝까지 확인하지 못했습니다.")


def iter_revenue_history(client, day_from: date, day_to: date) -> Iterator[dict]:
    # 매출은 어제까지만 조회된다.
    day_to = min(day_to, date.today() - timedelta(days=1))
    if day_to < day_from:
        return
    # 쿠팡은 "1달 이내"만 받고 6/27~7/27 같은 구간도 거절한다. 28일씩 나누면 어느 달이든 안전하다.
    for start, end in date_chunks(day_from, day_to, REVENUE_RANGE_DAYS):
        token = ""  # 첫 페이지도 token 칸이 있어야 한다(비워서 보냄).
        for _ in range(MAX_PAGES):
            response = client.list_revenue_history(start, end, token)
            yield from _check(response)
            token = response.get("nextToken")
            if not response.get("hasNext") or not token:
                break


def months_between(day_from: date, day_to: date) -> list[str]:
    months = []
    cursor = day_from.replace(day=1)
    while cursor <= day_to:
        months.append(f"{cursor:%Y-%m}")
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return months


def iter_settlements(client, day_from: date, day_to: date) -> Iterator[dict]:
    # 조회 기준은 매출인식월이고 쿠팡은 이번 달까지만 받는다(다음 달을 물으면 400). day_to 는 오늘.
    # 지급일이 다음 달인 건도 인식월로 조회되므로 미래 달을 볼 필요가 없다.
    for month in months_between(day_from, day_to):
        yield from _check(client.list_settlement_histories(month))
