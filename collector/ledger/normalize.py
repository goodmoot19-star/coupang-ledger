"""쿠팡 응답을 장부 표의 한 줄로 바꾼다.

장부에 필요한 칸만 골라 담는다. 구매자 이름·주소·전화번호는 여기서 버려지고 어디에도 남지 않는다.
"""

from __future__ import annotations

from .timeutil import to_kst_iso


def order_rows(sheet: dict, source: str, updated_at: str) -> list[dict]:
    rows = []
    for item in sheet.get("orderItems", []):
        vendor_item_id = str(item["vendorItemId"])
        quantity = int(item.get("shippingCount", 0))
        amount = item.get("orderPrice")
        if amount is None:
            amount = int(item.get("salesPrice", 0)) * quantity
        rows.append({
            "order_item_key": f"{sheet['shipmentBoxId']}:{vendor_item_id}",
            "order_id": str(sheet["orderId"]),
            "shipment_box_id": str(sheet["shipmentBoxId"]),
            "vendor_item_id": vendor_item_id,
            "product_name": item.get("vendorItemName", ""),
            "ordered_at": to_kst_iso(sheet["orderedAt"]),
            "status": sheet.get("status", ""),
            "quantity": quantity,
            "order_amount": int(amount) - int(item.get("discountPrice", 0) or 0),
            "source": source,
            "updated_at": updated_at,
        })
    return rows


def claim_rows(receipt: dict, source: str, updated_at: str) -> list[dict]:
    rows = []
    for item in receipt.get("returnItems", []):
        vendor_item_id = str(item["vendorItemId"])
        rows.append({
            "claim_key": f"{receipt['receiptId']}:{vendor_item_id}",
            "receipt_id": str(receipt["receiptId"]),
            "order_id": str(receipt["orderId"]),
            "vendor_item_id": vendor_item_id,
            "claim_type": receipt.get("receiptType", ""),
            "claim_status": receipt.get("receiptStatus", ""),
            "quantity": int(item.get("cancelCount") or item.get("purchaseCount") or 0),
            "created_at": to_kst_iso(receipt["createdAt"]),
            "source": source,
            "updated_at": updated_at,
        })
    return rows


def _signed(value, refund: bool) -> int:
    """환불은 항상 빼는 값이 되게 한다. 쿠팡 예시에는 REFUND 금액이 양수로 나오기도 하고,
    음수로 오는 경우도 있으므로 부호를 하나로 맞춘다."""
    number = int(value or 0)
    return -abs(number) if refund else number


def sale_rows(record: dict, source: str, updated_at: str) -> list[dict]:
    refund = str(record.get("saleType", "SALE")).upper() == "REFUND"
    base = {
        "order_id": str(record["orderId"]),
        "sale_type": record.get("saleType", "SALE"),
        "sale_date": record.get("saleDate"),
        "recognition_date": record["recognitionDate"],
        "settlement_date": record.get("settlementDate"),
        "source": source,
        "updated_at": updated_at,
    }
    rows = []
    for item in record.get("items", []):
        vendor_item_id = str(item["vendorItemId"])
        rows.append({
            **base,
            "sale_key": f"{base['order_id']}:{base['sale_type']}:{vendor_item_id}:{base['recognition_date']}",
            "vendor_item_id": vendor_item_id,
            "product_name": item.get("vendorItemName", ""),
            "quantity": _signed(item.get("quantity", 0), refund),
            "sale_amount": _signed(item.get("saleAmount", 0), refund),
            "seller_discount": _signed(int(item.get("sellerDiscountCoupon", 0) or 0)
                                       + int(item.get("downloadableCoupon", 0) or 0), refund),
            "service_fee": _signed(int(item.get("serviceFee", 0) or 0)
                                   + int(item.get("serviceFeeVat", 0) or 0), refund),
            "settlement_amount": _signed(item.get("settlementAmount", 0), refund),
        })
    delivery = record.get("deliveryFee")
    if delivery and int(delivery.get("amount", 0)):
        rows.append({
            **base,
            "sale_key": f"{base['order_id']}:{base['sale_type']}:DELIVERY:{base['recognition_date']}",
            "vendor_item_id": "DELIVERY",
            "product_name": "배송비",
            "quantity": 0,
            "sale_amount": _signed(delivery.get("amount", 0), refund),
            "seller_discount": 0,
            "service_fee": _signed(int(delivery.get("fee", 0) or 0)
                                   + int(delivery.get("feeVat", 0) or 0), refund),
            "settlement_amount": _signed(delivery.get("settlementAmount", 0), refund),
        })
    return rows


def payout_row(record: dict, source: str, updated_at: str) -> dict:
    return {
        "payout_key": f"{record['settlementType']}:{record['settlementDate']}:{record['revenueRecognitionDateFrom']}",
        "settlement_type": record["settlementType"],
        "settlement_date": record["settlementDate"],
        "recognition_from": record["revenueRecognitionDateFrom"],
        "recognition_to": record["revenueRecognitionDateTo"],
        "total_sale": int(record.get("totalSale", 0)),
        "service_fee": int(record.get("serviceFee", 0)),
        "deduction_amount": int(record.get("deductionAmount", 0)),
        "final_amount": int(record.get("finalAmount", 0)),
        "status": record.get("status", ""),
        "source": source,
        "updated_at": updated_at,
    }
