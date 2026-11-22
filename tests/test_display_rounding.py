"""R6: 표시 숫자가 100%·경고·위험 경계를 넘어 반올림되지 않는다."""

import pytest

from tests.helpers import NOW, claude
from usage_tracker.alerts import Alert
from usage_tracker.models import Thresholds
from usage_tracker.popover import build_menu_lines, build_service_card, menubar_entries, menubar_tooltip, progress_bar
from usage_tracker.state import StateStore


@pytest.mark.parametrize(
    "value, thresholds, used, left",
    [
        (99.6, Thresholds(80, 90), 99, 1),
        (99.99999, Thresholds(80, 90), 99, 1),
        (79.6, Thresholds(80, 90), 79, 21),
        (89.5, Thresholds(80, 90), 89, 11),
        (64.7, Thresholds(65, 75), 64, 36),
        (29.0, Thresholds(80, 90), 29, 71),
        (0.4, Thresholds(80, 90), 0, 100),
        (100.0, Thresholds(80, 90), 100, 0),
        (130.7, Thresholds(80, 90), 130, 0),
    ],
)
def test_every_surface_shows_the_same_number(value, thresholds, used, left):
    from usage_tracker.main import alert_text

    store = StateStore()
    store.update("claude", claude(value, None))
    line = next(l.text for l in build_menu_lines(store, NOW, thresholds, 60) if l.kind == "metric")
    assert f"{used}% 사용" in line and f"{left}% 남음" in line.replace(" ", " ")
    assert f"5시간 {used}% 사용({left}% 남음)" in menubar_tooltip(store, NOW)
    if value < 100:
        assert menubar_entries(store, NOW, thresholds)[0].text == f"{used}%"

    alert = Alert("claude", "five_hour", "5시간", value, thresholds.warn, None)
    assert alert_text(alert, NOW)[1].startswith(f"현재 {used}% 사용")

    pytest.importorskip("AppKit")
    from AppKit import NSTextField

    from usage_tracker.menu_views import service_card_view

    card = build_service_card(store.get("claude"), NOW, thresholds, store.stale_after)
    view = service_card_view(card)
    shown = [str(s.stringValue()) for s in view.subviews() if s.isKindOfClass_(NSTextField)]
    assert f"{used}% 사용" in shown and f"{left}% 남음" in shown
    assert f"5시간 {used}% 사용, {left}% 남음" in str(view.accessibilityLabel())


def test_text_bar_is_full_only_when_exhausted():
    assert progress_bar(99.6).endswith("▒")
    assert progress_bar(100) == "█" * 10
