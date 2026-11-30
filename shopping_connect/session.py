"""네이버 로그인 세션(naver.login_setup 이 만든 data/naver_state.json)을 requests 세션으로 바꾼다."""
from __future__ import annotations

import json
from pathlib import Path

import requests

from common.config import ConfigError, env, resolve_path

USER_AGENT = ("Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0 Safari/537.36")


def state_path() -> Path:
    return resolve_path(env("NAVER_STATE_PATH", "data/naver_state.json") or "data/naver_state.json")


def session_from_state(path: Path | None = None) -> requests.Session:
    path = path or state_path()
    if not path.exists():
        raise ConfigError(f"네이버 로그인 세션 파일이 없습니다: {path}\n"
                          "  → 먼저 파이 화면(VNC)에서 python -m naver.login_setup 으로 로그인해 두세요.")
    data = json.loads(path.read_text(encoding="utf-8"))
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    for c in data.get("cookies", []):
        domain = c.get("domain", "")
        if domain.endswith("naver.com"):
            s.cookies.set(c["name"], c["value"], domain=domain, path=c.get("path", "/"))
    if not any(c.name in ("NID_AUT", "NID_SES") for c in s.cookies):
        raise ConfigError("세션 파일에 네이버 로그인 쿠키가 없습니다. python -m naver.login_setup 으로 다시 로그인하세요.")
    return s
