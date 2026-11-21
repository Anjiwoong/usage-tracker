from datetime import timedelta

from tests.helpers import NOW, claude, claude_error, codex
from usage_tracker.alerts import AlertService
from usage_tracker.models import Thresholds


def make(thresholds=Thresholds(80, 90)):
    fired = []
    service = AlertService(thresholds, notify=fired.append)
    return service, fired


def summary(fired):
    return [(a.service, a.window_key, a.threshold) for a in fired]


def test_fires_once_per_threshold_while_reset_seconds_shrink():
    """같은 기간이면 reset_seconds가 매번 줄어도 같은 기간으로 식별해야 한다(이전 버그)."""
    alerts, fired = make()
    reset = NOW + timedelta(hours=2)
    for minutes, percent in [(0, 70), (1, 79), (2, 81), (3, 85), (4, 86), (5, 91), (6, 95)]:
        at = NOW + timedelta(minutes=minutes)
        alerts.check("codex", codex(percent, 10, at=at, five_reset=reset))
    assert summary(fired) == [("codex", "five_hour", 80), ("codex", "five_hour", 90)]


def test_reset_time_jitter_within_tolerance_is_same_period():
    alerts, fired = make()
    reset = NOW + timedelta(hours=2)
    alerts.check("claude", claude(70, 10, five_reset=reset))
    alerts.check("claude", claude(82, 10, five_reset=reset + timedelta(seconds=1)))
    alerts.check("claude", claude(83, 10, five_reset=reset - timedelta(seconds=2)))
    assert summary(fired) == [("claude", "five_hour", 80)]


def test_custom_thresholds_from_config_are_used():
    alerts, fired = make(Thresholds(60, 75))
    alerts.check("claude", claude(50, 10))
    alerts.check("claude", claude(65, 10))
    alerts.check("claude", claude(80, 10))
    assert summary(fired) == [("claude", "five_hour", 60), ("claude", "five_hour", 75)]


def test_jump_over_several_thresholds_notifies_once_with_highest():
    alerts, fired = make()
    alerts.check("codex", codex(10, 10))
    alerts.check("codex", codex(100, 10))
    assert summary(fired) == [("codex", "five_hour", 100)]


def test_weekly_limit_alerts_independently():
    alerts, fired = make()
    alerts.check("claude", claude(10, 75))
    alerts.check("claude", claude(12, 88))
    alerts.check("claude", claude(15, 100))
    assert summary(fired) == [("claude", "seven_day", 80), ("claude", "seven_day", 100)]
    assert fired[-1].window_label == "주간"


def test_new_period_resets_and_can_alert_again():
    alerts, fired = make()
    first = NOW + timedelta(hours=1)
    alerts.check("codex", codex(50, 10, five_reset=first))
    alerts.check("codex", codex(85, 10, five_reset=first))
    second = first + timedelta(hours=5)
    alerts.check("codex", codex(5, 10, at=first + timedelta(minutes=1), five_reset=second))
    alerts.check("codex", codex(85, 10, at=first + timedelta(hours=1), five_reset=second))
    assert summary(fired) == [("codex", "five_hour", 80), ("codex", "five_hour", 80)]


def test_new_period_first_value_above_threshold_still_alerts():
    alerts, fired = make()
    first = NOW + timedelta(hours=1)
    alerts.check("codex", codex(95, 10, five_reset=first))  # 시작 시 이미 넘어 있음 → 알리지 않음
    assert fired == []
    second = first + timedelta(hours=5)
    alerts.check("codex", codex(85, 10, five_reset=second))
    assert summary(fired) == [("codex", "five_hour", 80)]


def test_first_observation_at_startup_does_not_notify():
    alerts, fired = make()
    alerts.check("claude", claude(95, 95))
    alerts.check("claude", claude(95, 95))
    assert fired == []


def test_errors_and_missing_data_do_not_notify_or_reset():
    alerts, fired = make()
    alerts.check("claude", claude(70, None))
    alerts.check("claude", claude_error())
    alerts.check("claude", None)
    alerts.check("claude", claude(None, None))
    alerts.check("claude", claude(85, None))
    assert summary(fired) == [("claude", "five_hour", 80)]


def test_services_are_tracked_separately():
    alerts, fired = make()
    alerts.check("claude", claude(70, 10))
    alerts.check("codex", codex(70, 10))
    alerts.check("claude", claude(81, 10))
    alerts.check("codex", codex(81, 10))
    assert summary(fired) == [("claude", "five_hour", 80), ("codex", "five_hour", 80)]


def test_reset_time_appearing_after_idle_starts_new_period():
    """Claude는 사용 전 resets_at이 비어 있을 수 있다."""
    alerts, fired = make()
    idle = claude(0, 10)
    idle.five_hour_resets_at = None
    idle.five_hour_reset_seconds = 0
    alerts.check("claude", idle)
    alerts.check("claude", claude(85, 10))
    assert summary(fired) == [("claude", "five_hour", 80)]


def test_reset_after_exhaustion_notifies_available_once():
    alerts, fired = make()
    first = NOW + timedelta(hours=1)
    alerts.check("claude", claude(90, 10, five_reset=first))
    alerts.check("claude", claude(100, 10, five_reset=first))
    second = first + timedelta(hours=5)
    alerts.check("claude", claude(0, 10, at=first + timedelta(minutes=1), five_reset=second))
    alerts.check("claude", claude(2, 10, at=first + timedelta(minutes=2), five_reset=second))
    kinds = [(a.kind, a.window_key, a.threshold) for a in fired]
    assert kinds == [("threshold", "five_hour", 100), ("reset", "five_hour", 0)]


def test_no_reset_notice_when_period_was_not_exhausted():
    alerts, fired = make()
    first = NOW + timedelta(hours=1)
    alerts.check("claude", claude(70, 10, five_reset=first))
    alerts.check("claude", claude(85, 10, five_reset=first))
    alerts.check("claude", claude(5, 10, five_reset=first + timedelta(hours=5)))
    assert [a.kind for a in fired] == ["threshold"]
