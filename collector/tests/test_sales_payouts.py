from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

from ledger import fetch
from ledger.coupang_client import CoupangClient


class FakeClient:
    def __init__(self):
        self.calls = []

    def list_revenue_history(self, start, end, token):
        self.calls.append((start, end, token))
        return {"code": 200, "data": [{"orderId": 1}], "hasNext": False}

    def list_settlement_histories(self, month):
        return [{"settlementType": "WEEKLY", "settlementDate": "2026-11-20"}]


def test_revenue_first_page_sends_empty_token_and_stops_yesterday():
    client = FakeClient()
    today = date.today()
    rows = list(fetch.iter_revenue_history(client, today - timedelta(days=3), today))
    assert rows == [{"orderId": 1}]
    assert client.calls[0][2] == ""
    assert client.calls[-1][1] == today - timedelta(days=1)


def test_revenue_skips_when_window_is_only_today():
    client = FakeClient()
    assert list(fetch.iter_revenue_history(client, date.today(), date.today())) == []


def test_settlements_accept_list_response():
    rows = list(fetch.iter_settlements(FakeClient(), date(2026, 11, 1), date(2026, 11, 2)))
    assert rows and rows[0]["settlementType"] == "WEEKLY"


def test_empty_token_is_kept_in_query(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        raise SystemExit

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = CoupangClient("A0", "ak", "sk")
    try:
        client.list_revenue_history(date(2026, 11, 1), date(2026, 11, 2))
    except SystemExit:
        pass
    query = parse_qs(urlparse(seen["url"]).query, keep_blank_values=True)
    assert query["token"] == [""]
