from datetime import timedelta

from tests.helpers import NOW, claude, claude_error, codex, codex_error
from usage_tracker.models import StatusLevel, Thresholds
from usage_tracker.popover import (
    build_detail_text,
    build_menu_lines,
    format_duration,
    format_local_time,
    format_reset,
    menubar_entries,
    menubar_fallback_title,
    menubar_tooltip,
    progress_bar,
    progress_bar_parts,
)
from usage_tracker.state import StateStore

T = Thresholds(80, 90)
CC = ("claude", "codex")  # 메뉴바에 Claude·Codex만 고른 경우


def store_with(**results):
    store = StateStore()
    for service, usage in results.items():
        store.update(service, usage)
    return store


def texts(store, now=NOW, refreshing=False):
    return [line.text for line in build_menu_lines(store, now, T, 60, refreshing)]


def test_format_duration():
    assert format_duration(3661) == "1시간 1분"
    assert format_duration(4 * 86400 + 8 * 3600) == "4일 8시간"
    assert format_duration(30) == "1분 미만"


def test_progress_bar():
    assert progress_bar(50, width=4) == "██▒▒"
    filled, empty = progress_bar_parts(50, width=4)
    assert filled + empty == progress_bar(50, width=4)
    assert progress_bar(150, width=4) == "████"


def test_reset_countdown_uses_current_time_not_fetch_time():
    reset = NOW + timedelta(hours=3)
    assert format_reset(reset, NOW).startswith("3시간 후 리셋")
    later = NOW + timedelta(hours=1, minutes=30)
    assert format_reset(reset, later).startswith("1시간 30분 후 리셋")
    assert format_local_time(reset) in format_reset(reset, later)
    assert "리셋됨" in format_reset(reset, NOW + timedelta(hours=4))
    assert format_reset(None, NOW) == "리셋 시각 정보 없음"


def test_menu_order_is_claude_then_codex_without_cursor():
    store = store_with(codex=codex(plan_type="team"), claude=claude())
    lines = texts(store)
    headers = [line.text for line in build_menu_lines(store, NOW, T, 60) if line.kind == "header"]
    assert headers[:2] == ["Claude", "Codex Team"]
    assert headers[2:] == ["Antigravity Gemini  ·  조회 중…", "Antigravity Claude·GPT  ·  조회 중…"]
    joined = "\n".join(lines)
    assert "Cursor" not in joined


def test_menu_shows_each_metric_once_with_used_remaining_and_reset():
    store = store_with(claude=claude(24, 41), codex=codex(52, 10))
    lines = build_menu_lines(store, NOW, T, 60)
    metrics = [l for l in lines if l.kind == "metric"]
    assert len(metrics) == 4  # 서비스 2 × (5시간, 주간) — 요약/상세 중복 없음
    claude_five = metrics[0].text
    assert "5시간" in claude_five and "24% 사용" in claude_five and "76% 남음" in claude_five
    assert "█" in claude_five
    resets = [l.text for l in lines if l.kind == "reset"]
    assert len(resets) == 4
    assert "2시간 후 리셋" in resets[0]


def test_metric_levels_follow_configured_thresholds():
    store = store_with(claude=claude(85, 95))
    metrics = [l for l in build_menu_lines(store, NOW, T, 60) if l.kind == "metric"]
    assert [m.level for m in metrics] == [StatusLevel.YELLOW, StatusLevel.RED]
    metrics = [l for l in build_menu_lines(store, NOW, Thresholds(50, 99), 60) if l.kind == "metric"]
    assert [m.level for m in metrics] == [StatusLevel.YELLOW, StatusLevel.YELLOW]


def test_missing_limit_data_is_not_shown_as_zero_percent():
    store = store_with(codex=codex(40, None))
    joined = "\n".join(texts(store))
    assert "한도 데이터 없음" in joined
    assert "\u20070% 사용" not in joined and " 0% 사용" not in joined
    metrics = [l for l in build_menu_lines(store, NOW, T, 60) if l.kind == "metric"]
    assert [m.percent for m in metrics] == [40]


def test_first_failure_shows_message_not_zero():
    store = store_with(claude=claude_error("로그인 필요: 터미널에서 `claude login` 실행"))
    lines = texts(store)
    joined = "\n".join(lines)
    assert "Claude  ·  조회 실패" in lines
    assert "claude login" in joined
    assert "0%" not in joined.split("Codex")[0]


def test_failure_after_success_keeps_values_and_last_success_time():
    store = store_with(codex=codex(52, 41, at=NOW))
    later = NOW + timedelta(minutes=3)
    store.update("codex", codex_error(at=later))
    lines = build_menu_lines(store, later, T, 60)
    joined = "\n".join(l.text for l in lines)
    assert "Codex  ·  조회 실패 · 이전 값" in joined
    assert "52% 사용" in joined
    assert "시간 초과" in joined
    assert f"마지막 정상 조회 {format_local_time(NOW)} (3분 전)" in joined
    assert all(l.dimmed for l in lines if l.kind == "metric" and l.service == "codex")


def test_stale_values_are_marked():
    store = store_with(claude=claude(at=NOW))
    later = NOW + timedelta(minutes=10)
    joined = "\n".join(texts(store, later))
    assert "Claude  ·  오래된 값" in joined
    assert "마지막 정상 조회" in joined


def test_weekly_limit_first_is_highlighted():
    store = store_with(claude=claude(20, 85))
    alerts = [l for l in build_menu_lines(store, NOW, T, 60) if l.kind == "alert"]
    assert [a.text for a in alerts] == ["⚠ 주간 한도가 먼저 소진될 수 있습니다"]


def test_exhausted_limit_is_highlighted_with_reset():
    store = store_with(codex=codex(30, 100))
    alerts = [l for l in build_menu_lines(store, NOW, T, 60) if l.kind == "alert"]
    assert len(alerts) == 1
    assert alerts[0].text.startswith("⛔ 주간 한도 소진 — 5일 후 다시 사용 가능")
    assert alerts[0].level == StatusLevel.RED


def test_footer_shows_refreshing_state():
    store = store_with(claude=claude())
    assert texts(store, refreshing=True)[-1].startswith("새로고침 중…")
    store.update_all({}, at=NOW)
    assert texts(store)[-1] == f"확인 {format_local_time(NOW)} · 1분마다 자동 갱신"


def test_menubar_shows_both_services_in_order_even_on_failure():
    store = store_with(codex=codex_error(), claude=claude(24, 41))
    entries = menubar_entries(store, NOW, T, CC)
    assert [(e.service, e.text) for e in entries] == [("claude", "24%"), ("codex", "⚠")]
    assert menubar_fallback_title(entries) == "Cl 24%  Co ⚠"


def test_menubar_shows_five_hour_even_if_weekly_is_higher():
    store = store_with(claude=claude(10, 92), codex=codex(85, 20))
    entries = menubar_entries(store, NOW, T, CC)
    assert [e.text for e in entries] == ["10%", "85%"]
    assert [e.level for e in entries] == [StatusLevel.GREEN, StatusLevel.YELLOW]
    assert not any(e.dimmed for e in entries)


def test_menubar_dims_error_and_stale_values():
    store = store_with(claude=claude(at=NOW), codex=codex(at=NOW))
    store.update("codex", codex_error(at=NOW + timedelta(minutes=1)))
    entries = menubar_entries(store, NOW + timedelta(minutes=1), T, CC)
    assert [(e.text, e.dimmed) for e in entries] == [("24%", False), ("52%", True)]
    entries = menubar_entries(store, NOW + timedelta(minutes=30), T, CC)
    assert entries[0].dimmed


def test_menubar_loading_state():
    entries = menubar_entries(StateStore(), NOW, T)
    assert [e.text for e in entries] == ["…", "…", "…", "…"]  # 고르지 않으면 모든 서비스


def test_tooltip_explains_services_and_meaning():
    store = store_with(claude=claude(24, 41), codex=codex_error())
    tip = menubar_tooltip(store, NOW, refreshing=True)
    assert "Claude: 5시간 24% 사용(76% 남음), 주간 41% 사용(59% 남음)" in tip
    assert "Codex: 조회 실패" in tip
    assert "5시간 한도 사용률" in tip
    assert "새로고침 중" in tip


def test_build_detail_text_smoke():
    text = build_detail_text(store_with(claude=claude(), codex=codex()), NOW, T)
    assert text.index("Claude") < text.index("Codex")


def test_expired_window_shows_waiting_not_old_value():
    """재현: 5시간 100%(리셋 +1시간) 후 +2시간에 조회 실패 → 예전엔 '100%'와 '⛔ 소진'이 남음."""
    store = store_with(codex=codex(100, 30, five_reset=NOW + timedelta(hours=1)))
    later = NOW + timedelta(hours=2)
    store.update("codex", codex_error(at=later))
    lines = build_menu_lines(store, later, T, 60)
    joined = "\n".join(l.text for l in lines)
    assert "5시간   리셋됨 · 새 값 대기" in joined
    assert "⛔" not in joined
    assert not any(l.kind == "metric" and l.percent == 100 for l in lines)
    entry = menubar_entries(store, later, T)[1]
    assert entry.text == "—"  # 5시간 창이 리셋되어 새 값 대기(주간 값으로 대신하지 않음)
    assert "5시간 리셋됨(새 값 대기)" in menubar_tooltip(store, later)


def test_expired_while_ok_is_also_excluded():
    store = store_with(claude=claude(100, 100, five_reset=NOW + timedelta(minutes=5),
                                     week_reset=NOW + timedelta(minutes=10)))
    later = NOW + timedelta(minutes=11)
    assert [e.text for e in menubar_entries(store, later, T)][0] == "—"


def test_exhausted_menubar_shows_countdown():
    store = store_with(
        claude=claude(100, 40, five_reset=NOW + timedelta(hours=1, minutes=20)),
        codex=codex(20, 100, week_reset=NOW + timedelta(minutes=35)),
    )
    entries = menubar_entries(store, NOW, T, CC)
    assert [e.text for e in entries] == ["⛔1:20", "⛔35m"]
    tip = menubar_tooltip(store, NOW)
    assert "한도 소진, 1시간 20분 후 리셋" in tip


def test_short_countdown_format():
    from usage_tracker.popover import format_short_countdown

    assert format_short_countdown(80 * 60) == "1:20"
    assert format_short_countdown(35 * 60) == "35m"
    assert format_short_countdown(20) == "1m"
    assert format_short_countdown(2 * 86400 + 3 * 3600) == "2d3h"


def test_inf_and_nan_stored_values_do_not_break_menu():
    store = StateStore()
    bad = claude(float("nan"), float("inf"))
    store.update("claude", bad)
    lines = build_menu_lines(store, NOW, T, 60)
    assert "한도 데이터 없음" in "\n".join(l.text for l in lines)
    assert [e.text for e in menubar_entries(store, NOW, T, CC)][0] == "—"


def test_one_service_display_error_does_not_break_other(monkeypatch):
    import usage_tracker.popover as popover

    original = popover.build_service_lines

    def flaky(state, *args):
        if state.service == "claude":
            raise ValueError("boom")
        return original(state, *args)

    monkeypatch.setattr(popover, "build_service_lines", flaky)
    store = store_with(claude=claude(), codex=codex())
    joined = "\n".join(l.text for l in build_menu_lines(store, NOW, T, 60))
    assert "Claude  ·  표시 오류" in joined
    assert "52% 사용" in joined


def test_notification_unavailable_line():
    store = store_with(claude=claude())
    lines = build_menu_lines(store, NOW, T, 60, notification_error="RuntimeError")
    assert any("알림 사용 불가" in l.text for l in lines)
    assert not any("알림 사용 불가" in l.text for l in build_menu_lines(store, NOW, T, 60))



def test_service_card_matches_menu_rules():
    from usage_tracker.popover import build_service_card

    store = store_with(codex=codex(52, 100, plan_type="team", at=NOW))
    later = NOW + timedelta(minutes=3)
    store.update("codex", codex_error(at=later))
    card = build_service_card(store.get("codex"), later, T, store.stale_after)
    assert (card.name, card.plan, card.badge, card.dimmed) == ("Codex", "Team", "갱신 실패", True)
    assert [(r.label, r.kind, r.percent) for r in card.rows] == [("5시간", "value", 52), ("주간", "value", 100)]
    assert card.rows[1].level == StatusLevel.RED
    kinds = [n.kind for n in card.notes]
    assert kinds == ["alert", "error", "info"]
    assert card.notes[0].text.startswith("주간 한도 소진 · ") and card.notes[0].text.endswith("후 다시 사용 가능")
    assert "⛔" not in card.notes[0].text


def test_service_card_missing_and_expired_rows():
    from usage_tracker.popover import build_service_card

    store = store_with(claude=claude(None, 40, week_reset=NOW + timedelta(minutes=1)))
    card = build_service_card(store.get("claude"), NOW + timedelta(minutes=2), T, store.stale_after)
    assert [(r.kind, r.detail) for r in card.rows] == [
        ("missing", "한도 데이터 없음"),
        ("expired", "리셋됨 · 새 값 대기"),
    ]
    loading = build_service_card(StateStore().get("codex"), NOW, T, StateStore().stale_after)
    assert loading.badge == "조회 중" and loading.rows == ()


def test_menubar_weekly_exhausted_overrides_five_hour():
    store = store_with(claude=claude(10, 100, week_reset=NOW + timedelta(hours=3)))
    entry = menubar_entries(store, NOW, T, CC)[0]
    assert entry.text.startswith("⛔")
    assert entry.level == StatusLevel.RED
