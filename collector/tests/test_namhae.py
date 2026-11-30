import io
import json
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from ledger.alerts import MemoryNotifier
from ledger.config import Config, split_order_numbers
from ledger.jobs import collect_namhae, run_collection
from ledger.namhae_client import NamhaeAuthError, NamhaeClient, NamhaeError
from ledger.runner import RunResult
from ledger.store import Store
from ledger.supabase_sync import SupabaseError, SupabaseSync


ORDER = "26D000301"
OTHER = "26D000302"
PRIVATE = "private-recipient-data"


def response(order_no=ORDER, amount="12,300", payment_status="Y"):
    return {
        "result_code": "0000", "order_no": order_no, "state_nm": "입고완료",
        "payment_inf": [{"payment_mny": amount, "payment_yn": payment_status}],
        "cons_nm_kr": PRIVATE, "cons_addr": PRIVATE, "cons_zip": PRIVATE,
        "chat_inf": [{"chat_cont": PRIVATE}],
        "pro_inf": [
            {"pro_no": "5", "pro_code": "SKU-01", "pro_nm": "상품",
             "pro_state_nm": "입고완료", "shop_order_no": "SHOP-1", "trk_no": PRIVATE},
        ],
    }


def client_for(*bodies):
    opener = Mock()
    opener.open.side_effect = [io.BytesIO(json.dumps(body).encode()) for body in bodies]
    return NamhaeClient("sample-account", "sample-key", opener=opener), opener


class NamhaeClientTest(unittest.TestCase):
    def test_reads_documented_request_and_ignores_private_fields(self):
        client, opener = client_for(response())
        order = client.fetch_order(ORDER)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://www.namhaeunsong.net/Api/External/ApiRcv.asp")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "text/plain; charset=utf-8")
        self.assertEqual(json.loads(request.data), {
            "api_code": "EX_301", "mem_id": "sample-account", "mem_api_key": "sample-key", "order_no": ORDER,
        })
        self.assertEqual((order.shipping_amount, order.shipping_payment_status), (12300, "Y"))
        self.assertEqual(order.items, [{"pro_no": "5", "product_code": "SKU-01",
                                        "product_name": "상품", "product_status": "입고완료",
                                        "shop_order_no": "SHOP-1"}])
        self.assertNotIn(PRIVATE, repr(order))

    def test_unknown_amount_is_distinct_from_zero(self):
        waiting = response()
        waiting["payment_inf"] = []
        free = response(amount=0, payment_status="C")
        free["payment_inf"] = free["payment_inf"][0]
        client, _ = client_for(waiting, free)
        waiting_order = client.fetch_order(ORDER)
        self.assertIsNone(waiting_order.shipping_amount)
        self.assertIsNone(waiting_order.shipping_payment_status)
        self.assertEqual(client.fetch_order(ORDER).shipping_amount, 0)

    def test_errors_do_not_expose_vendor_message_or_request(self):
        client, opener = client_for({"result_code": "9997", "result_msg": PRIVATE},
                                    {"result_code": "9994"}, response(OTHER))
        with self.assertRaisesRegex(NamhaeAuthError, "API 키") as error:
            client.fetch_order(ORDER)
        self.assertNotIn(PRIVATE, str(error.exception))
        with self.assertRaisesRegex(NamhaeError, "찾지 못했어요"):
            client.fetch_order(ORDER)
        with self.assertRaisesRegex(NamhaeError, "요청과 다릅니다"):
            client.fetch_order(ORDER)

        opener.open.side_effect = HTTPError("https://example.test", 403, PRIVATE, None, None)
        with self.assertRaisesRegex(NamhaeAuthError, "연결을 거절") as error:
            client.fetch_order(ORDER)
        self.assertNotIn(PRIVATE, str(error.exception))

    def test_rejects_ambiguous_shipping_amount(self):
        ambiguous = response()
        ambiguous["payment_inf"] *= 2
        client, _ = client_for(ambiguous)
        with self.assertRaisesRegex(NamhaeError, "배송비 내역 형식"):
            client.fetch_order(ORDER)


class NamhaeCollectionTest(unittest.TestCase):
    def test_same_order_updates_local_and_remote_and_keeps_failures_independent(self):
        requested = split_order_numbers(f"{ORDER}\n{OTHER}, {ORDER}")
        self.assertEqual(requested, (ORDER, OTHER))
        cfg = Config(namhae_member_id="member", namhae_api_key="key", namhae_order_numbers=requested,
                     supabase_url="https://example.test", supabase_secret_key="testing")
        missing = {"result_code": "9994"}
        client, _ = client_for(missing, response(OTHER), missing, response(OTHER, "24,000"))
        rest = Mock()
        sync = SupabaseSync(rest)
        with closing(Store(":memory:")) as store, patch("ledger.jobs.NamhaeClient", return_value=client), \
                patch("ledger.jobs.supabase", return_value=sync):
            for _ in range(2):
                ok, message = collect_namhae(cfg, store)
                self.assertFalse(ok)
                self.assertIn("1/2건", message)
            orders = store.conn.execute("SELECT * FROM namhae_orders").fetchall()
            items = store.conn.execute("SELECT * FROM namhae_order_items").fetchall()
            self.assertEqual(len(orders), 1)
            self.assertEqual(len(items), 1)
            self.assertEqual((orders[0]["shipping_amount"], orders[0]["pending_upload"]), (24000, 0))
            calls = rest.call_args_list
            self.assertEqual([c.args[1] for c in calls], ["namhae_orders", "namhae_order_items"] * 2)
            self.assertEqual(calls[-1].args[2]["on_conflict"], "order_no,pro_no")
            self.assertNotIn(PRIVATE, repr(calls))
            self.assertNotIn("pending_upload", calls[-2].args[3][0])

    def test_server_failure_keeps_pending_for_retry_even_if_new_lookup_fails(self):
        cfg = Config(namhae_member_id="member", namhae_api_key="key", namhae_order_numbers=(ORDER,),
                     supabase_url="https://example.test", supabase_secret_key="testing")
        client, _ = client_for(response(), {"result_code": "9994"})
        rest = Mock(side_effect=[None, SupabaseError(PRIVATE), None, None])
        sync = SupabaseSync(rest)
        with closing(Store(":memory:")) as store, patch("ledger.jobs.NamhaeClient", return_value=client), \
                patch("ledger.jobs.supabase", return_value=sync):
            ok, message = collect_namhae(cfg, store)
            self.assertFalse(ok)
            self.assertNotIn(PRIVATE, message)
            self.assertEqual(store.conn.execute("SELECT pending_upload FROM namhae_orders").fetchone()[0], 1)
            ok, message = collect_namhae(cfg, store)
            self.assertFalse(ok)
            self.assertIn("서버에 1건", message)
            self.assertEqual(store.conn.execute("SELECT pending_upload FROM namhae_orders").fetchone()[0], 0)
            self.assertEqual(sync.push_namhae(store), 0)

    def test_scheduled_collection_skips_practice_mode_and_is_independent_of_coupang_result(self):
        with TemporaryDirectory() as folder:
            cfg = Config(db_path=str(Path(folder) / "ledger.sqlite3"),
                         namhae_member_id="member", namhae_api_key="key", namhae_order_numbers=(ORDER,))
            coupang_result = RunResult("test", "failed")
            with patch("ledger.jobs.run_sync", return_value=coupang_result), \
                    patch("ledger.jobs.write_snapshot"), \
                    patch("ledger.jobs.collect_namhae", return_value=(True, "수집했어요.")) as collect:
                run_collection(cfg, MemoryNotifier(), client=object(), mode="mock")
                collect.assert_not_called()
                self.assertIs(run_collection(replace(cfg, mode="live"), MemoryNotifier(),
                                              client=object(), mode="live"), coupang_result)
                collect.assert_called_once()
