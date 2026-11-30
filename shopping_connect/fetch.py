"""쇼핑 커넥트 상품 목록 받기 — 실행 진입점.

    python -m shopping_connect.fetch --check
    python -m shopping_connect.fetch --query "무선 이어폰" --query "블루투스 스피커"
    python -m shopping_connect.fetch --category 50000003 --limit 10
    python -m shopping_connect.fetch --query "무선 이어폰" --save --count 5

--save 를 주지 않으면 화면에 목록만 보여 주고 아무것도 바꾸지 않습니다.
--save 를 주면 판매 중인 상품의 제휴 링크를 받아(이미 받은 링크는 다시 쓰고, 새 발급은 하루 한도까지)
글감 파일(SHOPPING_CONNECT_FILE, 기본 content/shopping_connect.json)에 합쳐 저장합니다.
"""
from __future__ import annotations

import argparse
import re
import sys
import time

from common.config import ConfigError, data_dir, env, env_int, require

from .client import Product, ShoppingConnectClient, ShoppingConnectError
from .items import product_to_item, products_file, save_items
from .links import LinkBook
from .session import session_from_state

CHECK_CATEGORY = 50000008   # 생활/건강 — 연결 확인용


def build_client() -> ShoppingConnectClient:
    space_id = require("SHOPPING_CONNECT_SPACE_ID")["SHOPPING_CONNECT_SPACE_ID"]
    return ShoppingConnectClient(session_from_state(), space_id)


def collect(client: ShoppingConnectClient, queries: list[str], categories: list[int], limit: int) -> list[Product]:
    seen: set[int] = set()
    out: list[Product] = []
    for q in queries:
        for p in client.search(q, limit=limit):
            if p.id not in seen:
                seen.add(p.id)
                out.append(p)
    for c in categories:
        for p in client.recommended(c, limit=limit):
            if p.id not in seen:
                seen.add(p.id)
                out.append(p)
    return out


def print_table(products: list[Product]) -> None:
    print(f"{'번호':>3}  {'가능':^4}  {'가격':>10}  {'할인':>5}  {'수수료':>5}  상품명 (스토어)")
    for n, p in enumerate(products, 1):
        price = p.discounted_price or p.sale_price
        price_s = f"{price:,}원" if price else "-"
        rate = f"{p.discount_rate:g}%" if p.discount_rate else "-"
        comm = f"{p.commission_rate:g}%" if p.commission_rate else "-"
        ok = "✓" if p.is_linkable else "✗"
        print(f"{n:>3}  {ok:^4}  {price_s:>10}  {rate:>5}  {comm:>5}  {p.name[:34]} ({p.store_name})")
    print(f"\n총 {len(products)}개, 링크를 받을 수 있는 상품(✓) {sum(p.is_linkable for p in products)}개")


def tags_for(args) -> list[str]:
    raw = args.tags or env("SHOPPING_CONNECT_HASHTAGS", "") or ""
    tags = [t.lstrip("#") for t in re.split(r"[,\s]+", raw) if t.strip("# ")]
    if not tags and args.query:
        tags = [re.sub(r"\s+", "", args.query[0])]
    return tags


def save_with_links(client: ShoppingConnectClient, products: list[Product], count: int, tags: list[str]) -> int:
    book = LinkBook(data_dir() / "shopping_connect_links.json")
    limit = env_int("SHOPPING_CONNECT_DAILY_ISSUE_LIMIT", 10)
    interval = float(env("SHOPPING_CONNECT_ISSUE_INTERVAL_SEC", "3") or 3)
    items: list[dict] = []
    issued_now = 0
    for p in [p for p in products if p.is_linkable][:count]:
        url = book.get(p.id) or p.link
        if not url:
            if book.issued_today() >= limit:
                print(f"[중단] 오늘 새 링크 발급 한도({limit}건)에 도달했습니다. 내일 다시 실행하세요.")
                break
            if issued_now:
                time.sleep(interval)       # 발급 요청 사이에 쉬어 간다
            url = client.issue_link(p.id)
            book.count_issue()
            issued_now += 1
            print(f"  + 링크 발급: {p.name[:30]} → {url}")
        else:
            print(f"  = 기존 링크 사용: {p.name[:30]} → {url}")
        book.put(p.id, url)
        items.append(product_to_item(p, url, tags))
    book.save()
    if not items:
        print("저장할 상품이 없습니다(판매 중인 상품이 없거나 발급 한도).")
        return 0
    added, updated = save_items(items)
    print(f"\n저장: {products_file()}  (새로 추가 {added}건, 정보 갱신 {updated}건, 오늘 새 발급 {issued_now}건)")
    return len(items)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="네이버 쇼핑 커넥트 상품 목록 받기")
    ap.add_argument("--check", action="store_true", help="로그인 세션과 채널 ID 가 맞는지 확인")
    ap.add_argument("--query", action="append", default=[], help="검색어(여러 번 지정 가능)")
    ap.add_argument("--category", action="append", type=int, default=[], help="추천 상품 1차 카테고리 ID")
    ap.add_argument("--limit", type=int, default=20, help="검색어·카테고리마다 가져올 상품 수")
    ap.add_argument("--save", action="store_true", help="제휴 링크를 받아 글감 파일에 저장")
    ap.add_argument("--count", type=int, default=None, help="저장할 최대 상품 수(기본 .env SHOPPING_CONNECT_SAVE_COUNT 또는 5)")
    ap.add_argument("--tags", default="", help="해시태그(쉼표 구분). 비우면 첫 검색어")
    args = ap.parse_args(argv)

    try:
        client = build_client()
        if args.check:
            got = client.recommended(CHECK_CATEGORY, limit=1)
            print(f"연결 정상: 채널 {client.space_id}, 추천 상품 응답 {len(got)}건")
            return 0
        if not args.query and not args.category:
            ap.error("--query 또는 --category 를 하나 이상 주세요.")
        products = collect(client, args.query, args.category, args.limit)
        print_table(products)
        if not args.save:
            print("(목록만 보여 줬습니다. 글감으로 저장하려면 --save 를 붙이세요.)")
            return 0
        count = args.count or env_int("SHOPPING_CONNECT_SAVE_COUNT", 5)
        save_with_links(client, products, count, tags_for(args))
        return 0
    except (ConfigError, ShoppingConnectError, ValueError) as e:
        print(f"[오류] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
