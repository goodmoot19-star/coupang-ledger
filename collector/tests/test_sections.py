"""쿠팡 응답 일부가 예상과 달라도 주문은 살리고, 진단 파일을 남기는지."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.parse
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from ledger.alerts import MemoryNotifier
from ledger import fetch
from ledger.config import Config
from ledger.coupang_client import AuthError, CoupangClient, PermanentError
from ledger.mock_coupang import MockCoupangClient
from ledger.runner import run_sync
from ledger.status import evaluate
from ledger.store import Store
from ledger.timeutil import KST
from ledger.tools import support_report

TODAY = date(2026, 11, 20)


class OddRevenue(MockCoupangClient):
    """매출 응답의 필드 이름이 예상과 다른 경우. 구매자 정보가 섞여 있다."""

    def list_revenue_history(self, *args, **kwargs):
        return {"code": 200, "data": [{"ordId": "1", "recogDate": "2026-11-18", "receiverName": "홍길동"}],
                "hasNext": False, "nextToken": None}


class OddOrders(MockCoupangClient):
    def list_ordersheets(self, *args, **kwargs):
        return {"code": 200, "data": [{"orderId": 1, "shipmentBoxId": 2, "orderedAt": "2026-11-18T10:00:00",
                                       "orderItems": [{"itemId": 3, "ordererName": "김철수"}]}],
                "nextToken": None}


class WrongPathSettlements(MockCoupangClient):
    def list_settlement_histories(self, *args, **kwargs):
        raise PermanentError("HTTP 404: 없는 경로")


class AuthFailsLater(MockCoupangClient):
    def list_return_requests(self, *args, **kwargs):
        raise AuthError("HTTP 401")


class SettlementRequestsTest(unittest.TestCase):
    @patch("ledger.coupang_client.urllib.request.urlopen")
    def test_revenue_sends_empty_token_and_preserves_next_token(self, urlopen):
        urlopen.return_value.__enter__.return_value.read.return_value = b'{"code": 200}'
        client = CoupangClient("A001", "ak", "sk")
        client.list_revenue_history(TODAY, TODAY)
        client.list_revenue_history(TODAY, TODAY, "next=+")

        for call, token in zip(urlopen.call_args_list, ("", "next=+"), strict=True):
            query = urllib.parse.urlsplit(call.args[0].full_url).query
            self.assertEqual(urllib.parse.parse_qs(query, keep_blank_values=True)["token"], [token])

    def test_settlement_reads_lists_and_stops_at_last_recognition_month(self):
        client = MagicMock()
        oct_record = {"settlementDate": "2026-11-15"}
        nov_record = {"settlementDate": "2026-12-15"}
        client.list_settlement_histories.side_effect = [[oct_record], {"code": 200, "data": [nov_record]}]

        self.assertEqual(list(fetch.iter_settlements(client, date(2026, 10, 20), TODAY)),
                         [oct_record, nov_record])
        self.assertEqual([call.args[0] for call in client.list_settlement_histories.call_args_list],
                         ["2026-10", "2026-11"])


class SectionTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = Config(db_path=str(self.dir / "ledger.sqlite3"), mode="live",
                          vendor_id="A001", access_key="ak", secret_key="sk")
        self.store = Store(self.cfg.db_path)

    def tearDown(self):
        self.store.close()

    def run_with(self, client):
        return run_sync(self.cfg, client, self.store, MemoryNotifier(), today=TODAY, mode="live")

    def test_client_needs_no_unlock_flag(self):
        CoupangClient("A001", "ak", "sk")   # 예전에는 확인 전이라며 거부했다

    def test_odd_revenue_keeps_orders_and_writes_redacted_diagnostic(self):
        result = self.run_with(OddRevenue(anchor=TODAY))
        self.assertEqual(result.status, "success")
        self.assertGreater(result.counts["orders"], 0)
        self.assertEqual(result.counts["sales"], 0)
        self.assertEqual(self.store.get_state("section_problems"), "매출")
        saved = (self.dir / "diagnostics" / "sales.json").read_text(encoding="utf-8")
        self.assertIn("recogDate", saved)
        self.assertNotIn("홍길동", saved)

        status = evaluate(self.store, self.cfg, datetime(2026, 11, 20, 12, tzinfo=KST), today=TODAY)
        self.assertEqual(status.level, "yellow")
        self.assertIn("매출", status.detail)
        report = support_report(self.store, self.cfg, self.dir / "none.log")
        self.assertIn("못 가져온 부분: 매출", report)
        self.assertIn("recogDate", report)
        self.assertNotIn("홍길동", report)

    def test_fixed_section_clears_problem_and_old_diagnostic(self):
        self.run_with(OddRevenue(anchor=TODAY))
        self.run_with(MockCoupangClient(anchor=TODAY))
        self.assertEqual(self.store.get_state("section_problems"), "")
        self.assertFalse((self.dir / "diagnostics" / "sales.json").exists())

    def test_wrong_path_is_skipped_with_diagnostic(self):
        result = self.run_with(WrongPathSettlements(anchor=TODAY))
        self.assertEqual(result.status, "success")
        self.assertEqual(self.store.get_state("section_problems"), "지급")
        saved = json.loads((self.dir / "diagnostics" / "payouts.json").read_text(encoding="utf-8"))
        self.assertIn("404", saved["error"])

    def test_odd_orders_fail_the_run_in_plain_words(self):
        result = self.run_with(OddOrders(anchor=TODAY))
        self.assertEqual(result.status, "failed")
        self.assertIn("응답 형식", result.error)
        self.assertTrue((self.dir / "diagnostics" / "orders.json").exists())
        status = evaluate(self.store, self.cfg, datetime(2026, 11, 20, 12, tzinfo=KST), today=TODAY)
        self.assertEqual((status.level, status.title), ("red", "쿠팡 응답이 예상과 달라요"))

    def test_auth_error_anywhere_fails_the_whole_run(self):
        result = self.run_with(AuthFailsLater(anchor=TODAY))
        self.assertEqual(result.status, "failed")
        self.assertEqual(self.store.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
