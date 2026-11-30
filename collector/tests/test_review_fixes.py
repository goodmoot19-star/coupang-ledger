"""코드 리뷰(지급 미래월, 부분 실패 재수집, 매출 기간, 환불 부호, 즉시취소)에서 나온 경우들."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

from ledger import fetch
from ledger.alerts import MemoryNotifier
from ledger.config import Config
from ledger.coupang_client import CoupangClient, PermanentError
from ledger.mock_coupang import MockCoupangClient
from ledger.normalize import sale_rows
from ledger.runner import run_sync
from ledger.store import Store

TODAY = date(2026, 11, 30)


def fresh_store() -> Store:
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    return Store(tmp.name)


_TMP = tempfile.mkdtemp()


def config() -> Config:
    # 진단 파일이 저장소 폴더가 아닌 임시 폴더에 생기게 db_path 를 임시 폴더로 둔다.
    return Config(refetch_days=14, initial_backfill_days=90, db_path=f"{_TMP}/ledger.sqlite3")


def count(store: Store, table: str) -> int:
    return store.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class RecordingMock(MockCoupangClient):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.months: list[str] = []
        self.revenue_ranges: list[tuple[date, date]] = []
        self.cancel_types: list[str] = []

    def list_settlement_histories(self, year_month):
        self.months.append(year_month)
        return super().list_settlement_histories(year_month)

    def list_revenue_history(self, day_from, day_to, token=""):
        self.revenue_ranges.append((day_from, day_to))
        return super().list_revenue_history(day_from, day_to, token)

    def list_return_requests(self, day_from, day_to, next_token=None, *, cancel_type="RETURN"):
        self.cancel_types.append(cancel_type)
        return super().list_return_requests(day_from, day_to, next_token, cancel_type=cancel_type)


class SalesFailOnce(RecordingMock):
    """예전 버전처럼 매출만 실패하는 PC."""
    broken = True

    def list_revenue_history(self, day_from, day_to, token=""):
        if SalesFailOnce.broken:
            raise PermanentError('400 요청 오류: {"code":400,"message":"token cannot be null"}')
        return super().list_revenue_history(day_from, day_to, token)


class PayoutMonthTest(unittest.TestCase):
    def test_never_asks_for_a_future_month_and_keeps_payouts(self):
        store = fresh_store()
        client = RecordingMock(anchor=TODAY)
        result = run_sync(config(), client, store, MemoryNotifier(), today=TODAY, mode="mock")
        self.assertEqual(result.status, "success")
        self.assertTrue(client.months)
        self.assertLessEqual(max(client.months), "2026-11")
        self.assertGreater(count(store, "payouts"), 0, "이미 받은 지급이 버려지면 안 된다")
        self.assertEqual(store.get_state("section_problems"), "")


class RevenueRangeTest(unittest.TestCase):
    def test_each_request_is_at_most_28_days(self):
        client = RecordingMock(anchor=TODAY)
        list(fetch.iter_revenue_history(client, date(2026, 6, 27), date(2026, 7, 27)))
        self.assertGreater(len(client.revenue_ranges), 1, "6/27~7/27 은 한 번에 물으면 쿠팡이 거절한다")
        for start, end in client.revenue_ranges:
            self.assertLessEqual((end - start).days + 1, 28)


class RefundSignTest(unittest.TestCase):
    def record(self, sale_type, amount, settle):
        return {"orderId": 1, "saleType": sale_type, "recognitionDate": "2026-11-10",
                "items": [{"vendorItemId": 7, "quantity": 1, "saleAmount": amount,
                           "serviceFee": 22, "serviceFeeVat": 2, "settlementAmount": settle}]}

    def test_positive_refund_from_coupang_example_is_subtracted(self):
        sale = sale_rows(self.record("SALE", 300, 276), "api", "t")[0]
        refund = sale_rows(self.record("REFUND", 300, 276), "api", "t")[0]
        self.assertEqual(sale["settlement_amount"] + refund["settlement_amount"], 0)
        self.assertEqual(sale["sale_amount"] + refund["sale_amount"], 0)
        self.assertEqual(refund["quantity"], -1)
        self.assertEqual(refund["service_fee"], -24)

    def test_negative_refund_stays_negative(self):
        refund = sale_rows(self.record("REFUND", -300, -276), "api", "t")[0]
        self.assertEqual(refund["settlement_amount"], -276)


class CancelTypeTest(unittest.TestCase):
    def test_immediate_cancels_are_asked_for_and_saved(self):
        store = fresh_store()
        client = RecordingMock(anchor=TODAY)
        run_sync(config(), client, store, MemoryNotifier(), today=TODAY, mode="mock")
        self.assertIn("CANCEL", client.cancel_types)
        self.assertIn("RETURN", client.cancel_types)
        types = {row[0] for row in store.conn.execute("SELECT DISTINCT claim_type FROM claims")}
        self.assertIn("CANCEL", types)

    def test_real_client_sends_cancel_type(self):
        seen = {}

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            raise SystemExit

        import urllib.request
        original = urllib.request.urlopen
        urllib.request.urlopen = fake_urlopen
        try:
            with self.assertRaises(SystemExit):
                CoupangClient("A0", "ak", "sk").list_return_requests(
                    date(2026, 11, 1), date(2026, 11, 2), cancel_type="CANCEL")
        finally:
            urllib.request.urlopen = original
        query = parse_qs(urlparse(seen["url"]).query)
        self.assertEqual(query["cancelType"], ["CANCEL"])


class PartialFailureBackfillTest(unittest.TestCase):
    def test_section_that_failed_is_refetched_from_the_start(self):
        store = fresh_store()
        SalesFailOnce.broken = True
        first = SalesFailOnce(anchor=TODAY)
        result = run_sync(config(), first, store, MemoryNotifier(), today=TODAY, mode="mock")
        self.assertEqual(result.status, "success")
        self.assertEqual(count(store, "sales"), 0)

        SalesFailOnce.broken = False   # 고친 버전으로 다음 날 다시 실행
        tomorrow = TODAY + timedelta(days=1)
        second = SalesFailOnce(anchor=tomorrow)
        run_sync(config(), second, store, MemoryNotifier(), today=tomorrow, mode="mock")
        earliest = min(start for start, _ in second.revenue_ranges)
        self.assertEqual(earliest, tomorrow - timedelta(days=90),
                         "한 번도 성공 못 한 매출은 처음처럼 90일을 다시 가져와야 한다")
        self.assertGreater(count(store, "sales"), 0)

        third = RecordingMock(anchor=tomorrow)
        run_sync(config(), third, store, MemoryNotifier(), today=tomorrow, mode="mock")
        earliest = min(start for start, _ in third.revenue_ranges)
        self.assertEqual(earliest, tomorrow - timedelta(days=14), "성공한 뒤로는 최근 14일만")


if __name__ == "__main__":
    unittest.main()
