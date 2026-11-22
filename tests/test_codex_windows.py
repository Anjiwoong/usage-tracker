"""R2: Codex 한도는 위치가 아니라 windowDurationMins로 5시간/주간에 배정한다."""

import pytest

from usage_tracker.codex_fetcher import parse_codex_rate_limits
from usage_tracker.models import Thresholds
from usage_tracker.popover import build_service_card
from usage_tracker.state import StateStore

ABSENT = object()


def bucket(used, minutes=ABSENT, reset=4102444800):
    value = {"usedPercent": used, "resetsAt": reset}
    if minutes is not ABSENT:
        value["windowDurationMins"] = minutes
    return value


@pytest.mark.parametrize(
    "primary, secondary, five, week",
    [
        (bucket(85, 10080), None, None, 85),
        (bucket(41, 10080), bucket(52, 300), 52, 41),
        (None, bucket(52, 300), 52, None),
        (bucket(52, 300), bucket(41, 10080), 52, 41),
        (bucket(52), bucket(41), 52, 41),  # 필드가 없으면 위치로 추정
        (bucket(52, None), bucket(41, None), 52, 41),
        (bucket(85, 10080), bucket(9), None, 85),  # 추정이 명시된 창을 덮거나 남은 칸으로 옮겨가지 않는다
        (bucket(9), bucket(52, 300), 52, None),
        (bucket(70, 43200), bucket(41, 10080), None, 41),
        (bucket(52, 300), bucket(41, 1440), 52, None),
        (bucket(52, "abc"), bucket(41, 10080), None, 41),
        (bucket(52, True), bucket(41, 10080), None, 41),
        (bucket(52, 300), bucket(99, 300), 52, None),
        (bucket(52, 300.0), bucket(41, 10080.0), 52, 41),
    ],
)
def test_windows_follow_duration(primary, secondary, five, week):
    usage = parse_codex_rate_limits({"rateLimits": {"primary": primary, "secondary": secondary}})
    assert (usage.five_hour_used_percent, usage.seven_day_used_percent) == (five, week)
    assert usage.error is None


@pytest.mark.parametrize(
    "minutes, five, week",
    [
        (285, 60, None), (299, 60, None), (301, 60, None), (315, 60, None),
        (9576, None, 60), (10079, None, 60), (10081, None, 60), (10584, None, 60),
    ],
)
def test_duration_within_five_percent_is_accepted(minutes, five, week):
    usage = parse_codex_rate_limits({"rateLimits": {"primary": bucket(60, minutes)}})
    assert (usage.five_hour_used_percent, usage.seven_day_used_percent) == (five, week)


@pytest.mark.parametrize("minutes", [0, 284, 316, 1440, 9575, 10585, 43200, float("nan"), float("inf")])
def test_duration_outside_five_percent_is_not_guessed(minutes):
    usage = parse_codex_rate_limits({"rateLimits": {"primary": bucket(60, minutes)}})
    assert usage.error == "한도 데이터 없음"


def test_reset_moves_with_its_window():
    usage = parse_codex_rate_limits(
        {"rateLimits": {"primary": bucket(41, 10080, 4103030400), "secondary": bucket(52, 300, 4102444800)}}
    )
    assert usage.five_hour_resets_at.timestamp() == 4102444800
    assert usage.seven_day_resets_at.timestamp() == 4103030400


def test_only_unknown_durations_is_no_data():
    usage = parse_codex_rate_limits({"rateLimits": {"primary": bucket(70, 43200), "secondary": None}})
    assert usage.error == "한도 데이터 없음"


def test_absent_window_keeps_its_row():
    usage = parse_codex_rate_limits({"rateLimits": {"primary": bucket(85, 10080), "secondary": None}})
    store = StateStore()
    store.update("codex", usage)
    card = build_service_card(store.get("codex"), usage.fetched_at, Thresholds(), store.stale_after)
    assert [(r.label, r.detail if r.kind != "value" else r.percent) for r in card.rows] == [
        ("5시간", "한도 데이터 없음"),
        ("주간", 85),
    ]
