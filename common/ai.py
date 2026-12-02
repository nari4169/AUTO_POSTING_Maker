"""AI 문구 생성 — Gemini → Groq → (둘 다 안 되면) None.

None 이 돌아오면 호출한 쪽에서 템플릿 문구로 대체합니다. 즉 AI 가 실패해도 자동화는 멈추지 않습니다.

주의할 점(실제 운영에서 겪은 문제):
  * 토큰 한도에 걸려 문장이 중간에서 끊긴 응답을 그대로 게시하면 "고춧가" 같은 글이 올라갑니다.
    → finish_reason 이 MAX_TOKENS / length 면 "실패"로 취급하고 다음 서비스로 넘어갑니다.
  * 생각(thinking) 기능이 있는 모델은 답변 전에 토큰을 쓰므로 max_tokens 를 넉넉히(2048) 잡습니다.
"""
from __future__ import annotations

import itertools
import os
import re

from .config import env, env_bool

MAX_TOKENS = 2048
_groq_rotation = itertools.count()


def _clean(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", text).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'“”":
        text = text[1:-1].strip()
    return text


def _gemini(prompt: str, system: str | None) -> str | None:
    key = env("GEMINI_API_KEY")
    if not key or key.startswith("your-"):
        return None
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    resp = client.models.generate_content(
        model=env("GEMINI_MODEL", "gemini-flash-latest"),
        contents=prompt,
        config=types.GenerateContentConfig(
            max_output_tokens=MAX_TOKENS, temperature=0.8, system_instruction=system
        ),
    )
    cands = getattr(resp, "candidates", None) or []
    if cands and "MAX_TOKENS" in str(getattr(cands[0], "finish_reason", "")):
        raise RuntimeError("Gemini 응답이 토큰 한도로 잘림")
    return _clean(resp.text or "")


def _groq_keys() -> list[str]:
    keys = []
    for name in sorted(k for k in os.environ if k == "GROQ_API_KEY" or re.fullmatch(r"GROQ_API_KEY_\d+", k)):
        v = env(name)
        if v and not v.startswith("your-"):
            keys.append(v)
    return keys


def _groq(prompt: str, system: str | None) -> str | None:
    keys = _groq_keys()
    if not keys:
        return None
    from openai import OpenAI

    start = next(_groq_rotation)
    last_error: Exception | None = None
    for i in range(len(keys)):  # 한 키가 실패하면 나머지 키를 한 번씩 시도
        key = keys[(start + i) % len(keys)]
        try:
            client = OpenAI(api_key=key, base_url=env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"))
            messages = ([{"role": "system", "content": system}] if system else []) + [
                {"role": "user", "content": prompt}
            ]
            resp = client.chat.completions.create(
                model=env("GROQ_MODEL", "openai/gpt-oss-120b"),
                messages=messages,
                max_tokens=MAX_TOKENS,
                temperature=0.8,
            )
            choice = resp.choices[0]
            if choice.finish_reason == "length":
                raise RuntimeError("Groq 응답이 토큰 한도로 잘림")
            text = _clean(choice.message.content or "")
            if text:
                return text
            raise RuntimeError("Groq 빈 응답")
        except Exception as e:  # noqa: BLE001 - 다음 키로 넘어가기 위해 폭넓게 처리
            last_error = e
    if last_error:
        raise last_error
    return None


def generate_text(prompt: str, *, max_chars: int | None = None, system: str | None = None) -> str | None:
    """프롬프트로 글을 생성. 실패하면 None(호출한 쪽이 템플릿으로 대체)."""
    if not env_bool("AI_ENABLED", True):
        return None
    for name, fn in (("gemini", _gemini), ("groq", _groq)):
        try:
            text = fn(prompt, system)
        except Exception as e:  # noqa: BLE001
            print(f"[ai] {name} 실패 → 다음 단계: {type(e).__name__}: {str(e)[:120]}")
            continue
        if not text:
            continue
        if max_chars and len(text) > max_chars:
            print(f"[ai] {name} 결과가 너무 김({len(text)}>{max_chars}) → 다음 단계")
            continue
        return text
    return None


# ── 제휴(상품) 글 안전장치 ─────────────────────────────────────────────────────
# AI 는 상품 정보에 없는 후기·보증·재고 같은 내용을 그럴듯하게 지어내곤 합니다. 제휴 글에서는 허위·과장 광고가 되므로
# ① 프롬프트로 "주어진 정보만 쓰라"고 요구하고 ② 그래도 위험한 표현이 새로 들어갔으면 AI 글을 버리고 원래 정보를 씁니다.
FACT_RULES = (
    "【중요】 아래 '참고 내용'에 있는 사실만 사용한다. 사용 후기·체험담, 보증·A/S·교환·환불 조건, 재고·한정 수량·품절 임박, "
    "성능 수치·인증·순위, 가격이나 할인 정보를 지어내지 않는다. 직접 써 본 것처럼 쓰지 않는다. "
    "모르는 내용은 쓰지 말고, 참고 내용에 있는 가격·할인은 그대로만 옮긴다."
)

RISKY_TERMS = ("후기", "체험", "무상", "A/S", "AS ", "보증", "교환", "반품", "환불", "한정 수량", "한정수량",
               "재고", "소진", "품절", "최저가", "인증", "임상", "효능", "1위", "베스트셀러", "써 보", "사용해 보", "써보")


def unsupported_claims(text: str, source: str) -> list[str]:
    """AI 글에 들어 있지만 원래 정보(source)에는 없는 위험 표현 목록."""
    source = source or ""
    return [t for t in RISKY_TERMS if t in (text or "") and t not in source]
