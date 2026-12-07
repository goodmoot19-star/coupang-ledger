"""실제 쿠팡 판매자 Open API 클라이언트.

- 요청마다 HMAC-SHA256 서명을 붙인다.
- 오류는 종류별로 다르게 다룬다(일시 오류는 재시도, 잘못된 요청은 즉시 중단, 인증 실패는 키 문제로 알림).
- 응답이 예상과 다르면
  수집기가 그 부분만 건너뛰고 진단 파일을 남긴다(runner.py).
"""

from __future__ import annotations

import hashlib
import hmac
import gzip
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, timezone
from typing import Callable

BASE_URL = "https://api-gateway.coupang.com"

PATHS = {
    "ordersheets": "/v2/providers/openapi/apis/api/v4/vendors/{vendor_id}/ordersheets",          # 공개 자료로 확인
    "rocket_growth_orders": "/v2/providers/rg_open_api/apis/api/v1/vendors/{vendor_id}/rg/orders",
    "return_requests": "/v2/providers/openapi/apis/api/v4/vendors/{vendor_id}/returnRequests",  # 미검증
    "revenue_history": "/v2/providers/openapi/apis/api/v1/revenue-history",
    "settlement_histories": "/v2/providers/marketplace_openapi/apis/api/v1/settlement-histories",
}


# ---------- 오류 종류 ----------

class CoupangError(Exception):
    """쿠팡 호출 실패의 공통 부모."""


class TransientError(CoupangError):
    """쿠팡 쪽 일시 오류(5xx, 연결 끊김). 재시도한다."""


class RateLimitedError(CoupangError):
    """너무 자주 호출(429). 쿠팡이 알려준 시간만큼 기다린다."""

    def __init__(self, message: str, retry_after: float | None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AuthError(CoupangError):
    """인증 실패(401/403). 대부분 키 만료나 IP 미등록이다. 재시도하지 않고 알린다."""


class PermanentError(CoupangError):
    """요청이 잘못됨(400/404 등). 재시도해도 소용없으므로 즉시 중단한다."""


class UnverifiedError(CoupangError):
    """아직 실제 연결로 확인하지 않은 상태에서 실제 호출을 시도함."""


def read_body(raw: bytes, headers=None) -> str:
    """응답 본문을 글자로 바꾼다. 압축(gzip/deflate)돼 오면 풀고, 글자가 아니면 그렇다고 적는다."""
    encoding = ""
    if headers is not None:
        try:
            encoding = (headers.get("Content-Encoding") or "").lower()
        except Exception:
            encoding = ""
    data = raw or b""
    try:
        if data[:2] == b"\x1f\x8b" or "gzip" in encoding:
            data = gzip.decompress(data)
        elif "deflate" in encoding:
            try:
                data = zlib.decompress(data)
            except zlib.error:
                data = zlib.decompress(data, -zlib.MAX_WBITS)
    except (OSError, EOFError, zlib.error):
        return f"(압축된 응답을 풀지 못함, {len(raw)}바이트)"
    for charset in ("utf-8", "cp949"):
        try:
            text = data.decode(charset)
            break
        except UnicodeDecodeError:
            continue
    else:
        return f"(글자가 아닌 응답, {len(data)}바이트)"
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in text)
    if text and printable / len(text) < 0.9:
        return f"(글자가 아닌 응답, {len(data)}바이트)"
    return " ".join(text.split())


def classify_http_error(status: int, body: str, retry_after_header: str | None) -> CoupangError:
    short = body[:300]
    if status == 429:
        retry_after = None
        if retry_after_header:
            try:
                retry_after = float(retry_after_header)
            except ValueError:
                retry_after = None
        return RateLimitedError(f"429 호출 한도 초과: {short}", retry_after)
    if status in (401, 403):
        return AuthError(f"{status} 인증 실패 - 키 만료 또는 IP 미등록 가능성: {short}")
    if 500 <= status < 600:
        return TransientError(f"{status} 쿠팡 일시 오류: {short}")
    return PermanentError(f"{status} 요청 오류: {short}")


# ---------- 서명 ----------

def signed_date(now: datetime | None = None) -> str:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return moment.strftime("%y%m%dT%H%M%SZ")


def build_authorization(method: str, path: str, query: str, access_key: str,
                        secret_key: str, now: datetime | None = None) -> str:
    """쿠팡 CEA 서명 헤더를 만든다. 서명 대상 = 서명시각 + 메서드 + 경로 + 쿼리(물음표 제외)."""
    stamp = signed_date(now)
    message = f"{stamp}{method.upper()}{path}{query}"
    signature = hmac.new(secret_key.encode("utf-8"), message.encode("utf-8"),
                         hashlib.sha256).hexdigest()
    return (f"CEA algorithm=HmacSHA256, access-key={access_key}, "
            f"signed-date={stamp}, signature={signature}")


# ---------- 재시도 ----------

def call_with_retry(fn: Callable[[], dict], *, max_attempts: int = 5, base_delay: float = 1.0,
                    sleep: Callable[[float], None] = time.sleep,
                    rng: random.Random | None = None) -> dict:
    """일시 오류는 1·2·4·8초(+최대 25% 무작위)로 물러나며 재시도한다.

    429는 Retry-After 를 그대로 지키고, 인증·요청 오류는 재시도하지 않는다.
    """
    rng = rng or random.Random()
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except RateLimitedError as exc:
            if attempt >= max_attempts:
                raise
            wait = exc.retry_after if exc.retry_after is not None else base_delay * 2 ** (attempt - 1)
            sleep(wait)
        except TransientError:
            if attempt >= max_attempts:
                raise
            delay = base_delay * 2 ** (attempt - 1)
            sleep(delay * (1 + rng.uniform(0, 0.25)))


# ---------- 클라이언트 ----------

class CoupangClient:

    def __init__(self, vendor_id: str, access_key: str, secret_key: str,
                 *, timeout: float = 30.0) -> None:
        if not (vendor_id and access_key and secret_key):
            raise AuthError("쿠팡 업체코드·Access Key·Secret Key 가 없습니다.")
        self.vendor_id = vendor_id
        self.access_key = access_key
        self.secret_key = secret_key
        self.timeout = timeout

    def _get(self, path: str, params: dict, *, keep_empty: tuple[str, ...] = ()) -> dict:
        clean = {k: v for k, v in params.items()
                 if v is not None and (v != "" or k in keep_empty)}
        query = urllib.parse.urlencode(clean)

        def once() -> dict:
            auth = build_authorization("GET", path, query, self.access_key, self.secret_key)
            request = urllib.request.Request(
                f"{BASE_URL}{path}?{query}" if query else f"{BASE_URL}{path}",
                headers={
                    "Authorization": auth,
                    "Content-Type": "application/json;charset=UTF-8",
                    "X-Requested-By": self.vendor_id,
                },
                method="GET",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(read_body(response.read(), response.headers))
            except urllib.error.HTTPError as exc:
                body = read_body(exc.read(), exc.headers)
                raise classify_http_error(exc.code, body, exc.headers.get("Retry-After")) from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                raise TransientError(f"연결 실패: {exc}") from exc

        return call_with_retry(once)

    def list_ordersheets(self, day_from: date, day_to: date, status: str,
                         next_token: str | None = None) -> dict:
        path = PATHS["ordersheets"].format(vendor_id=self.vendor_id)
        return self._get(path, {
            "createdAtFrom": day_from.isoformat(),
            "createdAtTo": day_to.isoformat(),
            "status": status,
            "maxPerPage": 50,
            "nextToken": next_token,
        })

    def list_return_requests(self, day_from: date, day_to: date,
                             next_token: str | None = None, *, cancel_type: str = "RETURN") -> dict:
        path = PATHS["return_requests"].format(vendor_id=self.vendor_id)
        return self._get(path, {
            "searchType": "timeFrame",
            "cancelType": cancel_type,
            "createdAtFrom": f"{day_from.isoformat()}T00:00",
            "createdAtTo": f"{day_to.isoformat()}T23:59",
            "nextToken": next_token,
        })

    def list_rocket_growth_orders(self, day_from: date, day_to: date,
                                  next_token: str | None = None) -> dict:
        return self._get(PATHS["rocket_growth_orders"].format(vendor_id=self.vendor_id), {
            "paidDateFrom": day_from.strftime("%Y%m%d"),
            "paidDateTo": day_to.strftime("%Y%m%d"),
            "nextToken": next_token,
        })

    def list_revenue_history(self, day_from: date, day_to: date,
                             token: str | None = "") -> dict:
        return self._get(PATHS["revenue_history"], {
            "vendorId": self.vendor_id,
            "recognitionDateFrom": day_from.isoformat(),
            "recognitionDateTo": day_to.isoformat(),
            # 쿠팡 매출 API는 첫 페이지에도 빈 token 이 있어야 한다.
            "token": token or "",
            "maxPerPage": 50,
        }, keep_empty=("token",))

    def list_settlement_histories(self, year_month: str) -> list[dict] | dict:
        return self._get(PATHS["settlement_histories"], {
            "revenueRecognitionYearMonth": year_month,
        })
