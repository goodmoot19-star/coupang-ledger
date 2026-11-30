"""장부 저장소. 지금은 로컬 SQLite, 다음 단계에서 같은 표 구조로 Supabase에 올린다.

모든 쓰기는 기본 키 기준 덮어쓰기(upsert)라서 같은 기간을 몇 번 가져와도 줄이 늘지 않는다.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .namhae_client import NamhaeOrder

SCHEMA_PATH = Path(__file__).with_name("schema_sqlite.sql")

PRIMARY_KEYS = {
    "orders": "order_item_key",
    "claims": "claim_key",
    "sales": "sale_key",
    "payouts": "payout_key",
    "namhae_orders": "order_no",
    "namhae_order_items": "order_no,pro_no",
}


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    def close(self) -> None:
        self.conn.close()

    # ---------- 덮어쓰기 ----------

    def upsert(self, table: str, rows: list[dict]) -> int:
        if not rows:
            return 0
        key = PRIMARY_KEYS[table]
        key_columns = key.split(",")
        columns = list(rows[0].keys())
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{c}=excluded.{c}" for c in columns if c not in key_columns)
        sql = (f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders}) "
               f"ON CONFLICT({key}) DO UPDATE SET {updates}")
        self.conn.executemany(sql, [tuple(r[c] for c in columns) for r in rows])
        return len(rows)

    def save_namhae_order(self, order: NamhaeOrder, updated_at: str) -> None:
        with self.conn:
            self.upsert("namhae_orders", [{
                "order_no": order.order_no,
                "order_status": order.order_status,
                "shipping_amount": order.shipping_amount,
                "shipping_payment_status": order.shipping_payment_status,
                "updated_at": updated_at,
                "pending_upload": 1,
            }])
            self.upsert("namhae_order_items", [
                {**item, "order_no": order.order_no, "updated_at": updated_at}
                for item in order.items
            ])

    def touch_products(self, rows: list[dict], seen_on: str) -> None:
        for row in rows:
            if row["vendor_item_id"] == "DELIVERY":
                continue
            self.conn.execute(
                "INSERT INTO products (vendor_item_id, product_name, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(vendor_item_id) DO UPDATE SET "
                "product_name=excluded.product_name, last_seen=max(last_seen, excluded.last_seen)",
                (row["vendor_item_id"], row["product_name"], seen_on, seen_on),
            )

    # ---------- 원가 ----------

    def set_cost(self, vendor_item_id: str, unit_cost: int, effective_from: str, now: str) -> None:
        self.conn.execute(
            "INSERT INTO product_costs (vendor_item_id, unit_cost, effective_from, created_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(vendor_item_id, effective_from) "
            "DO UPDATE SET unit_cost=excluded.unit_cost, created_at=excluded.created_at",
            (vendor_item_id, unit_cost, effective_from, now),
        )
        self.conn.commit()

    def cost_on(self, vendor_item_id: str, day: str) -> int | None:
        row = self.conn.execute(
            "SELECT unit_cost FROM product_costs WHERE vendor_item_id=? AND effective_from<=? "
            "ORDER BY effective_from DESC LIMIT 1",
            (vendor_item_id, day),
        ).fetchone()
        return None if row is None else int(row["unit_cost"])

    def sale_cost(self, sale: sqlite3.Row) -> tuple[int, int] | None:
        """실제 출고가 확정된 판매의 총원가와 표시용 개당 원가. 나머지는 입력 원가를 쓴다."""
        quantity = int(sale["quantity"])
        if quantity:
            row = self.conn.execute(
                "SELECT cost_amount FROM inventory_sale_costs WHERE sale_key=? AND quantity=?",
                (sale["sale_key"], quantity),
            ).fetchone()
            if row is not None:
                cost = int(row["cost_amount"])
                return cost, (2 * abs(cost) + abs(quantity)) // (2 * abs(quantity))
        unit = self.cost_on(sale["vendor_item_id"], sale["recognition_date"])
        return None if unit is None else (unit * quantity, unit)

    # ---------- 실행 이력 ----------

    def start_run(self, run_id: str, mode: str, started_at: str, window_from: str, window_to: str) -> None:
        self.conn.execute(
            "INSERT INTO sync_runs (run_id, mode, started_at, status, window_from, window_to) "
            "VALUES (?, ?, ?, 'running', ?, ?)",
            (run_id, mode, started_at, window_from, window_to),
        )
        self.conn.commit()

    def mark_interrupted_runs(self, current_run_id: str, now: str) -> list[sqlite3.Row]:
        """시작만 있고 끝이 없는 이전 실행을 찾아 '중간에 멈춤'으로 표시한다."""
        stale = self.conn.execute(
            "SELECT * FROM sync_runs WHERE status='running' AND run_id<>?", (current_run_id,)
        ).fetchall()
        for row in stale:
            self.conn.execute(
                "UPDATE sync_runs SET status='interrupted', finished_at=?, "
                "error='종료 기록 없이 멈춤(PC 종료·절전·강제 종료 추정)' WHERE run_id=?",
                (now, row["run_id"]),
            )
        self.conn.commit()
        return stale

    def finish_run(self, run_id: str, finished_at: str, status: str,
                   counts: dict | None = None, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE sync_runs SET finished_at=?, status=?, counts_json=?, error=? WHERE run_id=?",
            (finished_at, status, json.dumps(counts, ensure_ascii=False) if counts else None,
             error, run_id),
        )
        self.conn.commit()

    def recent_runs(self, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()

    def last_success(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM sync_runs WHERE status='success' ORDER BY finished_at DESC LIMIT 1"
        ).fetchone()

    # ---------- 상태 값 ----------

    def set_state(self, key: str, value: str, now: str) -> None:
        self.conn.execute(
            "INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, value, now),
        )
        self.conn.commit()

    def get_state(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
        return None if row is None else row["value"]
