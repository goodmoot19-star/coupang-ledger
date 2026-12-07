"""Supabase 동기화 테스트. 실제 Supabase 대신 메모리 속 가짜 REST 서버를 쓴다."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date

from ledger.alerts import MemoryNotifier
from ledger.config import Config
from ledger.export import product_breakdown
from ledger.mock_coupang import MockCoupangClient
from ledger.report import build_summary
from ledger.runner import run_sync
from ledger.store import Store
from ledger.supabase_sync import SupabaseSync

TODAY = date(2026, 11, 23)


class FakeRest:
    """PostgREST 의 upsert(merge-duplicates)와 select 만 흉내 낸다."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[tuple, dict]] = {}
        self.calls: list[tuple[str, str, int]] = []

    def __call__(self, method, path, params, body, headers):
        table = self.tables.setdefault(path, {})
        if method == "POST":
            keys = params["on_conflict"].split(",")
            assert headers["Prefer"].startswith("resolution=merge-duplicates")
            for row in body:
                table[tuple(row[k] for k in keys)] = {**table.get(tuple(row[k] for k in keys), {}), **row}
            self.calls.append((method, path, len(body)))
            return None
        if method == "GET":
            rows = list(table.values())
            offset, limit = int(params.get("offset", 0)), int(params.get("limit", 1000))
            return rows[offset:offset + limit]
        raise AssertionError(method)


def fresh_store() -> Store:
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    return Store(tmp.name)


def cfg() -> Config:
    return Config(refetch_days=14, initial_backfill_days=90)


class SupabaseSyncTest(unittest.TestCase):
    def test_stock_costs_override_manual_cost_per_sale_and_refund(self):
        store, rest = fresh_store(), FakeRest()
        self.addCleanup(store.close)
        base = {
            "order_id": "A", "vendor_item_id": "88", "product_name": "상품",
            "recognition_date": "2026-11-20", "sale_amount": 0, "service_fee": 0,
            "seller_discount": 0, "source": "api", "updated_at": "2026-11-21",
        }
        with store.conn:
            store.upsert("sales", [
                {**base, "sale_key": "sale", "sale_type": "SALE", "quantity": 3, "settlement_amount": 10000},
                {**base, "sale_key": "refund", "sale_type": "REFUND", "quantity": -1, "settlement_amount": -3000},
                {**base, "sale_key": "legacy", "sale_type": "SALE", "quantity": 2, "settlement_amount": 6000},
            ])
        store.set_cost("88", 2000, "2026-11-01", "2026-11-21")
        rest.tables["inventory_sale_costs"] = {
            ("sale",): {"sale_key": "sale", "quantity": 3, "cost_amount": 6500},
            ("refund",): {"sale_key": "refund", "quantity": -1, "cost_amount": -2167},
            ("legacy",): {"sale_key": "legacy", "quantity": 1, "cost_amount": 900},
        }
        self.assertEqual(SupabaseSync(rest).pull_inventory_sale_costs(store), 3)
        self.assertEqual(build_summary(store, "2026-11", TODAY).profit, 4667)
        self.assertEqual(product_breakdown(store, "2026-11")[0]["cost"], 8333)

    def test_first_push_sends_everything_then_only_changed_rows(self):
        store, rest = fresh_store(), FakeRest()
        sync = SupabaseSync(rest)
        first = run_sync(cfg(), MockCoupangClient(anchor=TODAY), store, MemoryNotifier(),
                         today=TODAY, mode="mock")
        counts = sync.push(store, first.started_at)
        store.set_state("supabase_pushed", "x", "x")
        local_orders = store.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        self.assertEqual(counts["orders"], local_orders)
        self.assertEqual(len(rest.tables["orders"]), local_orders)

        second = run_sync(cfg(), MockCoupangClient(anchor=TODAY), store, MemoryNotifier(),
                          today=TODAY, mode="mock")
        counts2 = sync.push(store, second.started_at)
        self.assertLess(counts2["orders"], local_orders, "두 번째부터는 최근 기간만 올린다")
        self.assertEqual(len(rest.tables["orders"]), local_orders, "같은 줄이 늘지 않는다")
        self.assertIn("sync_runs", rest.tables)

    def test_costs_entered_on_screen_come_down(self):
        store, rest = fresh_store(), FakeRest()
        sync = SupabaseSync(rest)
        store.set_cost("70010001", 7200, "2000-01-01", "now")
        sync.push_local_costs(store)
        # 휴대폰 화면에서 원가를 바꾸고 비용을 입력했다고 가정
        rest.tables["product_costs"][("70010001", "2026-11-01")] = {
            "vendor_item_id": "70010001", "unit_cost": 8000, "effective_from": "2026-11-01",
            "created_at": "2026-11-20T10:00:00+00:00"}
        rest.tables.setdefault("expenses", {})[(1,)] = {
            "id": 1, "expense_date": "2026-11-10", "category": "광고비", "amount": 50000,
            "memo": None, "created_at": "2026-11-10T10:00:00+00:00"}
        pulled = sync.pull_costs_and_expenses(store)
        self.assertEqual(pulled, {"product_costs": 2, "expenses": 1})
        self.assertEqual(store.cost_on("70010001", "2026-10-15"), 7200)
        self.assertEqual(store.cost_on("70010001", "2026-11-15"), 8000)
        total = store.conn.execute("SELECT SUM(amount) FROM expenses").fetchone()[0]
        self.assertEqual(total, 50000)

    def test_order_rows_from_an_interrupted_upload_are_retried(self):
        store, rest = fresh_store(), FakeRest()
        self.addCleanup(store.close)
        before = "2026-11-20T10:00:00.000001+09:00"
        missed = "2026-11-21T10:00:00.000001+09:00"
        current = "2026-11-23T10:00:00.000001+09:00"
        store.set_state("supabase_pushed", before, before)
        base = {"shipment_box_id": "rg:1", "vendor_item_id": "88", "order_id": "1", "product_name": "컵",
                "ordered_at": "2026-11-01T10:00:00+09:00", "status": "", "quantity": 2,
                "order_amount": 4000, "source": "rocket_growth_api"}
        with store.conn:
            store.upsert("orders", [{**base, "order_item_key": name, "updated_at": at} for name, at in (
                ("sent", before), ("missed", missed), ("current", current),
            )])
        sync = SupabaseSync(rest)
        self.assertEqual(sync.push(store, current)["orders"], 2)
        self.assertEqual(sync.push(store, current)["orders"], 2)
        self.assertEqual(set(rest.tables["orders"]), {("missed",), ("current",)})

    def test_failed_run_still_reports_status(self):
        from ledger.coupang_client import AuthError

        class Broken(MockCoupangClient):
            def list_ordersheets(self, *a, **k):
                raise AuthError("401")

        store, rest = fresh_store(), FakeRest()
        result = run_sync(cfg(), Broken(anchor=TODAY), store, MemoryNotifier(), today=TODAY, mode="mock")
        SupabaseSync(rest).push_runs(store)
        statuses = [r["status"] for r in rest.tables["sync_runs"].values()]
        self.assertEqual(result.status, "failed")
        self.assertIn("failed", statuses)


if __name__ == "__main__":
    unittest.main()
