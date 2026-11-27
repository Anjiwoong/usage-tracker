from datetime import datetime, timedelta, timezone

from usage_tracker.config import load_config
from usage_tracker.models import ClaudeUsage
from usage_tracker.refresh import RefreshCoordinator, ThrottledFetch, fetch_all
from usage_tracker.state import StateStore

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def ok():
    return ClaudeUsage(10.0, 0, 20.0, 0, fetched_at=NOW)


def limited(retry_after=None):
    u = ClaudeUsage(None, 0, None, 0, fetched_at=NOW, error="429")
    u.rate_limited = True
    u.retry_after_seconds = retry_after
    return u


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Seq:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.results.pop(0)


def test_skips_until_interval_passes():
    clock, fetch = Clock(), Seq(ok(), ok())
    t = ThrottledFetch(fetch, 300, clock=clock)
    assert t() is not None
    clock.t = 299
    assert t() is None
    clock.t = 300
    assert t() is not None
    assert fetch.calls == 2


def test_rate_limit_doubles_interval_and_resets_on_success():
    clock, fetch = Clock(), Seq(limited(), limited(), ok(), ok())
    t = ThrottledFetch(fetch, 100, backoff_max=1000, clock=clock)
    t()  # 429 → 100초
    clock.t = 99
    assert t() is None
    clock.t = 100
    t()  # 429 → 200초
    clock.t = 299
    assert t() is None
    clock.t = 300
    assert t().error is None  # 성공 → 다시 100초
    clock.t = 400
    assert t() is not None


def test_retry_after_and_backoff_max():
    clock, fetch = Clock(), Seq(limited(retry_after=5000), ok())
    t = ThrottledFetch(fetch, 100, backoff_max=1800, clock=clock)
    t()
    clock.t = 1799
    assert t() is None
    clock.t = 1800
    assert t() is not None


def test_allow_next_skips_normal_wait_but_not_rate_limit():
    clock, fetch = Clock(), Seq(ok(), limited(), ok())
    t = ThrottledFetch(fetch, 300, clock=clock)
    t()
    clock.t = 10
    t.allow_next()
    assert t() is not None  # 429
    clock.t = 20
    t.allow_next()
    assert t() is None  # 429 대기 중엔 수동도 건너뜀
    assert fetch.calls == 2


def test_fetch_all_omits_skipped_service():
    sink = {}
    results = fetch_all({"claude": lambda: None, "codex": ok}, sink=sink)
    assert set(results) == {"codex"}
    assert sink["claude"] is None


def test_stuck_refresh_does_not_error_skipped_service():
    got = []
    clock = Clock()
    spawned = []
    r = RefreshCoordinator(
        {"claude": lambda: None, "codex": ok},
        on_result=got.append,
        dispatch=lambda fn: fn(),
        spawn=spawned.append,
        max_duration=10,
        clock=clock,
    )
    r.request()
    r._partial["claude"] = None  # claude는 건너뛰었고 codex는 멈춘 상황
    clock.t = 11
    r.request()
    assert set(got[0]) == {"codex"}


def test_service_stale_after_override():
    store = StateStore(stale_after=timedelta(minutes=5), service_stale_after={"claude": timedelta(minutes=12)})
    store.update("claude", ok())
    store.update("codex", ok())
    later = NOW + timedelta(minutes=6)
    assert store.status("claude", later).value == "ok"
    assert store.status("codex", later).value == "stale"


def test_claude_poll_interval_config(monkeypatch):
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("CLAUDE_POLL_INTERVAL_SECONDS", raising=False)
    assert load_config().claude_poll_interval_seconds == 300
    monkeypatch.setenv("CLAUDE_POLL_INTERVAL_SECONDS", "10")
    cfg = load_config()
    assert cfg.claude_poll_interval_seconds == 60
    assert any("CLAUDE_POLL_INTERVAL_SECONDS" in w for w in cfg.warnings)
