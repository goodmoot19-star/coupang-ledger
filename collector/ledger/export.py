"""장부 화면용 데이터 내보내기.

웹앱이 지금은 이 파일(snapshot.json)을 읽고, 다음 단계에서는 같은 모양의 데이터를 Supabase에서 읽는다.
계산은 report.py 와 같은 규칙을 쓴다. 구매자 정보는 애초에 DB에 없으므로 여기에도 없다.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from .report import COMPLETED_CLAIMS, build_summary, daily_order_previews
from .runner import KEY_LIFETIME_DAYS, key_expiry_warning
from .store import Store
from .timeutil import now_kst

MONTHS_TO_EXPORT = 4


def _run_summary(row) -> dict:
    counts = json.loads(row["counts_json"]) if row["counts_json"] else {}
    growth = "failed" if counts.get("rocket_growth_failed") else "success" if "rocket_growth_orders" in counts else None
    return {"startedAt": row["started_at"], "finishedAt": row["finished_at"], "status": row["status"],
            "mode": row["mode"], "error": row["error"], "rocketGrowth": growth}


def _months_back(today: date, count: int) -> list[str]:
    months, cursor = [], today.replace(day=1)
    for _ in range(count):
        months.append(f"{cursor:%Y-%m}")
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    return months


def product_breakdown(store: Store, month: str) -> list[dict]:
    rows = store.conn.execute(
        "SELECT sale_key, vendor_item_id, product_name, recognition_date, quantity, settlement_amount "
        "FROM sales WHERE recognition_date LIKE ? AND vendor_item_id <> 'DELIVERY' "
        "ORDER BY vendor_item_id, recognition_date, sale_key", (f"{month}%",)).fetchall()
    products: dict[str, dict] = {}
    for row in rows:
        p = products.setdefault(row["vendor_item_id"], {
            "vendorItemId": row["vendor_item_id"], "name": row["product_name"], "quantity": 0,
            "settlement": 0, "cost": 0, "profit": 0, "missingCost": False, "unitCost": None})
        p["name"] = max(p["name"], row["product_name"])
        p["quantity"] += int(row["quantity"])
        p["settlement"] += int(row["settlement_amount"])
        cost = store.sale_cost(row)
        if cost is None:
            p["missingCost"] = True
        else:
            p["cost"] += cost[0]
            p["unitCost"] = cost[1]
    result = []
    for p in products.values():
        p["profit"] = None if p["missingCost"] else p["settlement"] - p["cost"]
        p["margin"] = (round(p["profit"] / p["settlement"] * 100, 1)
                       if p["profit"] is not None and p["settlement"] else None)
        result.append(p)
    # 원가 미입력 상품을 맨 위로, 그다음 정산액 큰 순
    result.sort(key=lambda p: (not p["missingCost"], -p["settlement"]))
    return result


def daily_series(store: Store, month: str) -> list[dict]:
    first = date.fromisoformat(f"{month}-01")
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    days = {}
    cursor = first
    while cursor <= last:
        days[cursor.isoformat()] = {"date": cursor.isoformat(), "orders": 0, "settlement": 0}
        cursor += timedelta(days=1)
    for row in store.conn.execute(
            "SELECT substr(ordered_at,1,10) AS d, SUM(order_amount) AS amt FROM orders "
            "WHERE ordered_at LIKE ? GROUP BY d", (f"{month}%",)):
        days[row["d"]]["orders"] += int(row["amt"])
    placeholders = ", ".join("?" for _ in COMPLETED_CLAIMS)
    for row in store.conn.execute(
            f"""SELECT substr(o.ordered_at,1,10) AS d,
                       SUM(o.order_amount * c.quantity * 1.0 / NULLIF(o.quantity,0)) AS amt
                FROM claims c JOIN orders o ON o.order_id=c.order_id AND o.vendor_item_id=c.vendor_item_id
                WHERE o.ordered_at LIKE ? AND c.claim_status IN ({placeholders}) GROUP BY d""",
            (f"{month}%", *COMPLETED_CLAIMS)):
        days[row["d"]]["orders"] -= round(row["amt"])
    for row in store.conn.execute(
            "SELECT recognition_date AS d, SUM(settlement_amount) AS amt FROM sales "
            "WHERE recognition_date LIKE ? GROUP BY d", (f"{month}%",)):
        days[row["d"]]["settlement"] += int(row["amt"])
    return list(days.values())


def build_snapshot(store: Store, today: date, mode: str, key_issued_at: date | None = None) -> dict:
    months = _months_back(today, MONTHS_TO_EXPORT)
    summaries, products, daily = {}, {}, {}
    for month in months:
        s = build_summary(store, month, today)
        summaries[month] = {
            "orderNet": s.order_net, "orderGross": s.order_gross, "orderClaimed": s.order_claimed,
            "orderCount": s.order_count, "claimCount": s.claim_count,
            "settlement": s.settlement, "profit": s.profit, "expenses": s.expenses,
            "profitAfterExpenses": s.profit_after_expenses,
            "missingCost": [{"vendorItemId": k, "name": v} for k, v in sorted(s.missing_cost.items())],
        }
        products[month] = product_breakdown(store, month)
        daily[month] = daily_series(store, month)

    payouts = [
        {"date": r["settlement_date"], "amount": int(r["amt"]), "status": r["status"],
         "from": r["rf"], "to": r["rt"]}
        for r in store.conn.execute(
            "SELECT settlement_date, status, MIN(recognition_from) AS rf, MAX(recognition_to) AS rt, "
            "SUM(final_amount) AS amt FROM payouts GROUP BY settlement_date, status "
            "ORDER BY settlement_date DESC LIMIT 12")
    ]
    runs = [_run_summary(row) for row in store.recent_runs(10)]
    success = store.last_success()
    warnings = []
    key_warning = key_expiry_warning(key_issued_at, today)
    if key_warning:
        warnings.append(key_warning)
    if runs and runs[0]["status"] in ("failed", "interrupted"):
        warnings.append(f"최근 수집이 실패했습니다: {runs[0]['error'] or runs[0]['status']}")

    return {
        "generatedAt": now_kst().isoformat(),
        "today": today.isoformat(),
        "mode": mode,
        "lastSync": success["finished_at"] if success else None,
        "keyExpiresOn": (key_issued_at + timedelta(days=KEY_LIFETIME_DAYS)).isoformat() if key_issued_at else None,
        "warnings": warnings,
        "months": months,
        "summaries": summaries,
        "daily": daily,
        "orderPreviews": daily_order_previews(store, f"{months[-1]}-01", mode),
        "products": products,
        "payouts": payouts,
        "runs": runs,
    }


def write_snapshot(store: Store, today: date, mode: str, out_path: Path,
                   key_issued_at: date | None = None) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot = build_snapshot(store, today, mode, key_issued_at)
    out_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    return out_path
