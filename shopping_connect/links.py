"""발급한 제휴 링크와 하루 발급 횟수를 기억하는 작은 JSON 파일(data/shopping_connect_links.json).

같은 상품의 링크를 다시 발급하지 않고, 하루에 새로 발급하는 수를 제한하기 위해 씁니다.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path


class LinkBook:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data: dict = {"links": {}, "issued": {}}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                self.data["links"].update(loaded.get("links", {}))
                self.data["issued"].update(loaded.get("issued", {}))
            except (ValueError, OSError):
                pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, product_id: int) -> str | None:
        return self.data["links"].get(str(product_id))

    def put(self, product_id: int, url: str) -> None:
        self.data["links"][str(product_id)] = url

    def issued_today(self, today: date | None = None) -> int:
        return int(self.data["issued"].get((today or date.today()).isoformat(), 0))

    def count_issue(self, today: date | None = None) -> None:
        key = (today or date.today()).isoformat()
        self.data["issued"][key] = int(self.data["issued"].get(key, 0)) + 1
