"""팝오버 패널: 카드 구성, 버튼 동작, 상태바 연결."""

from dataclasses import replace
from datetime import timedelta

import pytest
from AppKit import NSApplication, NSButton, NSProgressIndicator, NSStatusBar, NSTextField

from tests.helpers import NOW, antigravity, claude, codex, codex_error
from usage_tracker.models import Thresholds
from usage_tracker.panel import (
    PanelActions,
    PanelCard,
    PanelController,
    PanelData,
    build_panel_view,
    split_reset_detail,
)
from usage_tracker.popover import CardNote, build_service_card
from usage_tracker.state import StateStore

T = Thresholds(80, 90)


@pytest.fixture(autouse=True)
def nsapp():
    NSApplication.sharedApplication()


def walk(view):
    yield view
    for sub in view.subviews():
        yield from walk(sub)


def texts(view):
    return [v.stringValue() for v in walk(view) if isinstance(v, NSTextField)]


def buttons(view):
    return {str(b.toolTip()): b for b in walk(view) if isinstance(b, NSButton) and b.toolTip()}


def make_actions(calls):
    return PanelActions(
        refresh=lambda: calls.append("refresh"),
        toggle_menubar=lambda s: calls.append(("menubar", s)),
        more_items=lambda: [("종료", lambda: calls.append("quit"), "q")],
    )


def card(service="claude", usage=None, *, menubar_on=True, can_toggle=True):
    store = StateStore()
    store.update(service, usage or replace(claude(62, 17, plan_type="max_5x"), account="me@example.com"))
    built = build_service_card(store.get(service), NOW, T, timedelta(minutes=10))
    return PanelCard(built, menubar_on=menubar_on, can_toggle=can_toggle)


def test_split_reset_detail():
    assert split_reset_detail("2시간 후 리셋 · 14:00") == ("2시간 후 리셋", "14:00")
    assert split_reset_detail("리셋 시각 미확인") == ("리셋 시각 미확인", "")


def test_panel_shows_big_percents_account_and_reset_times():
    calls = []
    data = PanelData("확인 12:00 · 1분마다 자동 갱신", False, (card(),))
    view, bars = build_panel_view(data, make_actions(calls))
    shown = texts(view)
    assert "62%" in shown and "17%" in shown
    assert "me@example.com" in shown and "Claude" in shown
    assert any("후 리셋" in t for t in shown)
    assert len(bars) == 2 and bars[0].fraction == pytest.approx(0.62)
    assert 100 < view.frame().size.height < 400


def test_buttons_call_actions():
    calls = []
    view, _ = build_panel_view(PanelData("", False, (card(),)), make_actions(calls))
    found = buttons(view)
    found["지금 새로고침 (⌘R)"].performClick_(None)
    found["메뉴바에서 숨기기"].performClick_(None)
    assert calls == ["refresh", ("menubar", "claude")]
    assert not any("계정 전환" in tip for tip in found)


def test_last_menubar_service_pin_is_disabled():
    view, _ = build_panel_view(PanelData("", False, (card(can_toggle=False),)), make_actions([]))
    pin = buttons(view)["메뉴바에 하나는 남아 있어야 해요"]
    assert not pin.isEnabled()


def test_refreshing_shows_spinner_instead_of_button():
    view, _ = build_panel_view(PanelData("새로고침 중…", True, (card(),)), make_actions([]))
    assert any(isinstance(v, NSProgressIndicator) for v in walk(view))
    assert "지금 새로고침 (⌘R)" not in buttons(view)


def test_shortcuts_from_more_items():
    calls = []
    view, _ = build_panel_view(PanelData("", False, (card(),)), make_actions(calls))
    assert set(view.shortcuts) == {"r", "q"}
    view.shortcuts["q"]()
    assert calls == ["quit"]


def test_failed_and_broken_cards_and_notes_render():
    failed = card("codex", codex_error())
    data = PanelData("", False, (failed,), (CardNote("info", "안내"),), ("Antigravity Gemini",))
    view, bars = build_panel_view(data, make_actions([]))
    shown = texts(view)
    assert bars == []
    assert "Antigravity Gemini: 표시 오류" in shown and "안내" in shown
    assert "계정 정보 없음" not in shown  # 계정을 모르면 줄을 그리지 않는다


def test_controller_attaches_to_status_item_and_builds_content():
    item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
    try:
        calls = []
        controller = PanelController(
            lambda: (PanelData("", False, (card(), card("codex", replace(codex(), account="x@y.z")))),
                     make_actions(calls)),
            lambda: None,
        )
        controller.attach(item)
        assert item.menu() is None
        assert item.button().action() == "perform:"
        bars = controller._update_content()
        assert len(bars) == 4
        assert controller._popover.contentSize().height > 200
        assert not controller.shown
    finally:
        NSStatusBar.systemStatusBar().removeStatusItem_(item)


def test_app_panel_content_maps_services(monkeypatch):
    from tests.test_ui_smoke import make_app

    app_main, app = make_app(monkeypatch)
    app._apply_results({
        "claude": claude(24, 10), "codex": codex(52, 10),
        "antigravity_gemini": antigravity(30, 5), "antigravity_3p": antigravity(7, 1),
    })
    data, actions = app._panel_content()
    assert [c.card.service for c in data.cards] == ["claude", "codex", "antigravity_gemini", "antigravity_3p"]
    assert all(c.menubar_on and c.can_toggle for c in data.cards)
    actions.toggle_menubar("codex")
    assert not app.preferences.menubar_visible("codex")
    titles = [t for t, _, _ in actions.more_items()]
    assert titles == [app_main.TEST_NOTIFICATION_TITLE, app_main.SETTINGS_TITLE, "-", app_main.QUIT_TITLE]


def test_app_payload_and_panel_actions(monkeypatch):
    import json

    from tests.test_ui_smoke import make_app

    app_main, app = make_app(monkeypatch)
    app._apply_results({"claude": claude(24, 10), "codex": codex(52, 10)})
    payload = app._panel_payload()
    json.dumps(payload, ensure_ascii=False)
    assert [c["id"] for c in payload["cards"]][:2] == ["claude", "codex"]
    assert any("알림 기준" in line for line in payload["settings"]["info"])

    calls = []
    monkeypatch.setattr(app, "refresh_now", lambda s: calls.append("refresh"))
    monkeypatch.setattr(app, "send_test_notification", lambda s: calls.append("test"))
    monkeypatch.setattr(app, "quit_app", lambda s: calls.append("quit"))
    for action in (
        {"type": "refresh"}, {"type": "switchAccount", "provider": "codex"},
        {"type": "switchProfile", "provider": "codex", "email": "a@x.com"}, {"type": "testNotification"},
        {"type": "toggleMenubar", "service": "codex"}, {"type": "toggleMenubar", "service": "nope"},
        {"type": "quit"}, {"type": "unknown"},
    ):
        app._on_panel_action(action)
    assert calls == ["refresh", "test", "quit"]  # 계정 전환 동작은 더 이상 받지 않는다
    assert not app.preferences.menubar_visible("codex")
