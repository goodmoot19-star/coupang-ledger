"""가짜 쿠팡 판매자 API.

실제 클라이언트(coupang_client.CoupangClient)와 같은 메서드, 같은 응답 모양을 돌려준다.
그래서 수집기는 가짜인지 진짜인지 모른 채 똑같이 동작한다.

- 같은 날짜의 주문은 언제 만들어도 똑같다(날짜별 고정 시드). 그래서 두 번 수집해도 결과가 같다.
- 주문은 기준일(anchor)과의 차이에 따라 결제 → 배송 → 구매확정 → 정산으로 진행된다.
- 구매자 이름·주소·전화번호도 실제처럼 응답에 넣는다. 수집기가 이것을 버리는지 테스트하기 위해서다.

주의: 응답 필드 이름은 공개 자료와 경험으로 만든 추정치다. 첫 실제 연결 때 진단 모드로 확인하고 고친다.
주정산·월정산의 실제 지급 규칙(선지급 비율 등)은 단순화했다.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

PAGE_SIZE = 50
HISTORY_DAYS = 120


@dataclass(frozen=True)
class MockProduct:
    vendor_item_id: str
    name: str
    price: int
    fee_ratio: float      # 판매수수료율(부가세 별도)
    demo_cost: int        # 시연용 매입원가


PRODUCTS: tuple[MockProduct, ...] = (
    MockProduct("70010001", "무소음 탁상시계 화이트", 18900, 0.108, 7200),
    MockProduct("70010002", "무소음 탁상시계 블랙", 18900, 0.108, 7200),
    MockProduct("70020001", "실리콘 주방 집게 2P", 9900, 0.108, 3100),
    MockProduct("70030001", "대용량 수납 바구니 L", 24500, 0.078, 9800),
    MockProduct("70030002", "대용량 수납 바구니 M", 19800, 0.078, 7900),
    MockProduct("70040001", "차량용 핸드폰 거치대", 15900, 0.108, 5600),
    MockProduct("70050001", "극세사 욕실 발매트", 12900, 0.078, 4300),
    MockProduct("70060001", "스테인리스 텀블러 500ml", 21900, 0.108, 8700),
)

ORDER_STATUS_BY_AGE = ["ACCEPT", "INSTRUCT", "DEPARTURE", "DELIVERING"]


@dataclass
class _Line:
    product: MockProduct
    quantity: int


@dataclass
class _Order:
    order_id: str
    shipment_box_id: str
    ordered_at: datetime
    lines: list[_Line]
    seller_discount: int
    delivery_fee: int
    outcome: str                    # normal | cancel | early_return | late_return
    delivered_on: date
    confirm_on: date | None         # 구매확정일 = 매출인식일
    claim_on: date | None           # 취소·반품 접수일
    claim_done_on: date | None      # 취소·반품 완료일


class MockCoupangClient:
    """CoupangClient와 같은 인터페이스를 가진 가짜 API."""

    verified = True   # 가짜는 언제나 실행 가능

    def __init__(self, anchor: date, seed: str = "ledger-demo") -> None:
        self.anchor = anchor
        self.seed = seed
        self._orders = self._build_orders()

    # ---------- 가짜 세계 만들기 ----------

    def _build_orders(self) -> list[_Order]:
        orders: list[_Order] = []
        start = self.anchor - timedelta(days=HISTORY_DAYS)
        day = start
        while day <= self.anchor:
            orders.extend(self._orders_for_day(day))
            day += timedelta(days=1)
        return orders

    def _orders_for_day(self, day: date) -> list[_Order]:
        rng = random.Random(f"{self.seed}:{day.isoformat()}")
        count = rng.randint(2, 8)
        result: list[_Order] = []
        for idx in range(count):
            order_id = f"3{day:%y%m%d}{idx:04d}"
            ordered_at = datetime.combine(day, time(rng.randint(7, 23), rng.randint(0, 59)))
            lines = [
                _Line(product, rng.choice([1, 1, 1, 2, 3]))
                for product in rng.sample(PRODUCTS, k=rng.choice([1, 1, 1, 2]))
            ]
            roll = rng.random()
            if roll < 0.06:
                outcome = "cancel"
            elif roll < 0.09:
                outcome = "early_return"
            elif roll < 0.11:
                outcome = "late_return"
            else:
                outcome = "normal"
            delivered_on = day + timedelta(days=4)
            confirm_on: date | None = delivered_on + timedelta(days=rng.randint(1, 7))
            claim_on = claim_done_on = None
            if outcome == "cancel":
                claim_on = day + timedelta(days=rng.randint(0, 1))
                claim_done_on = claim_on
                confirm_on = None
            elif outcome == "early_return":
                claim_on = delivered_on + timedelta(days=1)
                claim_done_on = claim_on + timedelta(days=4)
                confirm_on = None
            elif outcome == "late_return":
                claim_on = confirm_on + timedelta(days=2)
                claim_done_on = claim_on + timedelta(days=4)
            result.append(_Order(
                order_id=order_id,
                shipment_box_id=f"{order_id}1",
                ordered_at=ordered_at,
                lines=lines,
                seller_discount=1000 if rng.random() < 0.15 else 0,
                delivery_fee=3000 if rng.random() < 0.1 else 0,
                outcome=outcome,
                delivered_on=delivered_on,
                confirm_on=confirm_on,
                claim_on=claim_on,
                claim_done_on=claim_done_on,
            ))
        return result

    def _status_of(self, order: _Order) -> str:
        age = (self.anchor - order.ordered_at.date()).days
        if age < len(ORDER_STATUS_BY_AGE):
            return ORDER_STATUS_BY_AGE[age]
        return "FINAL_DELIVERY"

    # ---------- 쪽 나누기 ----------

    @staticmethod
    def _page(items: list[dict], token: str | None) -> tuple[list[dict], str]:
        offset = int(token or 0)
        chunk = items[offset:offset + PAGE_SIZE]
        nxt = offset + PAGE_SIZE
        return chunk, (str(nxt) if nxt < len(items) else "")

    # ---------- API 흉내 ----------

    def list_ordersheets(self, day_from: date, day_to: date, status: str,
                         next_token: str | None = None) -> dict:
        rows = []
        for order in self._orders:
            day = order.ordered_at.date()
            if not (day_from <= day <= day_to) or day > self.anchor:
                continue
            if self._status_of(order) != status:
                continue
            rows.append({
                "shipmentBoxId": int(order.shipment_box_id),
                "orderId": int(order.order_id),
                "orderedAt": order.ordered_at.isoformat(),
                "status": status,
                "orderer": {"name": "테스트구매자", "email": "buyer@example.com",
                            "safeNumber": "0502-0000-0000"},
                "receiver": {"name": "테스트수취인", "safeNumber": "0502-1111-1111",
                             "addr1": "서울시 어딘가 1", "addr2": "101호", "postCode": "00000"},
                "orderItems": [
                    {
                        "vendorItemId": int(line.product.vendor_item_id),
                        "vendorItemName": line.product.name,
                        "shippingCount": line.quantity,
                        "salesPrice": line.product.price,
                        "orderPrice": line.product.price * line.quantity,
                        "discountPrice": 0,
                    }
                    for line in order.lines
                ],
            })
        data, token = self._page(rows, next_token)
        return {"code": 200, "message": "OK", "data": data, "nextToken": token}

    def list_return_requests(self, day_from: date, day_to: date,
                             next_token: str | None = None, *, cancel_type: str = "RETURN") -> dict:
        rows = []
        for order in self._orders:
            if order.claim_on is None or order.claim_on > self.anchor:
                continue
            if not (day_from <= order.claim_on <= day_to):
                continue
            is_cancel = order.outcome == "cancel"
            if is_cancel != (cancel_type == "CANCEL"):
                continue   # 실제 API처럼 즉시취소는 cancelType=CANCEL 로만 나온다
            done = order.claim_done_on is not None and order.claim_done_on <= self.anchor
            if is_cancel:
                status = "CANCEL_COMPLETED"
            else:
                status = "RETURNS_COMPLETED" if done else "RETURNS_UNCHECKED"
            rows.append({
                "receiptId": int(f"9{order.order_id[1:]}"),
                "orderId": int(order.order_id),
                "receiptType": "CANCEL" if is_cancel else "RETURN",
                "receiptStatus": status,
                "createdAt": datetime.combine(order.claim_on, time(12, 0)).isoformat(),
                "requesterName": "테스트구매자",
                "requesterPhoneNumber": "0502-0000-0000",
                "requesterAddress": "서울시 어딘가 1",
                "returnItems": [
                    {
                        "vendorItemId": int(line.product.vendor_item_id),
                        "vendorItemName": line.product.name,
                        "purchaseCount": line.quantity,
                        "cancelCount": line.quantity,
                    }
                    for line in order.lines
                ],
            })
        data, token = self._page(rows, next_token)
        return {"code": 200, "message": "OK", "data": data, "nextToken": token}

    def _sale_rows(self) -> list[dict]:
        rows = []
        for order in self._orders:
            events = []
            if order.confirm_on is not None:
                events.append(("SALE", order.confirm_on, 1))
            if order.outcome == "late_return" and order.claim_done_on is not None:
                events.append(("REFUND", order.claim_done_on, -1))
            for sale_type, recognized_on, sign in events:
                items = []
                discount_left = order.seller_discount
                for line in order.lines:
                    sale_amount = line.product.price * line.quantity
                    discount = discount_left
                    discount_left = 0
                    fee = round((sale_amount - discount) * line.product.fee_ratio)
                    fee_vat = round(fee * 0.1)
                    items.append({
                        "vendorItemId": int(line.product.vendor_item_id),
                        "vendorItemName": line.product.name,
                        "salePrice": line.product.price,
                        "quantity": sign * line.quantity,
                        "saleAmount": sign * sale_amount,
                        "sellerDiscountCoupon": sign * discount,
                        "downloadableCoupon": 0,
                        "serviceFee": sign * fee,
                        "serviceFeeVat": sign * fee_vat,
                        "settlementAmount": sign * (sale_amount - discount - fee - fee_vat),
                    })
                delivery = None
                if order.delivery_fee:
                    dfee = round(order.delivery_fee * 0.03)
                    dvat = round(dfee * 0.1)
                    delivery = {
                        "amount": sign * order.delivery_fee,
                        "fee": sign * dfee,
                        "feeVat": sign * dvat,
                        "settlementAmount": sign * (order.delivery_fee - dfee - dvat),
                    }
                rows.append({
                    "orderId": int(order.order_id),
                    "saleType": sale_type,
                    "saleDate": order.ordered_at.date().isoformat(),
                    "recognitionDate": recognized_on.isoformat(),
                    "settlementDate": self._payout_date(recognized_on).isoformat(),
                    "items": items,
                    "deliveryFee": delivery,
                })
        return rows

    @staticmethod
    def _week_bounds(day: date) -> tuple[date, date]:
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)

    def _payout_date(self, recognized_on: date) -> date:
        _, week_end = self._week_bounds(recognized_on)
        return week_end + timedelta(days=15)

    def list_revenue_history(self, day_from: date, day_to: date,
                             token: str | None = None) -> dict:
        # 실제 API는 전날까지만 조회된다고 알려져 있어 같은 제약을 둔다.
        last_allowed = self.anchor - timedelta(days=1)
        rows = [
            r for r in self._sale_rows()
            if day_from.isoformat() <= r["recognitionDate"] <= min(day_to, last_allowed).isoformat()
        ]
        rows.sort(key=lambda r: (r["recognitionDate"], r["orderId"], r["saleType"]))
        data, nxt = self._page(rows, token)
        return {"code": 200, "message": "OK", "hasNext": bool(nxt), "nextToken": nxt, "data": data}

    def list_settlement_histories(self, year_month: str) -> dict:
        if year_month > f"{self.anchor:%Y-%m}":
            # 실제 API는 이번 달 이후 매출인식월을 400 으로 거절한다.
            from .coupang_client import PermanentError
            raise PermanentError(f"400 요청 오류: 조회할 수 없는 매출인식월 {year_month}")
        weeks: dict[date, dict] = {}
        for row in self._sale_rows():
            recognized = date.fromisoformat(row["recognitionDate"])
            if recognized >= self.anchor:
                continue
            week_start, week_end = self._week_bounds(recognized)
            if f"{week_end:%Y-%m}" != year_month:
                continue
            acc = weeks.setdefault(week_start, {"week_end": week_end, "sale": 0, "fee": 0, "settle": 0})
            for item in row["items"]:
                acc["sale"] += item["saleAmount"] - item["sellerDiscountCoupon"]
                acc["fee"] += item["serviceFee"] + item["serviceFeeVat"]
                acc["settle"] += item["settlementAmount"]
            if row["deliveryFee"]:
                d = row["deliveryFee"]
                acc["sale"] += d["amount"]
                acc["fee"] += d["fee"] + d["feeVat"]
                acc["settle"] += d["settlementAmount"]
        data = []
        for week_start in sorted(weeks):
            acc = weeks[week_start]
            pay_on = acc["week_end"] + timedelta(days=15)
            data.append({
                "settlementType": "WEEKLY",
                "settlementDate": pay_on.isoformat(),
                "revenueRecognitionDateFrom": week_start.isoformat(),
                "revenueRecognitionDateTo": acc["week_end"].isoformat(),
                "totalSale": acc["sale"],
                "serviceFee": acc["fee"],
                "settlementTargetAmount": acc["settle"],
                "deductionAmount": 0,
                "finalAmount": acc["settle"],
                "status": "DONE" if pay_on <= self.anchor else "SUBJECT",
            })
        return {"code": 200, "message": "OK", "data": data}

    # 시연용: 상품별 원가 표
    @staticmethod
    def demo_costs() -> dict[str, int]:
        return {p.vendor_item_id: p.demo_cost for p in PRODUCTS}
