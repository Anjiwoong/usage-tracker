from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Callable

from usage_tracker.models import (
    SERVICE_NAMES,
    LimitBlock,
    Thresholds,
    Usage,
    UsageWindow,
    limit_block,
    usage_windows,
)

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
    kind: str = "threshold"  # "threshold" | "reset"(소진됐던 한도가 풀려 다시 사용 가능)
    block: LimitBlock | None = None  # 소진 알림일 때 다시 쓸 수 있는 시각

    @property
    def service_name(self) -> str:
        return SERVICE_NAMES[self.service]


NotifyFn = Callable[[Alert], None]


@dataclass
class _Track:
    resets_at: datetime | None  # 이 기간의 리셋 시각. 응답에서 잠깐 빠져도 마지막으로 안 값을 유지
    notified: int  # 이 기간에 이미 알렸거나(또는 시작 시 이미 넘어 있던) 가장 높은 임계값
    peak: float  # 이 기간에 본 가장 높은 사용률
    exhausted: bool = False  # 마지막으로 본 값이 소진
    awaiting_release: bool = False  # 소진된 적이 있고 '다시 사용 가능'을 아직 처리하지 않음


def _same_period(track: _Track, window: UsageWindow, now: datetime, lowest_level: int) -> bool:
    previous, current = track.resets_at, window.resets_at
    percent: float = window.used_percent  # type: ignore[assignment]
    if previous is not None and current is not None:
        return abs(current - previous) <= PERIOD_TOLERANCE
    if previous is not None and previous > now:
        return True  # 리셋 전에 시각만 빠졌다. 사용률이 흔들려도 같은 기간.
    # 기간을 모르거나(앱 시작·사용 전) 알던 리셋이 지났다: 시각 유무만으로는 새 기간이 아니다.
    # 사용률이 크게 내려갔거나, 소진이 경고선 아래로 풀렸을 때 새 기간.
    dropped = percent < lowest_level and percent < track.peak
    return not (dropped and (track.awaiting_release or percent <= track.peak / 2))


class AlertService:
    """서비스·한도(5시간/주간)별로 실제 리셋 시각을 기간 식별자로 삼아,
    같은 기간에서 임계값을 넘을 때 한 번만 알린다.
    '다시 사용 가능'은 서비스에 소진된 한도가 하나도 남지 않았을 때 한 번만 알린다."""

    def __init__(self, thresholds: Thresholds | None = None, notify: NotifyFn | None = None) -> None:
        thresholds = thresholds or Thresholds()
        self._levels = tuple(sorted({thresholds.warn, thresholds.critical, 100}))
        self._notify = notify or (lambda _alert: None)
        self._tracks: dict[tuple[str, str], _Track] = {}
        self._held_release: dict[str, Alert] = {}  # 다른 한도가 풀리기를 기다리는 '다시 사용 가능'

    def _highest_crossed(self, percent: float) -> int:
        crossed = [level for level in self._levels if percent >= level]
        return crossed[-1] if crossed else 0

    def _check_window(self, service: str, window: UsageWindow, now: datetime) -> Alert | None:
        """상태를 갱신하고, 새로 넘은 임계값이 있으면 그 알림을 돌려준다."""
        percent = window.used_percent
        if percent is None:
            return None
        key = (service, window.key)
        highest = self._highest_crossed(percent)
        alert = Alert(service, window.key, window.label, percent, highest, window.resets_at)

        track = self._tracks.get(key)
        first_seen = track is None
        if track is None:
            track = self._tracks[key] = _Track(window.resets_at, highest, percent)
        elif not _same_period(track, window, now, self._levels[0]):
            # 기간이 바뀌었다: 처음부터 다시 센다.
            if track.awaiting_release and percent < 100:
                self._held_release[service] = replace(alert, threshold=0, kind="reset")
            track = self._tracks[key] = _Track(window.resets_at, 0, percent)
        elif window.resets_at is not None:
            track.resets_at = window.resets_at

        track.peak = max(track.peak, percent)
        track.exhausted = percent >= 100
        if track.exhausted and window.is_current(now):
            track.awaiting_release = True

        # 앱 시작 직후 첫 값: 이미 넘어 있던 임계값은 다시 알리지 않는다.
        if first_seen or highest <= track.notified:
            return None
        track.notified = highest
        if window.resets_at is None and track.resets_at is not None and track.resets_at <= now:
            # 알던 리셋이 지난 뒤 넘었다면 시각 모르는 새 기간이다. 시각이 돌아와도 다시 알리지 않게 옛 시각을 버린다.
            track.resets_at = None
        return alert

    def _still_blocked(self, service: str, usage: Usage, now: datetime) -> bool:
        if limit_block(usage, now) is not None:
            return True
        # 소진된 채 응답에서 빠진 창은 알던 리셋 시각까지 소진으로 본다.
        for window in usage_windows(usage):
            track = self._tracks.get((service, window.key))
            if window.has_data or track is None or not track.exhausted:
                continue
            if track.resets_at is None or track.resets_at > now:
                return True
        return False

    def _take_release(self, service: str, usage: Usage, now: datetime) -> Alert | None:
        held = self._held_release.get(service)
        if held is None or self._still_blocked(service, usage, now):
            return None
        del self._held_release[service]
        for (name, _key), track in self._tracks.items():
            if name == service:
                track.awaiting_release = False  # 이번 한 번으로 모두 알린 것
        for window in usage_windows(usage):
            if window.key == held.window_key and window.has_data:
                return replace(held, percent=window.used_percent, resets_at=window.resets_at)
        return held

    def check(self, service: str, usage: Usage | None) -> None:
        """새로 받은 정상 조회 결과만 넣는다. 오류 결과나 이전 값은 무시한다."""
        if usage is None or usage.error:
            return
        now = usage.fetched_at
        crossed = [self._check_window(service, window, now) for window in usage_windows(usage)]
        release = self._take_release(service, usage, now)
        if release is not None:
            self._notify(release)
        block = limit_block(usage, now)
        for alert in crossed:
            if alert is not None:
                self._notify(replace(alert, block=block) if alert.threshold >= 100 else alert)
