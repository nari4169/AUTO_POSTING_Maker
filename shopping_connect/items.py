"""쇼핑 커넥트 상품 → autopost 글감(posts.json 과 같은 모양)으로 바꾸고, 파일로 저장·읽기."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from common.config import ConfigError, env, resolve_path
from common.sources import Item

from .client import Product


def products_file() -> Path:
    return resolve_path(env("SHOPPING_CONNECT_FILE", "content/shopping_connect.json") or "content/shopping_connect.json")


def _num(v) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


def price_line(p: Product) -> str:
    sale, disc = p.sale_price, p.discounted_price
    if sale and disc and disc < sale:
        rate = f" ({_num(p.discount_rate)}% 할인)" if p.discount_rate else ""
        return f"판매가 {sale:,}원 → 할인가 {disc:,}원{rate}"
    price = disc or sale
    return f"판매가 {price:,}원" if price else ""


def product_to_item(p: Product, link: str, hashtags: list[str], today: date | None = None) -> dict:
    """글감 한 건(dict). id 는 상품 번호로 정해서 같은 상품이 두 번 올라가지 않게 한다."""
    today = today or date.today()
    lines = [p.name]
    if p.store_name:
        lines.append(f"{p.store_name}에서 판매하는 상품이에요.")
    pl = price_line(p)
    if pl:
        lines.append(pl)
        lines.append(f"(가격은 {today:%Y-%m-%d} 확인 기준이며 바뀔 수 있어요.)")
    return {
        "id": f"sc-{p.id}",
        "title": p.name[:60],
        "text": "\n".join(lines),
        "link": link,
        "image_url": p.image_url,
        "hashtags": hashtags,
    }


def save_items(new_items: list[dict], path: Path | None = None) -> tuple[int, int]:
    """기존 파일에 합친다. 같은 id 는 새 정보(가격 등)로 바꾼다. (추가 수, 갱신 수)"""
    path = path or products_file()
    old: list[dict] = []
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            old = []
    index = {d.get("id"): i for i, d in enumerate(old)}
    added = updated = 0
    for d in new_items:
        if d["id"] in index:
            old[index[d["id"]]] = d
            updated += 1
        else:
            index[d["id"]] = len(old)
            old.append(d)
            added += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
    return added, updated


def load_items(path: Path | None = None) -> list[Item]:
    """SOURCE_TYPE=shopping_connect 일 때 common.sources 가 부르는 함수."""
    path = path or products_file()
    if not path.exists():
        raise ConfigError(f"쇼핑 커넥트 글감 파일이 없습니다: {path}\n"
                          "  → 먼저 python -m shopping_connect.fetch --query \"검색어\" --save 로 상품을 받아 두세요.")
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Item.from_dict(d) for d in data if d.get("link")]
