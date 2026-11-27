from __future__ import annotations

import sys
from datetime import timedelta

import objc
import rumps
from Foundation import NSObject
from PyObjCTools import AppHelper

from usage_tracker.alerts import Alert, AlertService
from usage_tracker.claude_fetcher import ClaudeFetcher
from usage_tracker.codex_fetcher import CodexFetcher
from usage_tracker.config import load_config
from usage_tracker.menu_style import discard_items_on_error, menu_item_for_line, set_menu_items, view_menu_item
from usage_tracker.menu_views import footer_view, note_view, service_card_view, symbol_image
from usage_tracker.menubar_display import apply_menubar_display
from usage_tracker.models import Usage, display_percent
from usage_tracker.notifier import Notifier
from usage_tracker.popover import (
    CardNote,
    build_menu_lines,
    build_service_card,
    footer_text,
    format_local_datetime,
    format_recovery,
    format_reset,
    menubar_entries,
    menubar_tooltip,
    safe_service_lines,
    utcnow,
)
from usage_tracker.refresh import RefreshCoordinator, ThrottledFetch
from usage_tracker.state import STALE_AFTER, StateStore

REFRESH_TITLE = "지금 새로고침"
REFRESHING_TITLE = "새로고침 중…"
TEST_NOTIFICATION_TITLE = "알림 테스트"
SETTINGS_TITLE = "설정 안내…"
QUIT_TITLE = "종료"
WAKE_REFRESH_DELAY_SECONDS = 5  # 잠자기 직후엔 네트워크가 아직 없어 실패하기 쉽다


def stale_after_for(poll_interval: int) -> timedelta:
    # 자동 갱신 2.5회분 이상 정상 값이 없으면 '오래됨'으로 본다(최소 5분).
    return max(STALE_AFTER, timedelta(seconds=poll_interval * 2.5))


def alert_text(alert: Alert, now) -> tuple[str, str]:
    name = f"{alert.service_name} {alert.window_label}"
    current = f"현재 {display_percent(alert.percent)}% 사용"
    if alert.kind == "reset":
        return f"{name} 한도 리셋 — 다시 사용 가능", current
    if alert.threshold >= 100:
        title = f"{name} 한도 소진"
    else:
        title = f"{name} 사용량 {alert.threshold}% 도달"
    if alert.block is None:
        when = format_reset(alert.resets_at, now)
    else:
        when = format_recovery(alert.block, now)
        if alert.block.resets_at is not None:
            when += f" · {format_local_datetime(alert.block.resets_at, now)}"
    return title, f"{current} · {when}"


class _MenuTracker(NSObject):
    """메뉴가 열려 있는 동안엔 재구성을 미뤄 강조 표시 튐·클릭 유실을 막고,
    열기 직전(menuNeedsUpdate:)에 최신 카운트다운으로 다시 그린다."""

    def initWithApp_(self, app):
        self = objc.super(_MenuTracker, self).init()
        if self is None:
            return None
        self.app = app
        return self

    def menuNeedsUpdate_(self, _menu):
        self.app._menu_needs_update()

    def menuWillOpen_(self, _menu):
        self.app._menu_open = True

    def menuDidClose_(self, _menu):
        self.app._menu_closed()


class UsageTrackerApp(rumps.App):
    def __init__(self) -> None:
        super().__init__("Usage", title="…", quit_button=None)
        self.config = load_config()
        for warning in self.config.warnings:
            print(f"[usage-tracker] 설정 경고: {warning}", file=sys.stderr)
        self.thresholds = self.config.thresholds
        self.state = StateStore(
            stale_after=stale_after_for(self.config.poll_interval_seconds),
            service_stale_after={"claude": stale_after_for(self.config.claude_poll_interval_seconds)},
        )
        self.alerts = AlertService(self.thresholds, notify=self._send_notification)
        self.claude_fetch = ThrottledFetch(ClaudeFetcher().fetch, self.config.claude_poll_interval_seconds)
        self.refresher = RefreshCoordinator(
            fetchers={"claude": self.claude_fetch, "codex": CodexFetcher().fetch},
            on_result=self._apply_results,
            dispatch=AppHelper.callAfter,
        )

        self._refresh_item = rumps.MenuItem(REFRESH_TITLE, callback=self.refresh_now, key="r")
        self._test_item = rumps.MenuItem(TEST_NOTIFICATION_TITLE, callback=self.send_test_notification)
        self._settings_item = rumps.MenuItem(SETTINGS_TITLE, callback=self.show_settings_help, key=",")
        self._quit_item = rumps.MenuItem(QUIT_TITLE, callback=self.quit_app, key="q")
        for item, symbol in (
            (self._refresh_item, "arrow.clockwise"),
            (self._test_item, "bell"),
            (self._settings_item, "gearshape"),
            (self._quit_item, "power"),
        ):
            try:
                image = symbol_image(symbol)
                if image is not None:
                    item._menuitem.setImage_(image)
            except Exception:  # noqa: BLE001 — 아이콘은 없어도 된다
                pass

        self.notifier = Notifier(dispatch=AppHelper.callAfter)
        self._call_later = AppHelper.callLater
        self._menu_open = False
        self._menu_pending = False
        self._menu_tracker = _MenuTracker.alloc().initWithApp_(self)  # NSMenu delegate는 약한 참조라 보관
        self.menu._menu.setDelegate_(self._menu_tracker)

        self.timer = rumps.Timer(self._on_timer, self.config.poll_interval_seconds)
        self._render()
        rumps.events.before_start.register(self._on_start)
        rumps.events.on_wake.register(self._on_wake)

    # ------------------------------------------------------------ 갱신 흐름

    def _on_start(self) -> None:
        self.timer.start()
        self._request_refresh()

    def _on_wake(self) -> None:
        try:
            self._call_later(WAKE_REFRESH_DELAY_SECONDS, self._request_refresh)
        except Exception:  # noqa: BLE001
            self._request_refresh()

    def _on_timer(self, _sender) -> None:
        self._request_refresh()

    def refresh_now(self, _sender) -> None:
        self.claude_fetch.allow_next()
        self._request_refresh()

    def _request_refresh(self) -> None:
        # 진행 중이면 새로 시작하지 않는다. 화면은 매번 다시 그려 카운트다운을 현재 시각에 맞춘다.
        self.refresher.request()
        self._render()

    def _apply_results(self, results: dict[str, Usage]) -> None:
        """메인 스레드에서 실행된다."""
        try:
            self.state.update_all(results, at=utcnow())
            for service, usage in results.items():
                try:
                    self.alerts.check(service, usage)
                except Exception as exc:  # noqa: BLE001 — 한 서비스의 이상 값이 다른 서비스 알림을 막지 않게
                    print(f"[usage-tracker] {service} 알림 처리 실패: {exc!r}", file=sys.stderr)
        finally:
            self._render()

    # ------------------------------------------------------------ 화면

    def _send_notification(self, alert: Alert) -> None:
        title, message = alert_text(alert, utcnow())
        self._notify(title, message)

    def _notify(self, title: str, message: str) -> None:
        def done(ok: bool) -> None:
            if not ok:
                print(f"[usage-tracker] 알림 실패: {self.notifier.last_error}", file=sys.stderr)
            self._render()  # '알림 사용 불가' 줄 반영/해제

        self.notifier.send_async(title, message, on_done=done)

    def send_test_notification(self, _sender) -> None:
        self._notify("Usage Tracker 알림 테스트", "알림이 보이면 정상입니다.")

    def _render(self) -> None:
        now = utcnow()
        refreshing = self.refresher.running
        apply_menubar_display(
            self,
            menubar_entries(self.state, now, self.thresholds),
            menubar_tooltip(self.state, now, refreshing),
        )
        if self._menu_open:
            self._menu_pending = True  # 닫힐 때 반영
            if not refreshing and self._refresh_item.title != REFRESH_TITLE:
                # 끝난 조회만 바로 알린다. 시작까지 반영하면 가리키던 항목이 꺼져 강조가 튄다.
                self._update_refresh_item(False)
                self.menu._menu.update()  # 열려 있어도 활성 상태를 다시 계산(재구성은 없음)
        else:
            self._render_menu(now, refreshing)

    def _menu_needs_update(self) -> None:
        if not self._menu_open:
            self._render_menu(utcnow(), self.refresher.running)

    def _menu_closed(self) -> None:
        self._menu_open = False
        if self._menu_pending:
            self._menu_pending = False
            self._render_menu(utcnow(), self.refresher.running)

    def _render_menu(self, now, refreshing: bool) -> None:
        try:
            with discard_items_on_error():
                items = self._card_items(now, refreshing)
        except Exception as exc:  # noqa: BLE001 — 카드 뷰가 실패하면 텍스트 메뉴로
            print(f"[usage-tracker] 카드 메뉴 생성 실패, 텍스트로 표시: {exc!r}", file=sys.stderr)
            items = self._text_items(now, refreshing)

        self._update_refresh_item(refreshing)
        items += [
            ("refresh", self._refresh_item),
            ("test-notification", self._test_item),
            ("settings", self._settings_item),
            ("sep-quit", None),
            ("quit", self._quit_item),
        ]
        set_menu_items(self.menu, items)

    def _card_items(self, now, refreshing: bool) -> list[tuple[str, rumps.MenuItem | None]]:
        items: list[tuple[str, rumps.MenuItem | None]] = []
        for state in self.state.services():
            if items:
                items.append((f"sep-{state.service}", None))
            items += self._service_items(state, now)
        items.append(("sep-footer", None))
        if self.notifier.last_error:
            note = CardNote("error", "알림 사용 불가 — README의 알림 설정 참고")
            items.append(("notify-error", view_menu_item(note_view(note))))
        footer = footer_text(self.state, now, self.config.poll_interval_seconds, refreshing)
        items.append(("footer", view_menu_item(footer_view(footer))))
        return items

    def _service_items(self, state, now) -> list[tuple[str, rumps.MenuItem | None]]:
        """한 서비스의 카드가 실패하면 그 서비스만 텍스트 줄로 바꾼다."""
        stale_after = self.state.stale_after
        try:
            with discard_items_on_error():
                card = build_service_card(state, now, self.thresholds, stale_after)
                return [(f"card-{state.service}", view_menu_item(service_card_view(card)))]
        except Exception as exc:  # noqa: BLE001
            print(f"[usage-tracker] {state.service} 카드 생성 실패, 텍스트로 표시: {exc!r}", file=sys.stderr)
        lines = safe_service_lines(state, now, self.thresholds, stale_after)
        return [(f"line-{state.service}-{index}", menu_item_for_line(line)) for index, line in enumerate(lines)]

    def _update_refresh_item(self, refreshing: bool) -> None:
        self._refresh_item.title = REFRESHING_TITLE if refreshing else REFRESH_TITLE
        # NSMenu 자동 활성화 규칙상 action이 없으면 비활성(회색)으로 보인다.
        self._refresh_item.set_callback(None if refreshing else self.refresh_now)

    def _text_items(self, now, refreshing: bool) -> list[tuple[str, rumps.MenuItem | None]]:
        lines = build_menu_lines(
            self.state,
            now,
            self.thresholds,
            self.config.poll_interval_seconds,
            refreshing,
            notification_error=self.notifier.last_error,
        )
        return [(f"line-{index}", menu_item_for_line(line)) for index, line in enumerate(lines)]

    def show_settings_help(self, _sender) -> None:
        lines = [
            "Claude: 터미널에서 `claude auth login` (Claude Pro/Max)",
            "Codex: 터미널에서 `codex login` (Codex CLI 필요)",
            "",
            f"갱신 주기 {self.config.poll_interval_seconds}초 · "
            f"경고 {self.thresholds.warn}% · 위험 {self.thresholds.critical}%",
            ".env의 POLL_INTERVAL_SECONDS, ALERT_THRESHOLD_WARN, "
            "ALERT_THRESHOLD_CRITICAL로 바꿀 수 있습니다(재시작 필요).",
        ]
        if self.config.warnings:
            lines += ["", "설정 경고:"] + [f"• {w}" for w in self.config.warnings]
        rumps.alert(title="설정 안내", message="\n".join(lines))

    def quit_app(self, _sender) -> None:
        rumps.quit_application()


def main() -> None:
    UsageTrackerApp().run()


if __name__ == "__main__":
    main()
