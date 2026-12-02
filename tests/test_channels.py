import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from common.sources import Item
from naver.compose import build_post as build_blog
from reels.make_video import build_srt, narration_from_text, split_chunks, srt_time
from threads.client import ThreadsClient, ThreadsError
from threads.content import MAX_POST_LENGTH, build_post
from threads.oauth_helper import extract_code


# ── Threads 문구 ─────────────────────────────────────────────
def test_threads_body_within_limit_and_keeps_tail():
    item = Item(id="1", title="제목", text="가" * 900, link="https://x.test/p", hashtags=["태그", "둘째"])
    c = build_post(item, use_ai=False)
    assert len(c.body) <= MAX_POST_LENGTH
    assert c.body.endswith("#태그")           # 첫 해시태그만, 꼬리는 보존
    assert "https://x.test" not in c.body     # 링크는 본문이 아니라 댓글
    assert "https://x.test/p" in c.reply and "수수료" in c.reply  # 댓글에 링크 + 대가성 문구


def test_threads_emoji_counts_as_utf8_bytes():
    from threads.content import weighted_len
    assert weighted_len("가나다") == 3
    assert weighted_len("👇") == 4
    item = Item(id="3", title="t", text="😀" * 200, link="https://x.test/p")  # 200 이모지 = 800
    c = build_post(item, use_ai=False)
    assert weighted_len(c.body) <= MAX_POST_LENGTH


def test_threads_no_link_no_reply():
    c = build_post(Item(id="2", title="t", text="안녕"), use_ai=False)
    assert c.reply == "" and c.body == "안녕"


# ── Threads 클라이언트(가짜 세션) ────────────────────────────
class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers, self.text = status, body, headers or {}, str(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _next(self, method, url, **kw):
        self.calls.append((method, url, kw))
        return self.responses.pop(0)

    def get(self, url, **kw):
        return self._next("GET", url, **kw)

    def post(self, url, **kw):
        return self._next("POST", url, **kw)


def test_threads_post_text_two_steps(monkeypatch):
    s = FakeSession([FakeResp(200, {"id": "c1"}), FakeResp(200, {"id": "m1"})])
    client = ThreadsClient("u1", "tok", session=s)
    assert client.post("hello") == "m1"
    assert s.calls[0][1].endswith("/u1/threads") and s.calls[1][1].endswith("/u1/threads_publish")
    assert s.calls[1][2]["data"]["creation_id"] == "c1"


def test_threads_token_error_not_retried():
    s = FakeSession([FakeResp(400, {"error": {"code": 190, "message": "expired"}})])
    client = ThreadsClient("u1", "tok", session=s)
    with pytest.raises(ThreadsError):
        client.create_container("x")
    assert len(s.calls) == 1


def test_threads_rate_limit_retried(monkeypatch):
    monkeypatch.setattr("threads.client.time.sleep", lambda *_: None)
    s = FakeSession([FakeResp(429, {"error": {"code": 4, "message": "rate"}}), FakeResp(200, {"id": "c1"})])
    assert ThreadsClient("u1", "tok", session=s).create_container("x") == "c1"
    assert len(s.calls) == 2


def test_extract_code():
    assert extract_code("https://e.com/cb?code=AQBxyz#_") == "AQBxyz"
    assert extract_code("AQBxyz") == "AQBxyz"


# ── Reels 자막 ───────────────────────────────────────────────
def test_narration_strips_urls_and_tags():
    assert narration_from_text("안녕하세요 https://a.b/c 반가워요 #태그") == "안녕하세요 반가워요"


def test_srt_timing_covers_duration():
    chunks = split_chunks("하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉 열", 6)
    srt = build_srt(chunks, 10.0)
    assert srt.startswith("1\n00:00:00,000 -->")
    assert "00:00:10,000" in srt.splitlines()[-3] or "00:00:10,000" in srt


def test_srt_time_format():
    assert srt_time(3661.5) == "01:01:01,500"


# ── 네이버 글 ────────────────────────────────────────────────
def test_blog_post_adds_disclosure_with_link():
    p = build_blog(Item(id="1", title="제목", text="본문 " * 100, link="https://x.test", hashtags=["a", "b"]), use_ai=False)
    assert p.title == "제목" and "https://x.test" in p.body and "수수료" in p.body and "#a #b" in p.body


# ── 릴스 영상 호스팅 ─────────────────────────────────────────
def test_hosting_command_mode(monkeypatch, tmp_path):
    from reels import hosting
    calls = []

    class P:
        returncode, stdout, stderr = 0, "uploading...\nhttps://cdn.test/v/abc.mp4\n", ""

    def fake_run(args, **kw):
        calls.append(args)
        return P()

    monkeypatch.setenv("REELS_UPLOAD_COMMAND", "upload.sh {file}")
    monkeypatch.setenv("REELS_DELETE_COMMAND", "delete.sh {url}")
    monkeypatch.setattr(hosting.subprocess, "run", fake_run)
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    h = hosting.host_video(f, "command")
    assert h.url == "https://cdn.test/v/abc.mp4" and calls[0][0] == "upload.sh" and calls[0][1] == str(f)
    h.cleanup()
    assert calls[1] == ["delete.sh", "https://cdn.test/v/abc.mp4"]


def test_hosting_command_must_print_url(monkeypatch, tmp_path):
    from reels import hosting

    class P:
        returncode, stdout, stderr = 0, "done\n", ""

    monkeypatch.setenv("REELS_UPLOAD_COMMAND", "upload.sh {file}")
    monkeypatch.setattr(hosting.subprocess, "run", lambda *a, **k: P())
    with pytest.raises(hosting.HostingError):
        hosting.host_video(tmp_path / "a.mp4", "command")


def test_hosting_firebase_signed_url_and_cleanup(monkeypatch, tmp_path):
    import sys
    import types
    from reels import hosting

    events = []

    class Blob:
        def __init__(self, name):
            self.name = name
        def upload_from_filename(self, path, content_type=None):
            events.append(("upload", self.name, content_type))
        def generate_signed_url(self, **kw):
            events.append(("sign", kw["version"], kw["method"], kw["expiration"].total_seconds()))
            return "https://storage.test/signed?x=1"
        def delete(self):
            events.append(("delete", self.name))

    class Bucket:
        def blob(self, name):
            return Blob(name)

    class Client:
        @classmethod
        def from_service_account_json(cls, path):
            events.append(("auth", path))
            return cls()
        def bucket(self, name):
            events.append(("bucket", name))
            return Bucket()

    google = types.ModuleType("google")
    cloud = types.ModuleType("google.cloud")
    storage = types.ModuleType("google.cloud.storage")
    storage.Client = Client
    cloud.storage = storage
    google.cloud = cloud
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.storage", storage)

    key = tmp_path / "k.json"
    key.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("FIREBASE_CREDENTIALS", str(key))
    monkeypatch.setenv("FIREBASE_STORAGE_BUCKET", "p.firebasestorage.app")
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    h = hosting.host_video(f, "firebase")
    assert h.url == "https://storage.test/signed?x=1"
    assert ("bucket", "p.firebasestorage.app") in events
    assert ("sign", "v4", "GET", 3600.0) in events
    up = [e for e in events if e[0] == "upload"][0]
    assert up[1].startswith("reels/") and up[1].endswith("-a.mp4") and up[2] == "video/mp4"
    h.cleanup()
    assert events[-1][0] == "delete" and events[-1][1] == up[1]


def test_hosting_firebase_requires_settings(monkeypatch):
    from common.config import ConfigError
    from reels import hosting
    monkeypatch.delenv("FIREBASE_CREDENTIALS", raising=False)
    monkeypatch.delenv("FIREBASE_STORAGE_BUCKET", raising=False)
    with pytest.raises(ConfigError):
        hosting.host_video(__import__("pathlib").Path("a.mp4"), "firebase")


def test_upload_mode_validation(monkeypatch):
    from common.config import ConfigError
    from reels import hosting
    monkeypatch.setenv("REELS_UPLOAD_MODE", "ftp")
    with pytest.raises(ConfigError):
        hosting.upload_mode()
    monkeypatch.delenv("REELS_UPLOAD_MODE")
    assert hosting.upload_mode() == "firebase"


# ── 새 채널 예제(텔레그램) ───────────────────────────────────
def test_telegram_example_flow(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setenv("CONTENT_FILE", str(tmp_path / "posts.json"))
    (tmp_path / "posts.json").write_text('[{"id":"a1","title":"제목","text":"본문"}]', encoding="utf-8")
    from examples import telegram_post as tp

    sent = []

    class R:
        text = ""
        def json(self):
            return {"ok": True, "result": {"message_id": 77}}

    monkeypatch.setattr(tp.requests, "post", lambda url, **kw: sent.append((url, kw)) or R())
    assert tp.main(["--count", "1"]) == 0
    assert tp.main(["--count", "1"]) == 0          # 두 번째는 중복 방지로 건너뜀
    assert len(sent) == 1 and sent[0][1]["data"]["text"].startswith("제목")


def test_telegram_api_error_marks_failed(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    monkeypatch.setenv("CONTENT_FILE", str(tmp_path / "posts.json"))
    (tmp_path / "posts.json").write_text('[{"id":"a2","title":"제목"}]', encoding="utf-8")
    from common.store import PostStore
    from examples import telegram_post as tp

    class R:
        text = ""
        def json(self):
            return {"ok": False, "description": "chat not found"}

    monkeypatch.setattr(tp.requests, "post", lambda *a, **k: R())
    tp.main(["--count", "1"])
    s = PostStore("telegram")
    assert s.get("a2")["status"] == "failed"
    s.close()


# ── 브라우저 대체 실행 ───────────────────────────────────────
class _FakeChromium:
    def __init__(self, fail_default=False):
        self.fail_default, self.calls = fail_default, []

    def launch(self, **kw):
        self.calls.append(kw)
        if self.fail_default and "executable_path" not in kw:
            raise Exception("BrowserType.launch: Executable doesn't exist at /root/.cache/ms-playwright/x")
        return "browser"


class _FakePW:
    def __init__(self, **kw):
        self.chromium = _FakeChromium(**kw)


def test_launch_uses_playwright_default(monkeypatch):
    from naver.browser import launch_browser
    monkeypatch.delenv("NAVER_BROWSER_PATH", raising=False)
    p = _FakePW()
    assert launch_browser(p, headless=False) == "browser" and p.chromium.calls == [{"headless": False}]


def test_launch_falls_back_to_system_chromium(monkeypatch):
    from naver import browser
    monkeypatch.delenv("NAVER_BROWSER_PATH", raising=False)
    monkeypatch.setattr(browser.shutil, "which", lambda n: "/usr/bin/chromium" if n == "chromium" else None)
    p = _FakePW(fail_default=True)
    assert browser.launch_browser(p, headless=True) == "browser"
    assert p.chromium.calls[-1] == {"executable_path": "/usr/bin/chromium", "headless": True}


def test_launch_explicit_path_and_no_browser_message(monkeypatch):
    from naver import browser
    monkeypatch.setenv("NAVER_BROWSER_PATH", "/opt/chrome/chrome")
    p = _FakePW()
    browser.launch_browser(p, headless=True)
    assert p.chromium.calls == [{"executable_path": "/opt/chrome/chrome", "headless": True}]
    monkeypatch.delenv("NAVER_BROWSER_PATH")
    monkeypatch.setattr(browser.shutil, "which", lambda n: None)
    with pytest.raises(RuntimeError, match="chromium"):
        browser.launch_browser(_FakePW(fail_default=True), headless=True)


def test_auth_url_has_client_id_and_alt_domain(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from threads import oauth_helper as oh
    monkeypatch.setenv("THREADS_APP_ID", "123456")
    monkeypatch.setenv("THREADS_REDIRECT_URI", "https://example.com/cb/")
    for url, host in ((oh.build_auth_url(), "threads.com"), (oh.build_auth_url(oh.AUTH_URL_ALT), "threads.net")):
        u = urlparse(url)
        q = parse_qs(u.query)
        assert u.netloc == host and q["client_id"] == ["123456"] and q["redirect_uri"] == ["https://example.com/cb/"]
        assert "threads_content_publish" in q["scope"][0] and q["response_type"] == ["code"]


def test_extract_code_variants_and_helpful_errors():
    from threads.oauth_helper import extract_code
    assert extract_code("https://e.com/cb?code=AQBxyz#_") == "AQBxyz"
    assert extract_code('"https://e.com/cb?code=AQBxyz#_"') == "AQBxyz"      # 따옴표가 붙어 있어도
    assert extract_code("AQBxyz#_") == "AQBxyz"                              # code 값만 붙여 넣어도
    auth = "https://threads.com/oauth/authorize?client_id=1&redirect_uri=x&scope=a&response_type=code"
    with pytest.raises(RuntimeError, match="인증 코드"):
        extract_code(auth)                                                    # auth-url 주소를 잘못 붙여 넣은 경우
    with pytest.raises(RuntimeError, match="거절"):
        extract_code("https://e.com/cb?error=access_denied&error_description=User+denied")


# ── 대가성 문구 옵션 ─────────────────────────────────────────
def test_disclosure_option(monkeypatch):
    from common.config import ConfigError
    from common.disclosure import disclosure_text
    monkeypatch.delenv("AD_DISCLOSURE_MODE", raising=False)
    monkeypatch.delenv("AD_DISCLOSURE", raising=False)
    assert "수수료" in disclosure_text(True)          # 기본(auto): 링크가 있으면 붙음
    assert disclosure_text(False) == ""               # 링크가 없으면 안 붙음
    monkeypatch.setenv("AD_DISCLOSURE", "내 문구")
    assert disclosure_text(True) == "내 문구"
    monkeypatch.setenv("AD_DISCLOSURE_MODE", "off")
    assert disclosure_text(True) == ""                # off: 붙이지 않음
    monkeypatch.setenv("AD_DISCLOSURE_MODE", "x")
    with pytest.raises(ConfigError):
        disclosure_text(True)


def test_disclosure_off_in_all_channels(monkeypatch):
    monkeypatch.setenv("AD_DISCLOSURE_MODE", "off")
    item = Item(id="1", title="제목", text="본문", link="https://x.test", hashtags=["a"])
    assert "수수료" not in build_blog(item, use_ai=False).body
    from reels.post_reels import caption_for
    assert "수수료" not in caption_for(item, "대본")
    from threads.content import build_post
    assert "수수료" not in build_post(item, use_ai=False).reply


def test_headed_browser_without_display_gives_clear_error(monkeypatch):
    from common.config import ConfigError
    from naver import browser
    monkeypatch.setattr(browser.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(ConfigError, match="xvfb-run"):
        browser.launch_browser(object(), headless=False)
    browser._check_display(True)                       # 화면 없는 실행은 그대로 허용
    monkeypatch.setenv("DISPLAY", ":0")
    browser._check_display(False)


def test_blog_disclosure_first_and_waits_for_link_card(monkeypatch):
    from naver import post_naver
    monkeypatch.delenv("AD_DISCLOSURE_MODE", raising=False)
    p = build_blog(Item(id="1", title="제목", text="본문", link="https://naver.me/x", hashtags=["a"]), use_ai=False)
    lines = [ln for ln in p.body.split("\n") if ln]
    assert "수수료" in lines[0]                                   # 대가성 문구가 맨 앞
    assert lines[-2] == "자세히 보기: https://naver.me/x" and lines[-1] == "#a"

    events = []

    class KB:
        def type(self, text, delay=0): events.append(("type", text))
        def press(self, key): events.append(("press", key))

    class Page:
        keyboard = KB()
        def wait_for_timeout(self, ms): events.append(("wait", ms))

    monkeypatch.setenv("NAVER_LINK_CARD_WAIT_SEC", "2")
    monkeypatch.setattr(post_naver, "_click_first", lambda *a, **k: True)
    post_naver._type_body(Page(), None, "앞줄\n링크 https://naver.me/x\n뒷줄")
    i = events.index(("type", "링크 https://naver.me/x"))
    assert events[i + 1:i + 4] == [("press", "Enter"), ("wait", 2000), ("press", "Control+End")]
    assert events[-1] == ("type", "뒷줄")


def test_publish_detects_post_url_with_wait_for_timeout(monkeypatch):
    """발행 후 주소 확인: 대소문자 무관, 프레임 주소도 확인, 기다릴 때 time.sleep 이 아닌 page.wait_for_timeout 사용."""
    from naver import post_naver as pn
    assert pn.PUBLISH_SELECTORS and pn.CONFIRM_SELECTORS

    class Frame:
        def __init__(self, url): self.url = url

    class P:
        def __init__(self): self.url, self.frames, self.waits = "https://blog.naver.com/x?Redirect=Write", [], 0
        def wait_for_timeout(self, ms):
            self.waits += 1
            if self.waits == 2:
                self.url = "https://blog.naver.com/BillCoreaTech/224123456789"

    page = P()
    assert pn._post_url(page, "billcoreatech") is None
    assert pn._post_url(type("Q", (), {"url": "https://blog.naver.com/PostWriteForm.naver?logNo=0", "frames": [Frame("https://blog.naver.com/PostView.naver?blogId=a&logNo=2241")]})(), "a")
    assert pn._post_url(type("Q", (), {"url": "https://blog.naver.com/PostWriteForm.naver?logNo=0", "frames": []})(), "a") is None
    monkeypatch.setattr(pn, "_dismiss_popups", lambda p: None)
    monkeypatch.setattr(pn, "_click_first", lambda *a, **k: True)
    got = pn._publish(page, "billcoreatech", timeout=30)
    assert got.endswith("/224123456789") and page.waits >= 2


def test_affiliate_ai_text_rejected_when_it_invents_claims(monkeypatch, capsys):
    from common import ai
    from threads.content import make_hook
    from naver import compose
    item = Item(id="1", title="무선 이어폰 A", text="판매가 50,000원 → 할인가 40,000원", link="https://naver.me/x")
    assert ai.unsupported_claims("실제 사용 후기는 긍정적이고 1년 무상 A/S", item.text) == ["후기", "무상", "A/S"]
    assert ai.unsupported_claims("할인가 40,000원", item.text) == []
    prompts = []

    def fake(prompt, **kw):
        prompts.append(prompt)
        return "사용 후기가 아주 좋아요. 1년 무상 A/S도 됩니다."

    monkeypatch.setattr(ai, "generate_text", fake)
    assert make_hook(item, 300) is None                       # 지어낸 표현 → AI 글 버림(원래 정보로 대체)
    assert compose._ai_body(item) is None
    assert all("지어내지 않는다" in p for p in prompts)       # 제휴 글에는 사실 규칙이 프롬프트에 들어감
    monkeypatch.setattr(ai, "generate_text", lambda prompt, **kw: "이어폰을 소개합니다. 할인가 40,000원.")
    assert make_hook(item, 300).startswith("이어폰을")
    plain = Item(id="2", title="일상", text="짧은 글")          # 링크 없는 일반 글에는 적용하지 않음
    monkeypatch.setattr(ai, "generate_text", lambda prompt, **kw: "후기를 남깁니다")
    assert make_hook(plain, 300) == "후기를 남깁니다"
