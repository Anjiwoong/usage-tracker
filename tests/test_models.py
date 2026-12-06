from datetime import timedelta

from tests.helpers import NOW, claude, codex
from usage_tracker.models import SERVICES, StatusLevel, Thresholds, binding_window, usage_windows


def test_status_level_uses_warn_and_critical():
    assert StatusLevel.from_percent(79) == StatusLevel.GREEN
    assert StatusLevel.from_percent(80) == StatusLevel.YELLOW
    assert StatusLevel.from_percent(89.9) == StatusLevel.YELLOW
    assert StatusLevel.from_percent(90) == StatusLevel.RED
    assert Thresholds(50, 70).level(60) == StatusLevel.YELLOW
    assert Thresholds(50, 70).level(70) == StatusLevel.RED


def test_services_order_claude_codex_then_antigravity_groups():
    assert SERVICES == ("claude", "codex", "antigravity_gemini", "antigravity_3p")


def test_binding_window_picks_weekly_when_higher():
    window = binding_window(claude(30, 92))
    assert window.key == "seven_day"
    assert window.used_percent == 92


def test_binding_window_ignores_missing_data():
    assert binding_window(codex(40, None)).key == "five_hour"
    assert binding_window(codex(None, None)) is None


def test_usage_windows_falls_back_to_fetched_at_plus_seconds():
    usage = codex(10, 10)
    usage.five_hour_resets_at = None
    usage.five_hour_reset_seconds = 3600
    five, _ = usage_windows(usage)
    assert five.resets_at == NOW + timedelta(hours=1)
