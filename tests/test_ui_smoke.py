"""AppKit/rumps로 실제 메뉴 항목과 메뉴바 제목을 만들어 보는 스모크 테스트(앱 루프는 돌리지 않음)."""

from datetime import timedelta

import pytest

pytest.importorskip("AppKit")
pytest.importorskip("rumps")

from tests.helpers import NOW, claude, codex, codex_error  # noqa: E402
from usage_tracker.models import Thresholds  # noqa: E402
from usage_tracker.popover import build_menu_lines, menubar_entries  # noqa: E402
from usage_tracker.state import StateStore  # noqa: E402

T = Thresholds()


def sample_store():
    store = StateStore()
    store.update("claude", claude(24, 85))
    store.update("codex", codex(24, 41, plan_type="team"))  # 같은 퍼센트 문구가 겹쳐도 사라지면 안 됨
    store.update("codex", codex_error(at=NOW + timedelta(minutes=1)))
    return store


def shown_titles(menu):
    return [str(item._menuitem.attributedTitle().string()) for item in menu.values() if hasattr(item, "title")]


def test_menu_keeps_duplicate_text_lines():
    from rumps.rumps import Menu

    from usage_tracker.menu_style import menu_item_for_line, set_menu_items

    lines = build_menu_lines(sample_store(), NOW + timedelta(minutes=1), T, 60)
    texts = [line.text for line in lines if line.kind != "separator"]
    assert len(set(texts)) < len(texts)  # 두 서비스의 "5시간 24% 사용 …" 줄이 같음

    menu = Menu()
    set_menu_items(menu, [(f"line-{i}", menu_item_for_line(line)) for i, line in enumerate(lines)])
    assert len(menu) == len(lines)
    native = [str(menu._menu.itemAtIndex_(i).title()) for i in range(menu._menu.numberOfItems())]
    assert [t for t in native if t] == texts


def test_menubar_attributed_title_builds():
    from usage_tracker.menubar_display import build_menubar_attributed_title

    entries = menubar_entries(sample_store(), NOW + timedelta(minutes=1), T)
    title = build_menubar_attributed_title(entries)
    text = str(title.string())
    assert "85%" in text and "41%" in text  # 각 서비스의 5시간·주간 중 높은 값
    assert text.index("85%") < text.index("41%")  # Claude → Codex
    assert "🟢" not in text


def test_app_applies_results_without_run_loop(monkeypatch):
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *_a, **_k: True)
    from usage_tracker import main as app_main

    app = app_main.UsageTrackerApp()
    notified = []
    monkeypatch.setattr(app_main.rumps, "notification", lambda **kw: notified.append(kw))

    app._apply_results({"claude": claude(70, 10), "codex": codex_error()})
    app._apply_results({"claude": claude(85, 10), "codex": codex_error()})

    native = native_titles(app)
    claude_card = next(i for i, t in enumerate(native) if t.startswith("Claude"))
    codex_card = next(i for i, t in enumerate(native) if t.startswith("Codex"))
    assert claude_card < codex_card
    assert "85% 사용" in native[claude_card] and "5시간" in native[claude_card]
    assert "조회 실패" in native[codex_card]
    assert app_main.REFRESH_TITLE in native
    assert "종료" in native
    assert not any("█" in t or "▒" in t for t in native)  # 글자 막대 대신 카드 뷰
    assert [n["title"] for n in notified] == ["Claude 5시간 사용량 80% 도달"]
    assert app.title  # 루프 시작 전이라 문자열 대체 제목 사용
    assert notified[0]["message"].startswith("현재 85% 사용")


def test_refreshing_state_disables_refresh_and_recovers(monkeypatch):
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *_a, **_k: True)
    from usage_tracker import main as app_main

    app = app_main.UsageTrackerApp()
    started = []
    app.refresher._spawn = started.append  # 실제 조회 없이 '진행 중' 상태만 만든다
    app.refresh_now(None)
    app.refresh_now(None)  # 겹친 요청은 무시
    assert len(started) == 1
    assert app._refresh_item.title == app_main.REFRESHING_TITLE
    assert app._refresh_item.callback is None

    app.refresher._finish(app.refresher._generation, {"claude": claude(), "codex": codex()})
    assert app._refresh_item.title == app_main.REFRESH_TITLE
    assert app._refresh_item.callback is not None


def make_app(monkeypatch):
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *_a, **_k: True)
    from usage_tracker import main as app_main

    app = app_main.UsageTrackerApp()
    app.notifier.spawn = lambda fn: fn()  # 테스트에선 동기 실행
    app.notifier.dispatch = lambda fn: fn()
    return app_main, app


def view_text(view) -> str:
    """카드 뷰 안의 글자를 모은다."""
    parts = []
    if hasattr(view, "stringValue") and view.isKindOfClass_(__import__("AppKit").NSTextField):
        parts.append(str(view.stringValue()))
    for sub in view.subviews():
        text = view_text(sub)
        if text:
            parts.append(text)
    return " ".join(parts)


def native_titles(app):
    """메뉴 항목별로 보이는 글자: 뷰 항목은 뷰 안의 글자, 아니면 제목."""
    menu = app.menu._menu
    titles = []
    for i in range(menu.numberOfItems()):
        item = menu.itemAtIndex_(i)
        view = item.view()
        if view is not None:
            label = view.accessibilityLabel()
            titles.append(view_text(view) + (f" | {label}" if label else ""))
        else:
            titles.append(str(item.title()))
    return titles


def test_notification_unavailable_shows_menu_line_and_test_item(monkeypatch):
    app_main, app = make_app(monkeypatch)

    def fails(title, message):
        raise RuntimeError("no Info.plist")

    app.notifier.senders = [fails, fails]
    assert app_main.TEST_NOTIFICATION_TITLE in native_titles(app)
    app.send_test_notification(None)
    assert any("알림 사용 불가" in t for t in native_titles(app))

    sent = []
    app.notifier.senders = [lambda t, m: sent.append(t)]
    app.send_test_notification(None)
    assert sent == ["Usage Tracker 알림 테스트"]
    assert not any("알림 사용 불가" in t for t in native_titles(app))


def test_reset_alert_text():
    from usage_tracker import main as app_main
    from usage_tracker.alerts import Alert

    title, message = app_main.alert_text(Alert("claude", "five_hour", "5시간", 3, 0, None, kind="reset"), NOW)
    assert title == "Claude 5시간 한도 리셋 — 다시 사용 가능"


def test_wake_refresh_is_delayed(monkeypatch):
    _, app = make_app(monkeypatch)
    scheduled = []
    app._call_later = lambda delay, fn: scheduled.append((delay, fn))
    started = []
    app.refresher._spawn = started.append
    app._on_wake()
    assert started == [] and scheduled[0][0] == 5
    scheduled[0][1]()
    assert len(started) == 1


def test_menu_rebuild_is_deferred_while_open(monkeypatch):
    _, app = make_app(monkeypatch)
    assert app.menu._menu.delegate() is app._menu_tracker
    app._menu_tracker.menuWillOpen_(app.menu._menu)
    before = native_titles(app)
    app._apply_results({"claude": claude(33, 10), "codex": codex()})
    assert native_titles(app) == before  # 열려 있는 동안 그대로
    app._menu_tracker.menuDidClose_(app.menu._menu)
    assert any("33% 사용" in t for t in native_titles(app))


def test_repeated_renders_do_not_grow_callback_registry():
    from rumps.rumps import Menu

    from usage_tracker.menu_style import _callback_registry, menu_item_for_line, set_menu_items

    clicks = []
    import rumps

    fixed = rumps.MenuItem("↻ refresh", callback=lambda _s: clicks.append(1))
    lines = build_menu_lines(sample_store(), NOW + timedelta(minutes=1), T, 60)
    menu = Menu()

    def render():
        items = [(f"line-{i}", menu_item_for_line(line)) for i, line in enumerate(lines)]
        items.append(("refresh", fixed))
        set_menu_items(menu, items)

    registry = _callback_registry()
    render()
    baseline = len(registry)
    for _ in range(100):
        render()
    assert len(registry) == baseline  # 예전: +1100
    assert len(menu) == len(lines) + 1
    # 재사용 항목의 콜백은 계속 등록돼 있어야 한다
    assert registry[fixed._menuitem][1] is fixed.callback
    fixed.callback(None)
    assert clicks == [1]


def test_app_render_cycles_keep_registry_flat(monkeypatch):
    from usage_tracker.menu_style import _callback_registry

    _, app = make_app(monkeypatch)
    registry = _callback_registry()
    app._apply_results({"claude": claude(), "codex": codex()})  # 줄 수가 같은 상태에서 기준을 잡는다
    baseline = len(registry)
    for _ in range(50):
        app._apply_results({"claude": claude(), "codex": codex()})
    assert len(registry) == baseline
    assert registry[app._refresh_item._menuitem][1] == app.refresh_now


def test_card_view_failure_falls_back_to_text_menu(monkeypatch):
    app_main, app = make_app(monkeypatch)

    def broken(*_a, **_k):
        raise RuntimeError("AppKit view failed")

    monkeypatch.setattr(app_main, "service_card_view", broken)
    app._apply_results({"claude": claude(24, 41), "codex": codex()})
    native = native_titles(app)
    assert "Claude" in native  # 텍스트 메뉴로 대체
    assert any("24% 사용" in t for t in native)


def test_action_items_have_symbols_and_no_emoji(monkeypatch):
    app_main, app = make_app(monkeypatch)
    for item in (app._refresh_item, app._test_item, app._settings_item, app._quit_item):
        assert item._menuitem.image() is not None
        assert not any(ch in item.title for ch in "↻🔔⚙")


def test_card_views_render_for_every_state():
    from AppKit import NSApplication

    from usage_tracker.menu_views import service_card_view
    from usage_tracker.popover import build_service_card

    NSApplication.sharedApplication()
    store = StateStore()
    states = [store.get("claude")]  # 조회 중
    failed = StateStore()
    failed.update("codex", codex_error())
    states.append(failed.get("codex"))
    states.append(sample_store().get("codex"))  # 이전 값 + 오류
    odd = StateStore()
    odd.update("claude", claude(float("nan"), 130))
    states.append(odd.get("claude"))
    for state in states:
        card = build_service_card(state, NOW + timedelta(minutes=1), T, store.stale_after)
        view = service_card_view(card)
        height = view.frame().size.height
        assert 20 < height < 400
        rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
        view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)  # 실제로 그려 본다
        assert view.accessibilityLabel()
