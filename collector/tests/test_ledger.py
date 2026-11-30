"""장부 수집기 테스트. 표준 라이브러리만 쓴다.

실행(collector 폴더에서): python -m pytest -q tests
"""

from __future__ import annotations

import hashlib
import hmac
import random
import re
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

from ledger.alerts import MemoryNotifier
from ledger.config import Config
from ledger.coupang_client import (AuthError, PermanentError, RateLimitedError,
                                   TransientError, build_authorization,
                                   call_with_retry, classify_http_error)
from ledger.diagnose import redact
from ledger.mock_coupang import MockCoupangClient
from ledger.report import build_summary
from ledger.runner import ip_warning, key_expiry_warning, run_sync
from ledger.store import Store

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 11, 23)
PII_COLUMN = re.compile(r"(name|phone|addr|post|zip|email|receiver|orderer|requester)", re.I)
ALLOWED_NAME_COLUMNS = {"product_name"}


def fresh_store() -> Store:
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    return Store(tmp.name)


def config(**overrides) -> Config:
    return Config(**{"refetch_days": 14, "initial_backfill_days": 90, **overrides})


def table_counts(store: Store) -> dict[str, int]:
    return {t: store.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("orders", "claims", "sales", "payouts")}


class IdempotencyTest(unittest.TestCase):
    def test_same_day_runs_do_not_change_totals(self):
        store = fresh_store()
        client = MockCoupangClient(anchor=TODAY)
        results = []
        for _ in range(5):
            result = run_sync(config(), client, store, MemoryNotifier(), today=TODAY, mode="mock")
            self.assertEqual(result.status, "success")
            summary = build_summary(store, "2026-11", TODAY)
            results.append((table_counts(store), summary.order_net, summary.settlement))
        self.assertEqual(len(set(map(repr, results))), 1, "5번 수집해도 줄 수와 합계가 같아야 한다")

    def test_catch_up_after_pc_was_off(self):
        """PC를 며칠 끈 뒤 켜도 최근 기간을 다시 가져와 주문 상태가 따라잡는다."""
        store = fresh_store()
        run_sync(config(), MockCoupangClient(anchor=date(2026, 11, 18)), store,
                 MemoryNotifier(), today=date(2026, 11, 18), mode="mock")
        before = store.conn.execute(
            "SELECT status FROM orders WHERE ordered_at LIKE '2026-11-18%' LIMIT 1").fetchone()[0]
        self.assertEqual(before, "ACCEPT")
        run_sync(config(), MockCoupangClient(anchor=TODAY), store,
                 MemoryNotifier(), today=TODAY, mode="mock")
        after = store.conn.execute(
            "SELECT status FROM orders WHERE ordered_at LIKE '2026-11-18%' LIMIT 1").fetchone()[0]
        self.assertEqual(after, "FINAL_DELIVERY")


class PrivacyTest(unittest.TestCase):
    def test_schema_has_no_buyer_columns(self):
        store = fresh_store()
        tables = [r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in tables:
            for col in store.conn.execute(f"PRAGMA table_info({table})"):
                name = col[1]
                if name in ALLOWED_NAME_COLUMNS:
                    continue
                self.assertIsNone(PII_COLUMN.search(name), f"{table}.{name} 는 개인정보 칸처럼 보인다")

    def test_supabase_schema_has_no_buyer_columns(self):
        sql = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
        for line in sql.splitlines():
            match = re.match(r"\s+([a-z_]+)\s+(text|bigint|integer|date|timestamptz|jsonb)", line)
            if match and match.group(1) not in ALLOWED_NAME_COLUMNS:
                self.assertIsNone(PII_COLUMN.search(match.group(1)), line)

    def test_buyer_values_never_stored(self):
        store = fresh_store()
        run_sync(config(), MockCoupangClient(anchor=TODAY), store, MemoryNotifier(),
                 today=TODAY, mode="mock")
        dump = "\n".join(store.conn.iterdump())
        for leaked in ("테스트구매자", "테스트수취인", "0502-", "서울시 어딘가", "buyer@example.com"):
            self.assertNotIn(leaked, dump)

    def test_diagnose_redacts_buyer_fields(self):
        sample = {"orderer": {"name": "홍길동"}, "receiver": {"addr1": "x"},
                  "requesterPhoneNumber": "010", "orderItems": [{"vendorItemName": "시계"}]}
        cleaned = redact(sample)
        self.assertEqual(cleaned["orderer"], "<삭제됨>")
        self.assertEqual(cleaned["receiver"], "<삭제됨>")
        self.assertEqual(cleaned["requesterPhoneNumber"], "<삭제됨>")
        self.assertEqual(cleaned["orderItems"][0]["vendorItemName"], "시계")


class SignatureTest(unittest.TestCase):
    def test_cea_header(self):
        moment = datetime(2026, 11, 23, 1, 2, 3, tzinfo=timezone.utc)
        header = build_authorization("GET", "/v2/path", "a=1&b=2", "AK", "SK", now=moment)
        expected_sig = hmac.new(b"SK", b"261123T010203ZGET/v2/patha=1&b=2", hashlib.sha256).hexdigest()
        self.assertEqual(header, "CEA algorithm=HmacSHA256, access-key=AK, "
                                 f"signed-date=261123T010203Z, signature={expected_sig}")


class RetryTest(unittest.TestCase):
    def test_transient_backs_off_then_succeeds(self):
        calls, sleeps = [], []

        def flaky():
            calls.append(1)
            if len(calls) < 5:
                raise TransientError("500")
            return {"ok": True}

        result = call_with_retry(flaky, sleep=sleeps.append, rng=random.Random(1))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(calls), 5)
        for got, base in zip(sleeps, (1, 2, 4, 8)):
            self.assertTrue(base <= got <= base * 1.25, (got, base))

    def test_rate_limit_respects_retry_after(self):
        sleeps, calls = [], []

        def limited():
            calls.append(1)
            if len(calls) == 1:
                raise RateLimitedError("429", retry_after=7)
            return {}

        call_with_retry(limited, sleep=sleeps.append)
        self.assertEqual(sleeps, [7])

    def test_auth_and_bad_request_are_not_retried(self):
        for error in (AuthError("401"), PermanentError("400")):
            calls = []

            def fail():
                calls.append(1)
                raise error

            with self.assertRaises(type(error)):
                call_with_retry(fail, sleep=lambda _: None)
            self.assertEqual(len(calls), 1)

    def test_classify(self):
        self.assertIsInstance(classify_http_error(500, "", None), TransientError)
        self.assertIsInstance(classify_http_error(401, "", None), AuthError)
        self.assertIsInstance(classify_http_error(400, "", None), PermanentError)
        limited = classify_http_error(429, "", "7")
        self.assertIsInstance(limited, RateLimitedError)
        self.assertEqual(limited.retry_after, 7.0)


class RunSafetyTest(unittest.TestCase):
    def test_unfinished_previous_run_is_reported(self):
        store = fresh_store()
        store.start_run("old", "mock", "2026-11-22T03:00:00+09:00", "2026-11-08", "2026-11-22")
        notifier = MemoryNotifier()
        run_sync(config(), MockCoupangClient(anchor=TODAY), store, notifier, today=TODAY, mode="mock")
        status = store.conn.execute("SELECT status FROM sync_runs WHERE run_id='old'").fetchone()[0]
        self.assertEqual(status, "interrupted")
        self.assertTrue(any("중간에 멈췄" in m for m in notifier.sent))

    def test_failure_rolls_back_and_alerts(self):
        class BrokenClient(MockCoupangClient):
            def list_revenue_history(self, *args, **kwargs):
                raise AuthError("401 키 만료")

        store = fresh_store()
        notifier = MemoryNotifier()
        result = run_sync(config(), BrokenClient(anchor=TODAY), store, notifier, today=TODAY, mode="mock")
        self.assertEqual(result.status, "failed")
        self.assertEqual(table_counts(store)["orders"], 0, "실패한 실행의 쓰기는 남지 않아야 한다")
        self.assertTrue(any("인증 실패" in m for m in notifier.sent))

    def test_success_sends_no_alert(self):
        notifier = MemoryNotifier()
        run_sync(config(), MockCoupangClient(anchor=TODAY), fresh_store(), notifier,
                 today=TODAY, mode="mock")
        self.assertEqual(notifier.sent, [])

    def test_key_expiry_warning(self):
        self.assertIsNone(key_expiry_warning(date(2026, 9, 1), TODAY))
        self.assertIn("만료됩니다", key_expiry_warning(date(2026, 6, 1), TODAY))
        self.assertIn("만료됐습니다", key_expiry_warning(date(2026, 1, 1), TODAY))

    def test_ip_warning(self):
        self.assertIsNone(ip_warning("1.2.3.4, 5.6.7.8", "5.6.7.8"))
        self.assertIn("바뀌었습니다", ip_warning("1.2.3.4", "9.9.9.9"))
        self.assertIsNone(ip_warning("", "9.9.9.9"))


class ProfitTest(unittest.TestCase):
    def test_missing_cost_excluded_and_cost_history_respected(self):
        store = fresh_store()
        run_sync(config(), MockCoupangClient(anchor=TODAY), store, MemoryNotifier(),
                 today=TODAY, mode="mock")
        before = build_summary(store, "2026-11", TODAY)
        self.assertTrue(before.missing_cost)
        self.assertEqual(before.profit, sum(
            r["settlement_amount"] for r in store.conn.execute(
                "SELECT settlement_amount FROM sales WHERE vendor_item_id='DELIVERY' "
                "AND recognition_date LIKE '2026-11%'")))

        for vid, cost in MockCoupangClient.demo_costs().items():
            store.set_cost(vid, cost, "2000-01-01", "now")
        october = build_summary(store, "2026-10", TODAY).profit
        store.set_cost("70010001", 99999, "2026-11-01", "now")   # 11월부터 매입가 인상
        self.assertEqual(build_summary(store, "2026-10", TODAY).profit, october,
                         "원가를 바꿔도 지난달 이익은 그대로여야 한다")


if __name__ == "__main__":
    unittest.main()
