"""R1: 소진 시 복구 시각. I3: 리셋 시각이 잠깐 빠져도 알림이 중복되지 않는다."""

from datetime import timedelta

import pytest

from tests.helpers import NOW, claude
from usage_tracker.alerts import AlertService
from usage_tracker.models import StatusLevel, Thresholds
from usage_tracker.popover import build_menu_lines, build_service_card, menubar_entries, menubar_tooltip
from usage_tracker.state import StateStore

T = Thresholds(80, 90)
H = timedelta(hours=1)
M = timedelta(minutes=1)


def usage(five, week, five_reset=2 * H, week_reset=96 * H, at=NOW, make=claude):
    """리셋은 NOW 기준 시간차. None이면 API가 시각을 주지 않은 것."""
    result = make(five, week, at=at)
    for key, offset in (("five_hour", five_reset), ("seven_day", week_reset)):
        setattr(result, f"{key}_resets_at", None if offset is None else NOW + offset)
        setattr(result, f"{key}_reset_seconds", 0)
    return result


def screens(value, now=NOW):
    store = StateStore()
    store.update("claude", value)
    card = build_service_card(store.get("claude"), now, T, store.stale_after)
    return {
        "card": next((n.text for n in card.notes if n.kind == "alert"), ""),
        "text": next((l.text for l in build_menu_lines(store, now, T, 60) if l.kind == "alert"), ""),
        "bar": menubar_entries(store, now, T)[0],
        "tip": menubar_tooltip(store, now).split("\n")[0],
    }


@pytest.mark.parametrize(
    "value, wait, bar",
    [
        (usage(100, 100, 4 * H, H), "4시간", "⛔4:00"),
        (usage(130, 100, 2 * H, 96 * H), "4일", "⛔4d0h"),
        (usage(100, 130, 4 * H, H), "4시간", "⛔4:00"),
        (usage(100, 40, 3 * H), "3시간", "⛔3:00"),
        (usage(100, 100, -H, 5 * H), "5시간", "⛔5:00"),  # 리셋이 지난 창은 세지 않는다
    ],
)
def test_latest_reset_of_exhausted_windows_is_used_everywhere(value, wait, bar):
    shown = screens(value)
    phrase = f"{wait} 후 다시 사용 가능"
    assert phrase in shown["card"] and phrase in shown["text"] and phrase in shown["tip"]
    assert shown["bar"].text == bar
    assert shown["bar"].level == StatusLevel.RED


def test_both_exhausted_names_both_windows():
    assert screens(usage(100, 100))["card"].startswith("5시간·주간 한도 소진")


@pytest.mark.parametrize("value", [usage(100, 100, None, 5 * H), usage(100, 100, 2 * H, None), usage(100, 20, None)])
def test_unknown_reset_never_promises_a_time(value):
    shown = screens(value)
    for key in ("card", "text", "tip"):
        assert "다시 사용 가능" not in shown[key]
        assert "재사용 시각 알 수 없음" in shown[key]
    assert shown["bar"].text == "100%"


def run(*values, service="claude"):
    fired = []
    alerts = AlertService(T, notify=fired.append)
    per_check = []
    for value in values:
        before = len(fired)
        alerts.check(service, value)
        per_check.append([(a.kind, a.window_key, a.threshold) for a in fired[before:]])
    return per_check, fired


RESET_FIVE = ("reset", "five_hour", 0)
RESET_WEEK = ("reset", "seven_day", 0)


def warn(threshold, key="five_hour"):
    return ("threshold", key, threshold)


def test_exhausted_alert_uses_recovery_time():
    from usage_tracker.main import alert_text

    _, fired = run(usage(50, 100, 2 * H, 96 * H), usage(100, 100, 2 * H, 96 * H))
    title, message = alert_text(fired[0], NOW)
    assert title == "Claude 5시간 한도 소진"
    assert "4일 후 다시 사용 가능" in message and "2시간" not in message


def test_exhausted_alert_with_unknown_time_does_not_promise():
    from usage_tracker.main import alert_text

    _, fired = run(usage(50, 100, 2 * H, None), usage(100, 100, 2 * H, None))
    assert "재사용 시각 알 수 없음" in alert_text(fired[0], NOW)[1]


def test_release_waits_for_the_last_exhausted_window():
    checks, fired = run(
        usage(100, 100, H, 5 * H),
        usage(0, 100, 6 * H, 5 * H, at=NOW + H + M),
        usage(3, 100, 6 * H, 5 * H, at=NOW + 2 * H),
        usage(4, 0, 6 * H, 173 * H, at=NOW + 5 * H + M),
        usage(5, 1, 6 * H, 173 * H, at=NOW + 5 * H + 2 * M),
    )
    assert checks == [[], [], [], [RESET_WEEK], []]


def test_release_waits_in_the_other_order_too():
    checks, _ = run(
        usage(100, 100, 4 * H, H),
        usage(100, 0, 4 * H, 169 * H, at=NOW + H + M),
        usage(0, 1, 9 * H, 169 * H, at=NOW + 4 * H + M),
    )
    assert checks == [[], [], [RESET_FIVE]]


def test_simultaneous_release_is_one_notification():
    checks, _ = run(usage(100, 100, H, H), usage(0, 0, 6 * H, 169 * H, at=NOW + H + M))
    assert len(checks[1]) == 1 and checks[1][0][0] == "reset"


def test_held_release_is_sent_when_the_blocker_clears_in_the_same_period():
    """추가 사용량 구매·요금제 변경처럼 기간은 그대로인데 풀리는 경우."""
    checks, _ = run(
        usage(100, 100, H, 90 * H),
        usage(0, 100, 6 * H, 90 * H, at=NOW + H + M),
        usage(2, 60, 6 * H, 90 * H, at=NOW + 2 * H),
        usage(3, 60, 6 * H, 90 * H, at=NOW + 3 * H),
    )
    assert checks == [[], [], [RESET_FIVE], []]


def test_held_release_shows_the_current_percent():
    _, fired = run(
        usage(100, 100, H, 90 * H),
        usage(0, 100, 6 * H, 90 * H, at=NOW + H + M),
        usage(7, 60, 6 * H, 90 * H, at=NOW + 2 * H),
    )
    assert fired[0].percent == 7


def test_missing_blocker_still_holds_release_until_its_reset():
    checks, _ = run(
        usage(100, 100, H, 5 * H),
        usage(0, None, 6 * H, None, at=NOW + H + M),
        usage(1, None, 6 * H, None, at=NOW + 5 * H + M),
        usage(2, 0, 6 * H, 173 * H, at=NOW + 5 * H + 2 * M),
    )
    assert checks == [[], [], [RESET_FIVE], []]


def test_unknown_time_blocker_releases_once():
    checks, _ = run(
        usage(100, 100, H, None),
        usage(0, 100, 6 * H, None, at=NOW + H + M),
        usage(1, 0, 6 * H, None, at=NOW + 2 * H),
        usage(1, 0, 6 * H, 170 * H, at=NOW + 3 * H),
    )
    assert checks == [[], [], [RESET_WEEK], []]


@pytest.mark.parametrize("percent, threshold", [(85, 80), (95, 90), (100, 100)])
def test_reset_time_flicker_does_not_repeat_alert(percent, threshold):
    checks, _ = run(
        usage(70, 10, 2 * H),
        usage(percent, 10, 2 * H, at=NOW + M),
        usage(percent, 10, None, at=NOW + 2 * M),
        usage(percent, 10, 2 * H, at=NOW + 3 * M),
    )
    assert checks == [[], [warn(threshold)], [], []]


def test_flicker_right_around_the_reset_time_does_not_repeat_alert():
    checks, _ = run(
        usage(70, 10, H),
        usage(95, 10, H),
        usage(95, 10, None, at=NOW + H - M),
        usage(95, 10, None, at=NOW + H + M),
    )
    assert checks == [[], [warn(90)], [], []]


@pytest.mark.parametrize("percent, threshold", [(85, 80), (95, 90), (100, 100)])
@pytest.mark.parametrize("offset, dip", [(-14 * M, "one"), (-M, "one"), (M, "one"), (-14 * M, "zero"), (-M, "zero")])
def test_dip_with_missing_time_near_reset_does_not_repeat_alert(percent, threshold, offset, dip):
    lower = 0 if dip == "zero" else percent - 1
    checks, _ = run(
        usage(70, 10, H),
        usage(percent, 10, H),
        usage(lower, 10, None, at=NOW + H + offset),
        usage(percent, 10, H, at=NOW + H + offset + timedelta(seconds=30)),
    )
    assert checks == [[], [warn(threshold)], [], []]


def test_flicker_at_startup_does_not_alert():
    checks, _ = run(usage(85, 10, None), usage(85, 10, 2 * H), usage(84, 10, 2 * H))
    assert checks == [[], [], []]


def test_small_dip_when_time_appears_does_not_repeat_alert():
    checks, _ = run(usage(70, 10, None), usage(82, 10, None), usage(79, 10, 2 * H), usage(82, 10, 2 * H))
    assert checks == [[], [warn(80)], [], []]


def test_zero_glitch_before_reset_does_not_repeat_alert():
    checks, _ = run(usage(70, 10, 2 * H), usage(85, 10, 2 * H), usage(0, 10, None, at=NOW + M), usage(85, 10, 2 * H))
    assert checks == [[], [warn(80)], [], []]


def test_idle_none_then_new_period_alerts_again():
    checks, _ = run(
        usage(70, 10, H),
        usage(85, 10, H),
        usage(0, 10, None, at=NOW + H + M),
        usage(85, 10, 7 * H, at=NOW + 2 * H),
    )
    assert checks == [[], [warn(80)], [], [warn(80)]]


def test_idle_none_after_exhaustion_releases_immediately_and_once():
    checks, _ = run(
        usage(90, 10, H),
        usage(100, 10, H),
        usage(0, 10, None, at=NOW + H + M),
        usage(1, 10, 6 * H, at=NOW + H + 2 * M),
    )
    assert checks == [[], [warn(100)], [RESET_FIVE], []]


def test_unknown_period_restarts_after_big_drop():
    checks, _ = run(usage(70, 10, None), usage(82, 10, None), usage(5, 10, 5 * H), usage(85, 10, 5 * H))
    assert checks == [[], [warn(80)], [], [warn(80)]]


def test_new_period_already_high_after_none_alerts_when_time_returns():
    checks, _ = run(
        usage(70, 10, H),
        usage(85, 10, H),
        usage(85, 10, None, at=NOW + M),
        usage(86, 10, 8 * H, at=NOW + 3 * H),
    )
    assert checks == [[], [warn(80)], [], [warn(80)]]


@pytest.mark.parametrize("percent, threshold", [(85, 80), (100, 100)])
def test_alert_in_unknown_new_period_is_not_repeated_when_time_returns(percent, threshold):
    """새 기간 첫 값이 이전 기간보다 높아 전환을 못 알아챈 채 시각 없이 임계값을 넘은 경우."""
    checks, _ = run(
        usage(10, 10, H),
        usage(15, 10, None, at=NOW + 2 * H),
        usage(percent, 10, None, at=NOW + 3 * H),
        usage(percent, 10, 6 * H, at=NOW + 4 * H),
    )
    assert checks == [[], [], [warn(threshold)], []]


def test_far_future_reset_does_not_overflow():
    from datetime import datetime, timezone

    first, second = usage(50, 10), usage(50, 10, None)
    first.five_hour_resets_at = datetime(9999, 12, 31, 23, 59, tzinfo=timezone.utc)
    assert run(first, second, service="codex")[0] == [[], []]
