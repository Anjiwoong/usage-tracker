"""AppKit/rumps로 실제 메뉴 항목과 메뉴바 제목을 만들어 보는 스모크 테스트(앱 루프는 돌리지 않음)."""
from dataclasses import replace
from datetime import timedelta

import pytest

pytest.importorskip("AppKit")
pytest.importorskip("rumps")

from tests.helpers import NOW, claude, codex, codex_error, sync_antigravity  # noqa: E402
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
    assert text.count("24%") == 2  # 각 서비스의 5시간 값
    assert [e.service for e in entries] == ["claude", "codex", "antigravity_gemini", "antigravity_3p"]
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
    sync_antigravity(app)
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
    sync_antigravity(app)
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
    with_account = StateStore()
    with_account.update("claude", replace(claude(), account="a-very-long-address@example.com"))
    states.append(with_account.get("claude"))
    for state in states:
        card = build_service_card(state, NOW + timedelta(minutes=1), T, store.stale_after)
        view = service_card_view(card)
        height = view.frame().size.height
        assert 20 < height < 400
        rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
        view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)  # 실제로 그려 본다
        assert view.accessibilityLabel()


def test_menubar_selection_submenu_toggles_and_persists(monkeypatch):
    from tests.helpers import antigravity
    from usage_tracker.preferences import load_preferences

    app_main, app = make_app(monkeypatch)
    assert app_main.MENUBAR_SELECT_TITLE in native_titles(app)
    choices = app._menubar_choices
    assert list(choices) == ["claude", "codex", "antigravity_gemini", "antigravity_3p"]
    assert all(choice.state == 1 for choice in choices.values())  # 기본: 모두 표시

    app._apply_results({
        "claude": claude(24, 10), "codex": codex(52, 10),
        "antigravity_gemini": antigravity(30, 5), "antigravity_3p": antigravity(7, 1),
    })
    assert app.title == "Cl 24%  Co 52%  AG 30%  AC 7%"

    app.toggle_menubar_service(choices["codex"])
    app.toggle_menubar_service(choices["antigravity_3p"])
    assert app.title == "Cl 24%  AG 30%"
    assert choices["codex"].state == 0 and choices["claude"].state == 1
    assert load_preferences().menubar_services() == ("claude", "antigravity_gemini")
    # 메뉴의 카드는 메뉴바 선택과 상관없이 모두 보인다
    assert any(t.startswith("Codex") for t in native_titles(app))

    # 마지막 하나는 끌 수 없다
    app.toggle_menubar_service(choices["claude"])
    app.toggle_menubar_service(choices["antigravity_gemini"])
    assert app.title == "AG 30%"
    assert choices["antigravity_gemini"].state == 1

    # 다음 실행에도 유지
    _, again = make_app(monkeypatch)
    assert again.preferences.menubar_services() == ("antigravity_gemini",)
    assert again._menubar_choices["claude"].state == 0


def test_refresh_now_forces_antigravity_rerun(monkeypatch):
    _, app = make_app(monkeypatch)
    app.refresher._spawn = lambda _fn: None
    app.antigravity_refresher._spawn = lambda _fn: None
    app.antigravity._cached = {"x": None}
    app.antigravity._cached_at = 10**9
    allowed = []
    for fetch in app.antigravity_fetches.values():
        monkeypatch.setattr(fetch, "allow_next", lambda: allowed.append(1))
    app.refresh_now(None)
    assert app.antigravity._cached_at == float("-inf")
    assert len(allowed) == 2


def test_menubar_title_tags_antigravity_groups():
    from tests.helpers import antigravity
    from usage_tracker.menubar_display import EMPTY_TITLE, build_menubar_attributed_title

    store = StateStore()
    store.update("antigravity_gemini", antigravity(30, 5))
    store.update("antigravity_3p", antigravity(7, 1))
    entries = menubar_entries(store, NOW, T, ("antigravity_gemini", "antigravity_3p"))
    text = str(build_menubar_attributed_title(entries).string())
    assert " G 30%" in text and " CG 7%" in text
    assert str(build_menubar_attributed_title([]).string()) == EMPTY_TITLE


def test_antigravity_card_builds():
    from tests.helpers import antigravity
    from usage_tracker.menu_views import service_card_view
    from usage_tracker.popover import build_service_card

    store = StateStore()
    store.update("antigravity_3p", antigravity(100, 40, five_reset=NOW + timedelta(minutes=30)))
    card = build_service_card(store.get("antigravity_3p"), NOW, T, store.stale_after)
    assert card.name == "Antigravity Claude·GPT" and card.plan is None
    assert any("한도 소진" in note.text for note in card.notes)
    view = service_card_view(card)
    assert "Antigravity Claude·GPT" in view_text(view)


def test_missing_agy_hides_antigravity_until_installed(monkeypatch):
    from tests.helpers import antigravity
    from usage_tracker.antigravity_fetcher import NOT_INSTALLED_MESSAGE
    from usage_tracker.popover import UNAVAILABLE_NOTE
    from usage_tracker.refresh import error_usage

    _, app = make_app(monkeypatch)
    missing = {s: error_usage(s, NOT_INSTALLED_MESSAGE) for s in ("antigravity_gemini", "antigravity_3p")}
    app._apply_results({"claude": claude(24, 10), "codex": codex(52, 10), **missing})
    assert app.title == "Cl 24%  Co 52%"  # ⚠ 두 개를 늘어놓지 않는다
    titles = native_titles(app)
    assert not any(t.startswith(("Antigravity Gemini", "Antigravity Claude")) for t in titles)  # 카드 없음
    assert sum(UNAVAILABLE_NOTE in t for t in titles) == 1
    assert app._menubar_choices["antigravity_gemini"].title == "Antigravity Gemini (설치 안 됨)"
    assert app._menubar_choices["antigravity_gemini"].state == 1  # 선택은 그대로(설치하면 바로 보임)

    app._apply_results({"antigravity_gemini": antigravity(30, 5), "antigravity_3p": antigravity(7, 1)})
    assert app.title == "Cl 24%  Co 52%  AG 30%  AC 7%"
    assert app._menubar_choices["antigravity_gemini"].title == "Antigravity Gemini"
    assert not any(UNAVAILABLE_NOTE in t for t in native_titles(app))

    # 한 번 정상 값을 받은 뒤 사라지면 평소처럼 실패로 보여준다
    app._apply_results(missing)
    assert "AG 30%" in app.title


def test_last_visible_choice_is_disabled(monkeypatch):
    _, app = make_app(monkeypatch)
    for service in ("codex", "antigravity_gemini", "antigravity_3p"):
        app.toggle_menubar_service(app._menubar_choices[service])
    last = app._menubar_choices["claude"]
    assert last.callback is None  # 회색으로 보인다
    assert app._menubar_choices["codex"].callback is not None
    app.toggle_menubar_service(app._menubar_choices["codex"])
    assert last.callback is not None


def test_slow_antigravity_does_not_hold_back_claude_codex(monkeypatch):
    _, app = make_app(monkeypatch)
    pending = []
    app.refresher._spawn = pending.append
    app.antigravity_refresher._spawn = lambda _work: None  # agy가 끝나지 않는 중
    app.refresh_now(None)
    assert app.refreshing
    app.refresher._finish(app.refresher._generation, {"claude": claude(41, 10), "codex": codex(52, 10)})
    assert app.title.startswith("Cl 41%  Co 52%")
    assert app.refreshing  # Antigravity는 아직 진행 중


def test_last_visible_check_uses_what_menubar_actually_shows(monkeypatch):
    from usage_tracker.antigravity_fetcher import NOT_INSTALLED_MESSAGE
    from usage_tracker.refresh import error_usage

    _, app = make_app(monkeypatch)
    app.toggle_menubar_service(app._menubar_choices["codex"])
    missing = {s: error_usage(s, NOT_INSTALLED_MESSAGE) for s in ("antigravity_gemini", "antigravity_3p")}
    app._apply_results({"claude": claude(24, 10), **missing})
    assert app.title == "Cl 24%"
    claude_choice = app._menubar_choices["claude"]
    assert claude_choice.callback is None  # 끄면 설치 안 된 ⚠ 두 개만 남는다
    app.toggle_menubar_service(claude_choice)
    assert app.title == "Cl 24%"
    assert app._menubar_choices["antigravity_gemini"].callback is not None  # 안 보이는 쪽은 끌 수 있다


def test_account_switch_submenu_opens_login_and_refreshes_on_change(monkeypatch):
    app_main, app = make_app(monkeypatch)
    assert app_main.ACCOUNT_SWITCH_TITLE in native_titles(app)
    assert list(app._account_choices) == ["claude", "codex", "antigravity"]

    opened, scheduled, refreshed = [], [], []
    monkeypatch.setattr(app_main, "open_login_terminal", lambda provider, current=None: opened.append(provider))
    monkeypatch.setattr(app_main, "current_account", lambda provider: None)
    accounts = {"codex": "old"}
    monkeypatch.setattr(
        app_main, "AccountWatcher",
        lambda provider, checks: __import__("usage_tracker.account_switch", fromlist=["x"]).AccountWatcher(
            provider, checks=checks, marker=lambda p: accounts[p]
        ),
    )
    app._call_later = lambda delay, fn: scheduled.append(fn)
    monkeypatch.setattr(app, "refresh_now", lambda sender: refreshed.append(sender))

    app.switch_account(app._account_choices["codex"])
    assert opened == ["codex"] and len(scheduled) == 1
    scheduled.pop()()  # 아직 그대로 → 다시 예약
    assert len(scheduled) == 1 and refreshed == []
    accounts["codex"] = "new"
    scheduled.pop()()
    assert refreshed == [None] and scheduled == []
