"""Claude 요금제. 가짜 인증 JSON만 쓴다(실제 키체인·파일은 conftest가 차단)."""

import json
import subprocess
from datetime import timedelta

import httpx
import pytest

from tests.helpers import NOW, claude, claude_error, codex
from usage_tracker import claude_fetcher
from usage_tracker.models import Thresholds
from usage_tracker.popover import build_menu_lines, build_service_card, menubar_tooltip, service_title
from usage_tracker.state import StateStore

T = Thresholds()


def credentials(**oauth) -> str:
    return json.dumps({"claudeAiOauth": {"accessToken": "fake-token", **oauth}})


def use_file(monkeypatch, tmp_path, text):
    path = tmp_path / ".credentials.json"
    path.write_text(text)
    monkeypatch.setattr(claude_fetcher, "credentials_paths", lambda: [path])


def use_keychain(monkeypatch, tmp_path, text):
    security = tmp_path / "security"
    security.write_text("")
    monkeypatch.setattr(claude_fetcher, "SECURITY_BIN", str(security))
    monkeypatch.setattr(claude_fetcher.sys, "platform", "darwin")
    monkeypatch.setattr(
        claude_fetcher.subprocess, "run", lambda args, **_kw: subprocess.CompletedProcess(args, 0, text, "")
    )


def use_api(monkeypatch, status=200):
    payload = {"five_hour": {"utilization": 24}, "seven_day": {"utilization": 41}}
    transport = httpx.MockTransport(lambda _request: httpx.Response(status, json=payload))
    real_client = httpx.Client
    monkeypatch.setattr(claude_fetcher.httpx, "Client", lambda **_kw: real_client(transport=transport))


@pytest.mark.parametrize(
    "subscription, tier, label",
    [
        ("pro", None, "Pro"),
        ("pro", "default_claude_max_20x", "Pro"),  # 남아 있는 이전 tier
        ("max", "default_claude_max_5x", "Max 5x"),
        ("max", "default_claude_max_20x", "Max 20x"),
        ("max", None, "Max"),
        ("max", "default_claude_max_50x", "Max"),
        ("max", ["default_claude_max_5x"], "Max"),
        ("team", "default_claude_max_5x", "Team"),
        ("enterprise", None, "Enterprise"),
        (None, "default_claude_max_20x", None),  # tier만으로 추측하지 않는다
        ("", None, None),
        ("free", None, None),
        ("claude_max", None, None),
        ("max_5x", None, None),  # 내부 키는 인증 JSON 값으로 받지 않는다
        ("Pro", None, None),
        ({"name": "pro"}, None, None),
        (["pro"], None, None),
        (True, None, None),
    ],
)
def test_plan_from_credentials(monkeypatch, tmp_path, subscription, tier, label):
    use_file(monkeypatch, tmp_path, credentials(subscriptionType=subscription, rateLimitTier=tier))
    found = claude_fetcher.find_access_token()
    assert found.token == "fake-token"  # 요금제를 몰라도 조회는 된다
    assert claude_fetcher.format_claude_plan(found.plan_type) == label


def test_missing_plan_fields(monkeypatch, tmp_path):
    use_file(monkeypatch, tmp_path, credentials())
    assert claude_fetcher.find_access_token().plan_type is None


def test_plan_comes_from_the_same_source_as_the_token(monkeypatch, tmp_path):
    use_file(monkeypatch, tmp_path, credentials(subscriptionType="pro"))
    use_keychain(monkeypatch, tmp_path, credentials())
    found = claude_fetcher.find_access_token()
    assert (found.source, found.plan_type) == ("keychain", None)


def test_fetch_keeps_only_the_normalized_plan(monkeypatch, tmp_path):
    text = credentials(
        subscriptionType="max", rateLimitTier="default_claude_max_20x", refreshToken="fake-refresh"
    )
    use_keychain(monkeypatch, tmp_path, text)
    use_api(monkeypatch)
    usage = claude_fetcher.ClaudeFetcher().fetch()
    assert (usage.error, usage.plan_type) == (None, "max_20x")
    for secret in ("fake-token", "fake-refresh", "default_claude_max_20x"):
        assert secret not in repr(usage)


def test_fetch_follows_changed_credentials_and_keeps_plan_on_failure(monkeypatch, tmp_path):
    store = StateStore()
    fetcher = claude_fetcher.ClaudeFetcher()

    def refresh(status, **oauth):
        use_file(monkeypatch, tmp_path, credentials(**oauth))
        with monkeypatch.context() as patch:
            use_api(patch, status)
            store.update("claude", fetcher.fetch())
        return service_title(store.get("claude"))

    assert refresh(200, subscriptionType="pro") == "Claude Pro"
    assert refresh(401, subscriptionType="pro") == "Claude Pro"
    assert refresh(200, subscriptionType="max", rateLimitTier="default_claude_max_5x") == "Claude Max 5x"
    assert refresh(200) == "Claude"  # 성공했는데 값이 없으면 이전 요금제를 붙잡지 않는다


@pytest.mark.parametrize("failed", [False, True])
def test_plan_is_shown_everywhere(failed):
    store = StateStore()
    store.update("claude", claude(plan_type="max_5x"))
    store.update("codex", codex(plan_type="pro"))
    now = NOW + timedelta(minutes=1)
    if failed:
        store.update("claude", claude_error(at=now))
    card = build_service_card(store.get("claude"), now, T, store.stale_after)
    assert card.plan == "Max 5x"
    assert build_menu_lines(store, now, T, 60)[0].text.startswith("Claude Max 5x")
    tooltip = menubar_tooltip(store, now).split("\n")
    assert tooltip[0].startswith("Claude Max 5x:") and tooltip[1].startswith("Codex Pro:")

    pytest.importorskip("AppKit")
    from usage_tracker.menu_views import service_card_view

    assert str(service_card_view(card).accessibilityLabel()).startswith("Claude Max 5x")


@pytest.mark.parametrize("plan", [None, "", "free", "default_claude_max_20x"])
def test_unknown_plan_shows_only_the_name(plan):
    store = StateStore()
    store.update("claude", claude(plan_type=plan))
    assert service_title(store.get("claude")) == "Claude"
    assert build_service_card(store.get("claude"), NOW, T, store.stale_after).plan is None


def test_longest_plan_does_not_overlap_badge():
    pytest.importorskip("AppKit")
    from AppKit import NSTextField

    from usage_tracker.menu_views import _BadgeView, service_card_view

    store = StateStore()
    store.update("claude", claude(plan_type="enterprise"))
    store.update("claude", claude_error())
    view = service_card_view(build_service_card(store.get("claude"), NOW, T, store.stale_after))
    subs = list(view.subviews())
    plan = next(s for s in subs if s.isKindOfClass_(NSTextField) and str(s.stringValue()) == "Enterprise")
    badge = next(s for s in subs if s.isKindOfClass_(_BadgeView))
    assert plan.fittingSize().width <= plan.frame().size.width
    assert plan.frame().origin.x + plan.frame().size.width <= badge.frame().origin.x
