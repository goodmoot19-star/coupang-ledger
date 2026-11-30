"""남해운송 주문전송 API v1.02의 주문 조회(EX_301)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

ORDER_URL = "https://www.namhaeunsong.net/Api/External/ApiRcv.asp"

RESULT_ERRORS = {
    "9994": "남해운송에서 이 주문번호를 찾지 못했어요.",
    "9992": "이 남해운송 계정에 속한 주문인지 확인해 주세요.",
}


class NamhaeError(Exception):
    """화면과 로그에 그대로 표시할 수 있는 오류."""


class NamhaeAuthError(NamhaeError):
    """다른 주문도 같은 계정으로 조회할 수 없는 오류."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class NamhaeOrder:
    order_no: str
    order_status: str
    shipping_amount: int | None
    shipping_payment_status: str | None
    items: list[dict]


def validate_order_number(value: str) -> str:
    number = value.strip()
    if not 1 <= len(number) <= 15 or any(ch.isspace() or not ch.isprintable() for ch in number):
        raise NamhaeError("남해운송 주문번호를 공백 없이 15자 이내로 입력해 주세요.")
    return number


def _text(value: object, field: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise NamhaeError(f"남해운송의 {field} 응답 형식을 확인해 주세요.")
    return value.strip()


def _shipping_amount(value: object) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    text = str(value).strip()
    if len(text) > 25 or not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        raise NamhaeError("남해운송의 배송비 금액 형식을 확인해 주세요.")
    amount = int(text.replace(",", ""))
    if amount > 2**63 - 1:
        raise NamhaeError("남해운송의 배송비 금액 범위를 확인해 주세요.")
    return amount


def _parse_order(data: object, order_no: str) -> NamhaeOrder:
    if not isinstance(data, dict):
        raise NamhaeError("남해운송의 주문 응답 형식을 확인해 주세요.")
    code = data.get("result_code")
    if code == "9997":
        raise NamhaeAuthError("남해운송 아이디와 API 키를 확인해 주세요.")
    if code != "0000":
        message = RESULT_ERRORS.get(code) if isinstance(code, str) else None
        raise NamhaeError(message or "남해운송에서 주문 조회를 완료하지 못했어요.")
    if data.get("order_no") != order_no:
        raise NamhaeError("남해운송 조회 결과의 주문번호가 요청과 다릅니다.")

    payment = data.get("payment_inf")
    if payment is None or payment == []:
        payment = {}
    elif isinstance(payment, list) and len(payment) == 1:
        payment = payment[0]
    if not isinstance(payment, dict):
        raise NamhaeError("남해운송의 배송비 내역 형식을 확인해 주세요.")
    payment_status = _text(payment.get("payment_yn"), "배송비 결제 상태")
    if payment_status not in ("", "Y", "C", "N"):
        raise NamhaeError("남해운송의 배송비 결제 상태를 확인해 주세요.")

    raw_items = data.get("pro_inf")
    if raw_items is None:
        raw_items = []
    if not isinstance(raw_items, list):
        raise NamhaeError("남해운송의 상품 목록 형식을 확인해 주세요.")
    items = []
    seen = set()
    for entry in raw_items:
        if not isinstance(entry, dict):
            raise NamhaeError("남해운송의 상품 목록 형식을 확인해 주세요.")
        pro_no = str(entry.get("pro_no", "")).strip()
        if not re.fullmatch(r"[0-9]{1,8}", pro_no):
            raise NamhaeError("남해운송의 상품번호를 확인해 주세요.")
        pro_no = str(int(pro_no))
        if pro_no in seen:
            raise NamhaeError("남해운송 응답에 같은 상품번호가 여러 번 나왔어요.")
        seen.add(pro_no)
        items.append({
            "pro_no": pro_no,
            "product_code": _text(entry.get("pro_code"), "상품코드"),
            "product_name": _text(entry.get("pro_nm"), "상품명"),
            "product_status": _text(entry.get("pro_state_nm"), "상품 상태"),
            "shop_order_no": _text(entry.get("shop_order_no"), "쇼핑몰 주문번호"),
        })

    return NamhaeOrder(
        order_no, _text(data.get("state_nm"), "주문 상태"),
        _shipping_amount(payment.get("payment_mny")), payment_status or None, items,
    )


class NamhaeClient:
    def __init__(self, member_id: str, api_key: str, *, opener=None) -> None:
        if not member_id or not api_key:
            raise NamhaeError("남해운송 아이디와 API 키를 모두 입력해 주세요.")
        self.member_id = member_id
        self.api_key = api_key
        self.opener = opener if opener is not None else urllib.request.build_opener(NoRedirect())

    def fetch_order(self, order_no: str) -> NamhaeOrder:
        order_no = validate_order_number(order_no)
        body = json.dumps({
            "api_code": "EX_301",
            "mem_id": self.member_id,
            "mem_api_key": self.api_key,
            "order_no": order_no,
        }, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            ORDER_URL, data=body, method="POST", headers={"Content-Type": "text/plain; charset=utf-8"},
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                data = json.loads(response.read().decode("utf-8-sig"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise NamhaeAuthError("남해운송에서 연결을 거절했어요. 아이디와 API 키, 이용 권한을 확인해 주세요.") from None
            raise NamhaeError(f"남해운송에 연결할 수 없어요 (HTTP {exc.code}).") from None
        except OSError:
            raise NamhaeError("남해운송에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.") from None
        except ValueError:
            raise NamhaeError("남해운송의 응답을 읽을 수 없어요.") from None
        return _parse_order(data, order_no)
