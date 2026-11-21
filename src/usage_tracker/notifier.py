"""macOS 알림 전송: rumps(NSUserNotificationCenter) → osascript 순으로 시도한다.

rumps 알림은 실행 중인 python 옆에 CFBundleIdentifier가 든 Info.plist가 있어야 한다.
없으면 RuntimeError가 나므로 osascript `display notification`으로 대신 보낸다.
"""

from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass, field
from typing import Callable

OSASCRIPT = "/usr/bin/osascript"
# 제목·본문은 AppleScript 소스에 끼워 넣지 않고 argv로 넘겨 따옴표 이스케이프 문제를 없앤다.
_APPLESCRIPT = (
    "on run argv\n"
    "  display notification (item 2 of argv) with title (item 1 of argv)\n"
    "end run"
)


def _rumps_send(title: str, message: str) -> None:
    import rumps

    rumps.notification(title=title, subtitle="", message=message)


def _osascript_send(title: str, message: str) -> None:
    subprocess.run(
        [OSASCRIPT, "-e", _APPLESCRIPT, title, message],
        check=True,
        capture_output=True,
        timeout=5,
    )


def _spawn_daemon(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="usage-notify", daemon=True).start()


@dataclass
class Notifier:
    senders: list[Callable[[str, str], None]] = field(
        default_factory=lambda: [_rumps_send, _osascript_send]
    )
    last_error: str | None = None  # None이면 마지막 전송 성공(또는 아직 전송 안 함)
    spawn: Callable[[Callable[[], None]], None] = _spawn_daemon
    dispatch: Callable[[Callable[[], None]], None] = lambda fn: fn()  # 앱에선 메인 스레드로 넘김

    @property
    def unavailable(self) -> bool:
        return self.last_error is not None

    def send(self, title: str, message: str) -> bool:
        for sender in self.senders:
            try:
                sender(title, message)
            except Exception as exc:  # noqa: BLE001 — 다음 방법으로 넘어간다
                self.last_error = type(exc).__name__
                continue
            self.last_error = None
            return True
        return False

    def send_async(
        self,
        title: str,
        message: str,
        on_done: Callable[[bool], None] | None = None,
    ) -> None:
        """첫 방법(rumps, 메인 스레드 필요)은 바로 시도하고, 실패하면 나머지(osascript)는
        백그라운드에서 실행해 UI를 막지 않는다. 결과 반영(last_error, on_done)은 dispatch로 넘긴다."""
        first, rest = self.senders[0], self.senders[1:]
        try:
            first(title, message)
        except Exception as exc:  # noqa: BLE001
            first_error = type(exc).__name__
        else:
            self.last_error = None
            if on_done is not None:
                on_done(True)
            return

        def work() -> None:
            ok, error = False, first_error
            for sender in rest:
                try:
                    sender(title, message)
                except Exception as exc:  # noqa: BLE001
                    error = type(exc).__name__
                    continue
                ok = True
                break

            def finish() -> None:
                self.last_error = None if ok else error
                if on_done is not None:
                    on_done(ok)

            self.dispatch(finish)

        self.spawn(work)
