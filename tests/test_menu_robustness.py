"""R3 접근성 트리, R4 누수, R5 격리, R7 플랜 폭, R8 열린 메뉴."""

from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("AppKit")
pytest.importorskip("rumps")

from AppKit import (  # noqa: E402
    NSApplication,
    NSBackingStoreBuffered,
    NSMakeRect,
    NSTextField,
    NSWindow,
    NSWindowStyleMaskBorderless,
)

from tests.helpers import sync_antigravity, NOW, claude, claude_error, codex, codex_error  # noqa: E402
from usage_tracker import main as app_main  # noqa: E402
from usage_tracker.menu_style import _callback_registry  # noqa: E402
from usage_tracker.menu_views import CARD_WIDTH, _BadgeView, footer_view, note_view, service_card_view  # noqa: E402
from usage_tracker.models import Thresholds  # noqa: E402
from usage_tracker.popover import CardNote, build_service_card  # noqa: E402
from usage_tracker.state import StateStore  # noqa: E402

T = Thresholds()
FAR = datetime(9999, 12, 31, 23, 59, tzinfo=timezone.utc)


@pytest.fixture
def app(monkeypatch):
    app = app_main.UsageTrackerApp()
    app.notifier.senders = [lambda _t, _m: None]
    sync_antigravity(app)
    return app


def items(app):
    menu = app.menu._menu
    return [menu.itemAtIndex_(i) for i in range(menu.numberOfItems())]


def text_of(item):
    view = item.view()
    if view is None:
        return str(item.title())
    return " ".join(str(s.stringValue()) for s in view.subviews() if s.isKindOfClass_(NSTextField))


def accessibility_tree(view):
    """창에 붙여 VoiceOver가 따라가는 순서(accessibilityChildren)로 실제 트리를 훑는다."""
    NSApplication.sharedApplication()
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 320, 420), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, True
    )
    window.setReleasedWhenClosed_(False)
    window.contentView().addSubview_(view)
    found = []

    def walk(element):
        for child in element.accessibilityChildren() or []:
            found.append((str(child.accessibilityRole()), str(child.accessibilityLabel()), str(child.accessibilityValue())))
            walk(child)

    walk(window.contentView())
    return found


# ---------------------------------------------------------------- R3


@pytest.mark.parametrize("badge", ["갱신 실패", "오래됨", "조회 실패", "조회 중"])
def test_summary_and_badge_are_in_accessibility_tree(badge):
    store = StateStore()
    now = NOW
    if badge in ("갱신 실패", "오래됨"):
        store.update("claude", claude(plan_type="max_5x"))
    if badge in ("갱신 실패", "조회 실패"):
        store.update("claude", claude_error())
    if badge == "오래됨":
        now = NOW + timedelta(hours=1)
    card = build_service_card(store.get("claude"), now, T, store.stale_after)
    tree = accessibility_tree(service_card_view(card))
    groups = [label for role, label, _ in tree if role == "AXGroup"]
    assert any(label.startswith("Claude") and badge in label for label in groups)
    assert any(role == "AXStaticText" and badge in (label, value) for role, label, value in tree)
    assert not any(role == "AXImage" for role, _, _ in tree)  # 장식 아이콘은 읽지 않는다


def test_menu_items_are_labelled_with_their_content(app):
    app.notifier.last_error = "RuntimeError"
    app._apply_results({"claude": claude(24, 41, plan_type="pro"), "codex": codex()})
    labels = [str(item.accessibilityLabel()) for item in items(app) if item.view() is not None]
    assert "info" not in [str(item.title()) for item in items(app)]
    assert any(t.startswith("Claude Pro") and "24% 사용" in t for t in labels)
    assert any("알림 사용 불가" in t for t in labels)
    assert any("자동 갱신" in t for t in labels)


def test_summary_does_not_widen_the_menu(app):
    """항목 제목은 뷰가 있어도 메뉴 폭 계산에 들어간다."""
    app.notifier.last_error = "RuntimeError"
    app._apply_results({"claude": claude(100, 100, plan_type="max_20x"), "codex": codex(100, 100, plan_type="team")})
    app._apply_results({"claude": claude_error(), "codex": codex_error()})
    assert app.menu._menu.size().width == CARD_WIDTH


def test_note_and_footer_are_in_accessibility_tree():
    for view, expected in ((footer_view("1분마다 자동 갱신"), "자동 갱신"), (note_view(CardNote("error", "알림 사용 불가")), "알림 사용")):
        assert any(expected in label or expected in value for _, label, value in accessibility_tree(view))


# ---------------------------------------------------------------- R4


@pytest.mark.parametrize("broken", ["service_card_view", "view_menu_item", "footer_view"])
def test_failure_after_the_first_card_does_not_leak(app, monkeypatch, broken):
    app._apply_results({"claude": claude(), "codex": codex()})
    real = getattr(app_main, broken)
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if broken == "service_card_view" and args[0].service == "claude":
            return real(*args, **kwargs)
        if broken == "view_menu_item" and len(calls) % 2:
            return real(*args, **kwargs)
        raise RuntimeError("뒤쪽 실패")

    monkeypatch.setattr(app_main, broken, flaky)
    app._render()
    baseline = len(_callback_registry())
    for _ in range(100):
        app._render()
    assert len(_callback_registry()) == baseline


# ---------------------------------------------------------------- R5


def test_bad_service_keeps_the_other_card(app):
    app._apply_results({"claude": claude(24, 41), "codex": codex(five_reset=FAR)})
    views = [text_of(item) for item in items(app) if item.view() is not None]
    assert any("Claude" in text and "24% 사용" in text for text in views)
    assert any("Codex" in text and "표시 오류" in text for text in map(text_of, items(app)))


def test_bad_first_service_keeps_the_second_card(app):
    app._apply_results({"claude": claude(five_reset=FAR), "codex": codex(52, 41)})
    views = [text_of(item) for item in items(app) if item.view() is not None]
    assert any("Codex" in text and "52% 사용" in text for text in views)


def test_bad_alert_does_not_swallow_the_other_services_alert(app):
    app._apply_results({"claude": claude(70, 10, five_reset=FAR), "codex": codex(70, 10)})
    sent = []
    app.notifier.senders = [lambda title, _message: sent.append(title)]
    app._apply_results({"claude": claude(85, 10, five_reset=FAR), "codex": codex(85, 10)})
    assert sent == ["Codex 5시간 사용량 80% 도달"]


# ---------------------------------------------------------------- R7


def header(plan, failed):
    store = StateStore()
    store.update("codex", codex(plan_type=plan))
    if failed:
        store.update("codex", codex_error())
    card = build_service_card(store.get("codex"), NOW, T, store.stale_after)
    subs = list(service_card_view(card).subviews())
    label = next(s for s in subs if s.isKindOfClass_(NSTextField) and str(s.stringValue()) == card.plan)
    return label, next((s for s in subs if s.isKindOfClass_(_BadgeView)), None)


def test_long_plan_uses_free_space():
    label, _ = header("enterprise_cbp_usage_based", False)
    assert label.frame().size.width >= label.fittingSize().width


def test_very_long_plan_stops_before_the_edge_or_badge():
    label, badge = header("self_serve_business_usage_based", False)
    assert badge is None
    assert label.frame().origin.x + label.frame().size.width == pytest.approx(286)
    label, badge = header("self_serve_business_usage_based", True)
    end = label.frame().origin.x + label.frame().size.width
    assert badge.frame().origin.x - 10 <= end <= badge.frame().origin.x


# ---------------------------------------------------------------- R8


def test_refresh_item_recovers_while_menu_is_open(app):
    app.refresher._spawn = lambda _work: None  # 실제 조회 없음
    app.refresh_now(None)
    menu = app.menu._menu
    menu.update()
    refresh = app._refresh_item
    assert refresh.title == app_main.REFRESHING_TITLE and not refresh._menuitem.isEnabled()

    app._menu_tracker.menuWillOpen_(menu)
    before = [(item, item.view()) for item in items(app)]
    app.refresher._finish(app.refresher._generation, {"claude": claude(33, 10), "codex": codex()})
    assert refresh.title == app_main.REFRESH_TITLE
    assert refresh.callback == app.refresh_now and refresh._menuitem.isEnabled()
    assert [(item, item.view()) for item in items(app)] == before  # 재구성 없음 = 강조 유지

    app._menu_tracker.menuDidClose_(menu)
    assert any("33% 사용" in text_of(item) for item in items(app))


def test_refresh_start_while_open_does_not_disable_the_highlighted_item(app):
    app.refresher._spawn = lambda _work: None
    menu = app.menu._menu
    app._menu_tracker.menuWillOpen_(menu)
    app._request_refresh()
    assert app._refresh_item.title == app_main.REFRESH_TITLE
    app._menu_tracker.menuDidClose_(menu)
    assert app._refresh_item.title == app_main.REFRESHING_TITLE
