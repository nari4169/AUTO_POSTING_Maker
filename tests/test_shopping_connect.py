import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from shopping_connect import fetch
from shopping_connect.client import APIError, AuthError, Product, ShoppingConnectClient
from shopping_connect.items import load_items, price_line, product_to_item, save_items
from shopping_connect.links import LinkBook
from shopping_connect.session import session_from_state

API_ITEM = {
    "id": 101, "productName": "무선 이어폰 A", "storeName": "좋은가게", "salePrice": 50000,
    "discountedSalePrice": 40000, "discountedRate": 20.0, "commissionRate": 5.0,
    "representativeProductImageUrl": "https://img.test/a.jpg", "productStatus": "SALE",
    "enabled": True, "storeStatus": "ACTIVE", "affiliateStorePenalty": False, "shortenUrl": None,
}


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body) if not isinstance(body, str) else body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_product_parsing_and_linkable():
    p = Product.from_api(API_ITEM)
    assert p.id == 101 and p.is_linkable and p.discounted_price == 40000
    bad = Product.from_api({**API_ITEM, "productStatus": "OUTOFSTOCK"})
    assert not bad.is_linkable


def test_client_search_sends_space_id_and_parses():
    s = FakeSession([Resp(200, {"data": [API_ITEM]})])
    c = ShoppingConnectClient(s, "999")
    got = c.search("이어폰", limit=500)
    method, url, kw = s.calls[0]
    assert method == "GET" and url.endswith("/search-by-query")
    assert kw["headers"]["x-space-id"] == "999" and kw["params"]["limit"] == 100
    assert [p.id for p in got] == [101]


def test_client_errors_and_retry():
    with pytest.raises(AuthError):
        ShoppingConnectClient(FakeSession([Resp(401, {})]), "1").search("x")
    with pytest.raises(APIError):
        ShoppingConnectClient(FakeSession([Resp(500, {"detail": "boom"})]), "1").search("x")
    with pytest.raises(APIError):
        ShoppingConnectClient(FakeSession([Resp(200, "<html>login</html>")]), "1").search("x")
    s = FakeSession([ConnectionError("x"), Resp(200, [API_ITEM])])
    assert len(ShoppingConnectClient(s, "1", sleep=lambda t: None).recommended(50000003, limit=99)) == 1
    assert s.calls[1][2]["params"]["limit"] == 10


def test_issue_link():
    s = FakeSession([Resp(200, {"url": "https://naver.me/abc"})])
    assert ShoppingConnectClient(s, "1").issue_link(101) == "https://naver.me/abc"
    assert s.calls[0][0] == "POST" and s.calls[0][2]["params"] == {"affiliateProductId": 101}


def test_product_to_item_and_save_load(tmp_path):
    p = Product.from_api(API_ITEM)
    assert price_line(p) == "판매가 50,000원 → 할인가 40,000원 (20% 할인)"
    d = product_to_item(p, "https://naver.me/abc", ["이어폰"], today=date(2026, 11, 30))
    assert d["id"] == "sc-101" and d["link"] and "2026-11-30" in d["text"]
    f = tmp_path / "sc.json"
    assert save_items([d], f) == (1, 0)
    assert save_items([{**d, "title": "바뀐 이름"}], f) == (0, 1)
    items = load_items(f)
    assert len(items) == 1 and items[0].title == "바뀐 이름" and items[0].link == "https://naver.me/abc"


def test_sources_switch(monkeypatch, tmp_path):
    from common.sources import get_items
    f = tmp_path / "sc.json"
    save_items([product_to_item(Product.from_api(API_ITEM), "https://naver.me/abc", ["t"])], f)
    monkeypatch.setenv("SOURCE_TYPE", "shopping_connect")
    monkeypatch.setenv("SHOPPING_CONNECT_FILE", str(f))
    assert [i.id for i in get_items()] == ["sc-101"]


def test_session_from_state(tmp_path):
    from common.config import ConfigError
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"cookies": [
        {"name": "NID_AUT", "value": "a", "domain": ".naver.com", "path": "/"},
        {"name": "other", "value": "b", "domain": ".example.com", "path": "/"}]}), encoding="utf-8")
    s = session_from_state(f)
    assert [c.name for c in s.cookies] == ["NID_AUT"]
    f.write_text(json.dumps({"cookies": []}), encoding="utf-8")
    with pytest.raises(ConfigError):
        session_from_state(f)


def test_save_with_links_reuses_and_limits(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHOPPING_CONNECT_FILE", str(tmp_path / "sc.json"))
    monkeypatch.setenv("SHOPPING_CONNECT_DAILY_ISSUE_LIMIT", "1")
    monkeypatch.setattr(fetch.time, "sleep", lambda s: None)
    issued = []

    class C:
        def issue_link(self, pid):
            issued.append(pid)
            return f"https://naver.me/{pid}"

    prods = [Product.from_api({**API_ITEM, "id": i}) for i in (1, 2, 3)]
    prods[2].link = "https://naver.me/already"
    assert fetch.save_with_links(C(), prods, 3, ["t"]) == 1     # 1번 발급 후 한도(1건) → 중단
    assert issued == [1]
    book = LinkBook(tmp_path / "shopping_connect_links.json")
    assert book.get(1) == "https://naver.me/1" and book.issued_today() == 1
    assert fetch.save_with_links(C(), prods[:1], 1, ["t"]) == 1  # 이미 받은 링크는 재발급 안 함
    assert issued == [1]
