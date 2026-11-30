"""브랜드커넥트 내부 API 호출 — 상품 검색·추천·단건 조회, 제휴 링크 발급.

  상품 검색   GET  {GW}/affiliate/query/affiliate-products/search-by-query?query=&limit=(최대 100)
  추천 상품   GET  {GW}/affiliate/query/affiliate-products/recommend-by-shopping-promotions?category1Id=&limit=(최대 10)
  상품 단건   GET  {GW}/affiliate/query/affiliate-products/{상품ID}
  링크 발급   POST {GW}/affiliate/command/affiliate-urls?affiliateProductId={상품ID}   본문 {}
              → {"url": "https://naver.me/xxxx", ...}
  모든 요청에 x-space-id(내 크리에이터 채널 ID) 헤더를 붙인다.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

GW_BASE = "https://gw-brandconnect.naver.com"
WEB_BASE = "https://brandconnect.naver.com"
RECOMMEND_MAX = 10
SEARCH_MAX = 100


class ShoppingConnectError(Exception):
    """쇼핑 커넥트 관련 오류의 공통 부모."""


class AuthError(ShoppingConnectError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"네이버 로그인이 풀렸거나 권한이 없습니다(HTTP {status}). "
                         "python -m naver.login_setup 으로 다시 로그인하고, SHOPPING_CONNECT_SPACE_ID 를 확인하세요.")


class APIError(ShoppingConnectError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"{message} (HTTP {status})")


@dataclass
class Product:
    id: int
    name: str
    store_name: str = ""
    sale_price: Optional[int] = None
    discounted_price: Optional[int] = None
    discount_rate: Optional[float] = None
    commission_rate: Optional[float] = None
    image_url: str = ""
    status: str = ""
    enabled: bool = False
    store_active: bool = False
    store_penalty: bool = False
    link: Optional[str] = None        # 이미 발급된 제휴 링크(있으면)

    @classmethod
    def from_api(cls, d: dict) -> "Product":
        return cls(
            id=int(d["id"]),
            name=str(d.get("productName") or "").strip(),
            store_name=str(d.get("storeName") or "").strip(),
            sale_price=d.get("salePrice"),
            discounted_price=d.get("discountedSalePrice"),
            discount_rate=d.get("discountedRate"),
            commission_rate=d.get("commissionRate"),
            image_url=str(d.get("representativeProductImageUrl") or ""),
            status=str(d.get("productStatus") or ""),
            enabled=bool(d.get("enabled", False)),
            store_active=(d.get("storeStatus") == "ACTIVE"),
            store_penalty=bool(d.get("affiliateStorePenalty", False)),
            link=d.get("shortenUrl") or None,
        )

    @property
    def is_linkable(self) -> bool:
        """판매 중이고 제휴 링크를 받을 수 있는 상품인가."""
        return self.enabled and self.status == "SALE" and self.store_active and not self.store_penalty


class ShoppingConnectClient:
    def __init__(self, session: Any, space_id: str, *, timeout: float = 30, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep):
        if not space_id:
            raise ValueError("space_id(크리에이터 채널 ID)가 필요합니다.")
        self.session = session
        self.space_id = str(space_id)
        self.timeout = timeout
        self.retries = max(1, retries)
        self.sleep = sleep

    def _headers(self) -> dict:
        return {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json",
            "x-space-id": self.space_id,
            "referer": f"{WEB_BASE}/{self.space_id}/affiliate/products",
        }

    def _request(self, method: str, path: str, **kw) -> Any:
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                r = self.session.request(method, GW_BASE + path, headers=self._headers(),
                                         timeout=self.timeout, **kw)
            except Exception as e:  # noqa: BLE001 - 네트워크 오류는 잠시 뒤 재시도
                last = e
                if attempt < self.retries:
                    self.sleep(2 * attempt)
                continue
            if r.status_code in (401, 403):
                raise AuthError(r.status_code)
            if r.status_code >= 400:
                try:
                    body = r.json()
                    detail = body.get("detail") or body.get("message")
                except Exception:  # noqa: BLE001
                    detail = (r.text or "")[:200]
                raise APIError(r.status_code, f"쇼핑 커넥트 요청 실패: {detail}")
            try:
                return r.json()
            except ValueError as e:
                raise APIError(r.status_code, "응답이 JSON 이 아닙니다(로그인 화면으로 돌려보내졌을 수 있음)") from e
        raise APIError(0, f"쇼핑 커넥트에 연결하지 못했습니다: {type(last).__name__}: {last}")

    @staticmethod
    def _products(data: Any) -> list[Product]:
        items = data.get("data") if isinstance(data, dict) else data
        return [Product.from_api(d) for d in (items or []) if isinstance(d, dict) and "id" in d]

    # ── 조회 ──
    def search(self, query: str, limit: int = 20) -> list[Product]:
        query = (query or "").strip()
        if not query:
            return []
        data = self._request("GET", "/affiliate/query/affiliate-products/search-by-query",
                             params={"query": query, "limit": max(1, min(int(limit), SEARCH_MAX))})
        return self._products(data)

    def recommended(self, category1_id: int, limit: int = RECOMMEND_MAX) -> list[Product]:
        data = self._request("GET", "/affiliate/query/affiliate-products/recommend-by-shopping-promotions",
                             params={"category1Id": int(category1_id),
                                     "limit": max(1, min(int(limit), RECOMMEND_MAX))})
        return self._products(data)

    def get_product(self, product_id: int) -> Product:
        return Product.from_api(self._request("GET", f"/affiliate/query/affiliate-products/{int(product_id)}"))

    # ── 링크 발급 ──
    def issue_link(self, product_id: int) -> str:
        data = self._request("POST", "/affiliate/command/affiliate-urls",
                             params={"affiliateProductId": int(product_id)}, data=json.dumps({}))
        url = data.get("url") if isinstance(data, dict) else None
        if not url:
            raise APIError(200, f"링크 발급 응답에 url 이 없습니다: {str(data)[:200]}")
        return url
