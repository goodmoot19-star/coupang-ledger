"""장부 요약: 주문금액, 정산액, 예상이익, 다음 지급. 휴대폰 첫 화면에 들어갈 숫자와 같다.

네 숫자는 기준 날짜가 다르다.
- 주문금액: 주문일 기준, 취소·반품 완료분을 뺀다.
- 정산액: 매출인식일(구매확정 등) 기준.
- 예상이익: 정산액 − 매입원가 − 직접 입력한 비용. 원가가 없는 상품은 빼고 따로 표시한다.
- 지급: 지급(예정)일 기준.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .store import Store
from .timeutil import to_kst_iso

COMPLETED_CLAIMS = {"CANCEL_COMPLETED", "RETURNS_COMPLETED", "CANCEL", "RETURNS_COMPLETE"}


@dataclass
class Summary:
    month: str
    order_gross: int = 0
    order_claimed: int = 0
    order_count: int = 0
    claim_count: int = 0
    settlement: int = 0
    profit: int = 0
    expenses: int = 0
    missing_cost: dict[str, str] = field(default_factory=dict)
    next_payout: dict | None = None
    last_payout: dict | None = None
    last_sync: str | None = None

    @property
    def order_net(self) -> int:
        return self.order_gross - self.order_claimed

    @property
    def profit_after_expenses(self) -> int:
        return self.profit - self.expenses


def daily_order_previews(store: Store, first_day: str, mode: str = "live") -> dict:
    days: dict = {}
    lower_bound = (date.fromisoformat(first_day) - timedelta(days=1)).isoformat()
    for row in store.conn.execute(
        "SELECT ordered_at, source, vendor_item_id, product_name, quantity, order_amount FROM orders "
        "WHERE ordered_at >= ? AND source IN ('api', 'mock', 'rocket_growth_api')", (lower_bound,),
    ):
        if (row["source"] == "mock") != (mode == "mock"):
            continue
        day = to_kst_iso(row["ordered_at"])[:10]
        if day < first_day:
            continue
        channel = "growth" if row["source"] == "rocket_growth_api" else "seller"
        option_id = row["vendor_item_id"]
        items = days.setdefault(day, {}).setdefault(channel, {})
        item = items.setdefault(option_id, {"vendorItemId": option_id, "name": "", "channel": channel, "amount": 0, "quantity": 0})
        item["name"] = max(item["name"], row["product_name"] or "")
        item["quantity"] += row["quantity"]
        item["amount"] += row["order_amount"]
    return {day: {channel: list(items.values()) for channel, items in channels.items()} for day, channels in days.items()}


def build_summary(store: Store, month: str, today: date) -> Summary:
    s = Summary(month=month)
    conn = store.conn
    like = f"{month}%"

    row = conn.execute(
        "SELECT COALESCE(SUM(order_amount),0) AS amt, COUNT(DISTINCT order_id) AS n "
        "FROM orders WHERE ordered_at LIKE ?", (like,)).fetchone()
    s.order_gross, s.order_count = int(row["amt"]), int(row["n"])

    placeholders = ", ".join("?" for _ in COMPLETED_CLAIMS)
    row = conn.execute(
        f"""SELECT COALESCE(SUM(o.order_amount * c.quantity * 1.0 / NULLIF(o.quantity, 0)), 0) AS amt,
                   COUNT(DISTINCT c.receipt_id) AS n
            FROM claims c JOIN orders o
              ON o.order_id = c.order_id AND o.vendor_item_id = c.vendor_item_id
            WHERE o.ordered_at LIKE ? AND c.claim_status IN ({placeholders})""",
        (like, *COMPLETED_CLAIMS)).fetchone()
    s.order_claimed, s.claim_count = round(row["amt"]), int(row["n"])

    for sale in conn.execute("SELECT * FROM sales WHERE recognition_date LIKE ?", (like,)):
        s.settlement += int(sale["settlement_amount"])
        if sale["vendor_item_id"] == "DELIVERY":
            s.profit += int(sale["settlement_amount"])
            continue
        cost = store.sale_cost(sale)
        if cost is None:
            s.missing_cost[sale["vendor_item_id"]] = sale["product_name"]
            continue
        s.profit += int(sale["settlement_amount"]) - cost[0]

    row = conn.execute("SELECT COALESCE(SUM(amount),0) AS amt FROM expenses WHERE expense_date LIKE ?",
                       (like,)).fetchone()
    s.expenses = int(row["amt"])

    nxt = conn.execute(
        "SELECT settlement_date, SUM(final_amount) AS amt FROM payouts "
        "WHERE status <> 'DONE' AND settlement_date >= ? GROUP BY settlement_date "
        "ORDER BY settlement_date LIMIT 1", (today.isoformat(),)).fetchone()
    if nxt:
        s.next_payout = {"date": nxt["settlement_date"], "amount": int(nxt["amt"])}
    last = conn.execute(
        "SELECT settlement_date, SUM(final_amount) AS amt FROM payouts WHERE status = 'DONE' "
        "GROUP BY settlement_date ORDER BY settlement_date DESC LIMIT 1").fetchone()
    if last:
        s.last_payout = {"date": last["settlement_date"], "amount": int(last["amt"])}

    success = store.last_success()
    s.last_sync = success["finished_at"] if success else None
    return s


def won(value: int) -> str:
    return f"{value:,}원"


def format_summary(s: Summary) -> str:
    lines = [
        f"■ {s.month} 장부 요약",
        f"  마지막 수집: {s.last_sync or '아직 없음'}",
        "",
        f"  주문금액     {won(s.order_net):>14}  (주문 {s.order_count}건, 취소·반품 {s.claim_count}건 {won(s.order_claimed)} 제외)",
        f"  정산액       {won(s.settlement):>14}  (매출인식일 기준)",
        f"  예상이익     {won(s.profit_after_expenses):>14}  (원가 입력 상품만, 비용 {won(s.expenses)} 반영)",
    ]
    if s.next_payout:
        lines.append(f"  다음 지급    {won(s.next_payout['amount']):>14}  ({s.next_payout['date']} 예정)")
    if s.last_payout:
        lines.append(f"  최근 지급    {won(s.last_payout['amount']):>14}  ({s.last_payout['date']} 완료)")
    if s.missing_cost:
        lines.append("")
        lines.append(f"  ! 원가 미입력 상품 {len(s.missing_cost)}개 - 이익 합계에서 빠졌습니다")
        for vid, name in sorted(s.missing_cost.items()):
            lines.append(f"    - {vid} {name}")
    return "\n".join(lines)
