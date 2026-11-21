from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from usage_tracker.models import SERVICE_NAMES, Thresholds, Usage, UsageWindow, usage_windows

# 같은 기간인데 API가 돌려주는 리셋 시각이 조금씩 흔들려도 같은 기간으로 본다.
# (5시간 기간이 바뀌면 리셋 시각은 수 시간 단위로 이동한다.)
PERIOD_TOLERANCE = timedelta(minutes=15)


@dataclass(frozen=True)
class Alert:
    service: str  # "claude" | "codex"
    window_key: str
    window_label: str
    percent: float
    threshold: int
    resets_at: datetime | None
    kind: str = "threshold"  # "threshold" | "reset"(소진됐던 한도가 새 기간으로 넘어감)

    @property
    def service_name(self) -> str:
        return SERVICE_NAMES[self.service]


NotifyFn = Callable[[Alert], None]


@dataclass
class _Track:
    resets_at: datetime | None
    notified: int  # 이 기간에 이미 알렸거나(또는 시작 시 이미 넘어 있던) 가장 높은 임계값


def _same_period(previous: datetime | None, current: datetime | None) -> bool:
    if previous is None or current is None:
        return previous is None and current is None
    return abs(current - previous) <= PERIOD_TOLERANCE


class AlertService:
    """서비스·한도(5시간/주간)별로 실제 리셋 시각을 기간 식별자로 삼아,
    같은 기간에서 임계값을 넘을 때 한 번만 알린다."""

    def __init__(self, thresholds: Thresholds | None = None, notify: NotifyFn | None = None) -> None:
        thresholds = thresholds or Thresholds()
        self._levels = tuple(sorted({thresholds.warn, thresholds.critical, 100}))
        self._notify = notify or (lambda _alert: None)
        self._tracks: dict[tuple[str, str], _Track] = {}

    def _highest_crossed(self, percent: float) -> int:
        crossed = [level for level in self._levels if percent >= level]
        return crossed[-1] if crossed else 0

    def _check_window(self, service: str, window: UsageWindow) -> None:
        if window.used_percent is None:
            return
        key = (service, window.key)
        percent = window.used_percent
        highest = self._highest_crossed(percent)
        track = self._tracks.get(key)

        if track is None:
            # 앱 시작 직후 첫 값: 이미 넘어 있던 임계값은 다시 알리지 않는다.
            self._tracks[key] = _Track(window.resets_at, highest)
            return

        if not _same_period(track.resets_at, window.resets_at):
            # 기간이 바뀌었다: 처음부터 다시 센다. 소진(100%)을 알렸던 기간이면 '다시 사용 가능'을 1회 알린다.
            was_exhausted = track.notified >= 100
            track.resets_at = window.resets_at
            track.notified = 0
            if was_exhausted and percent < 100:
                self._notify(
                    Alert(
                        service=service,
                        window_key=window.key,
                        window_label=window.label,
                        percent=percent,
                        threshold=0,
                        resets_at=window.resets_at,
                        kind="reset",
                    )
                )
        elif window.resets_at is not None:
            track.resets_at = window.resets_at

        if highest > track.notified:
            track.notified = highest
            self._notify(
                Alert(
                    service=service,
                    window_key=window.key,
                    window_label=window.label,
                    percent=percent,
                    threshold=highest,
                    resets_at=window.resets_at,
                )
            )

    def check(self, service: str, usage: Usage | None) -> None:
        """새로 받은 정상 조회 결과만 넣는다. 오류 결과나 이전 값은 무시한다."""
        if usage is None or usage.error:
            return
        for window in usage_windows(usage):
            self._check_window(service, window)
