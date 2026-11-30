"""여러 쪽, 여러 상태로 나뉜 쿠팡 응답을 끝까지 모은다."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterator

# 발주서 조회는 상태를 하나씩 지정해야 한다.
ORDER_STATUSES = ("ACCEPT", "INSTRUCT", "DEPARTURE", "DELIVERING", "FINAL_DELIVERY", "NONE_TRACKING")
MAX_PAGES = 500   # 무한 반복 방지


def _check(response: dict) -> list[dict]:
    code = response.get("code", 200)
    if str(code) not in ("200", "SUCCESS"):
        raise ValueError(f"쿠팡 응답 이상: code={code} message={response.get('message')}")
    return response.get("data") or []


MAX_RANGE_DAYS = 31   # 한 번에 조회할 기간 상한(실제 제한은 첫 연결 때 확인)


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


def iter_return_requests(client, day_from: date, day_to: date) -> Iterator[dict]:
    for start, end in date_chunks(day_from, day_to):
        token = None
        for _ in range(MAX_PAGES):
            response = client.list_return_requests(start, end, token)
            yield from _check(response)
            token = response.get("nextToken")
            if not token:
                break


def iter_revenue_history(client, day_from: date, day_to: date) -> Iterator[dict]:
    for start, end in date_chunks(day_from, day_to):
        token = None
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
    # Search by revenue recognition month, even for payments scheduled later.
    for month in months_between(day_from, day_to):
        response = client.list_settlement_histories(month)
        yield from response if isinstance(response, list) else _check(response)
