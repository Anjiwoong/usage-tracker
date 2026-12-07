from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from enum import Enum

ANTIGRAVITY_GEMINI = "antigravity_gemini"
ANTIGRAVITY_THIRD_PARTY = "antigravity_3p"
ANTIGRAVITY_SERVICES = (ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY)

SERVICES = ("claude", "codex", *ANTIGRAVITY_SERVICES)
SERVICE_NAMES = {
    "claude": "Claude",
    "codex": "Codex",
    ANTIGRAVITY_GEMINI: "Antigravity Gemini",
    ANTIGRAVITY_THIRD_PARTY: "Antigravity Claude·GPT",
}
# 메뉴바처럼 좁은 곳에서 같은 아이콘을 쓰는 서비스를 구분하는 짧은 표시
SERVICE_SHORT_NAMES = {
    "claude": "Cl",
    "codex": "Co",
    ANTIGRAVITY_GEMINI: "AG",
    ANTIGRAVITY_THIRD_PARTY: "AC",
}
SERVICE_TAGS = {ANTIGRAVITY_GEMINI: "G", ANTIGRAVITY_THIRD_PARTY: "CG"}

FIVE_HOUR = "five_hour"
SEVEN_DAY = "seven_day"
WINDOW_LABELS = {FIVE_HOUR: "5시간", SEVEN_DAY: "주간"}

DEFAULT_WARN = 80
DEFAULT_CRITICAL = 90


class StatusLevel(str, Enum):
    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"

    @classmethod
    def from_percent(
        cls,
        percent: float,
        warn: int = DEFAULT_WARN,
        critical: int = DEFAULT_CRITICAL,
    ) -> StatusLevel:
        if percent >= critical:
            return cls.RED
        if percent >= warn:
            return cls.YELLOW
        return cls.GREEN


@dataclass(frozen=True)
class Thresholds:
    warn: int = DEFAULT_WARN
    critical: int = DEFAULT_CRITICAL

    def level(self, percent: float) -> StatusLevel:
        return StatusLevel.from_percent(percent, self.warn, self.critical)


@dataclass
class CodexUsage:
    five_hour_used_percent: float | None
    five_hour_reset_seconds: int
    seven_day_used_percent: float | None
    seven_day_reset_seconds: int
    fetched_at: datetime
    plan_type: str | None = None
    error: str | None = None
    account: str | None = None  # 로그인한 계정(이메일). 카드에 표시만 한다
    five_hour_resets_at: datetime | None = None
    seven_day_resets_at: datetime | None = None


@dataclass
class ClaudeUsage:
    five_hour_used_percent: float | None
    five_hour_reset_seconds: int
    seven_day_used_percent: float | None
    seven_day_reset_seconds: int
    fetched_at: datetime
    plan_type: str | None = None
    error: str | None = None
    account: str | None = None  # 로그인한 계정(이메일). 카드에 표시만 한다
    five_hour_resets_at: datetime | None = None
    seven_day_resets_at: datetime | None = None
    rate_limited: bool = False  # 429 응답
    retry_after_seconds: float | None = None  # 429의 Retry-After(초)


@dataclass
class AntigravityUsage:
    """Antigravity의 모델 그룹 하나(Gemini 또는 Claude·GPT). 그룹마다 5시간·주간 한도가 따로 있다."""

    five_hour_used_percent: float | None
    five_hour_reset_seconds: int
    seven_day_used_percent: float | None
    seven_day_reset_seconds: int
    fetched_at: datetime
    plan_type: str | None = None
    error: str | None = None
    account: str | None = None  # 로그인한 계정(이메일). 카드에 표시만 한다
    five_hour_resets_at: datetime | None = None
    seven_day_resets_at: datetime | None = None


Usage = ClaudeUsage | CodexUsage | AntigravityUsage


@dataclass(frozen=True)
class UsageWindow:
    key: str
    used_percent: float | None
    resets_at: datetime | None

    @property
    def label(self) -> str:
        return WINDOW_LABELS[self.key]

    @property
    def has_data(self) -> bool:
        return self.used_percent is not None

    @property
    def remaining_percent(self) -> float | None:
        if self.used_percent is None:
            return None
        return max(0.0, 100.0 - self.used_percent)

    def is_expired(self, now: datetime | None) -> bool:
        """리셋 시각이 지났으면 저장된 사용률은 더 이상 현재 값이 아니다(새 값 대기)."""
        return now is not None and self.resets_at is not None and self.resets_at <= now

    def is_current(self, now: datetime | None) -> bool:
        return self.has_data and not self.is_expired(now)


def display_percent(value: float) -> int:
    """표시용 정수(내림). 반올림하면 99.6이 100%로, 79.6이 80%로 보여 판정(소진·경고·위험)과 어긋난다."""
    return math.floor(value)


def display_remaining(used: float) -> int:
    """표시된 사용률과 합쳐 100이 되게 한다."""
    return max(100 - display_percent(used), 0)


def clean_percent(value: object) -> float | None:
    """API 사용률 값 검증 방침.

    - 없음·bool·숫자로 못 읽는 값·NaN·inf·음수 → None("한도 데이터 없음"). 0%로 꾸미지 않는다.
    - 100 초과는 실제 초과 사용일 수 있으므로 그대로 둔다(그래프만 100%에서 자른다).
    - 숫자 문자열("42.5")은 받아들인다.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def clean_epoch(value: object) -> datetime | None:
    """유닉스 초 → UTC datetime. 잘못된 값이면 None."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
        if not math.isfinite(number) or number <= 0:
            return None
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _window_reset_at(usage: Usage, key: str) -> datetime | None:
    """실제 리셋 시각. 없으면 조회 시점 + 남은 초로 추정한다."""
    resets_at = getattr(usage, f"{key}_resets_at")
    if resets_at is not None:
        return _aware(resets_at)
    seconds = getattr(usage, f"{key}_reset_seconds") or 0
    try:
        if not math.isfinite(seconds) or seconds <= 0:
            return None
        return _aware(usage.fetched_at) + timedelta(seconds=seconds)
    except (TypeError, OverflowError):
        return None


def usage_windows(usage: Usage) -> tuple[UsageWindow, UsageWindow]:
    return tuple(  # type: ignore[return-value]
        UsageWindow(
            key=key,
            # 저장된 값도 한 번 더 검증한다(이상 값이 메뉴 전체를 깨지 않게).
            used_percent=clean_percent(getattr(usage, f"{key}_used_percent")),
            resets_at=_window_reset_at(usage, key),
        )
        for key in (FIVE_HOUR, SEVEN_DAY)
    )


def binding_window(usage: Usage, now: datetime | None = None) -> UsageWindow | None:
    """먼저 막힐 가능성이 큰(사용률이 더 높은) 한도. 같으면 더 오래 기다려야 하는 주간.
    now를 주면 리셋 시각이 지난 창은 제외한다."""
    best: UsageWindow | None = None
    for window in usage_windows(usage):
        if not window.is_current(now):
            continue
        if best is None or window.used_percent >= best.used_percent:  # type: ignore[operator]
            best = window
    return best


@dataclass(frozen=True)
class LimitBlock:
    windows: tuple[UsageWindow, ...]  # 지금 소진된 한도
    resets_at: datetime | None  # 모두 풀리는 시각. 하나라도 모르면 None

    @property
    def label(self) -> str:
        return "·".join(window.label for window in self.windows)


def limit_block(usage: Usage, now: datetime) -> LimitBlock | None:
    """지금 막혀 있으면 언제 다시 쓸 수 있는지. 소진된 현재 창 중 가장 늦은 리셋이다.
    카드·텍스트 메뉴·메뉴바·툴팁·알림이 모두 이 판단만 쓴다."""
    windows = tuple(w for w in usage_windows(usage) if w.is_current(now) and w.used_percent >= 100)
    if not windows:
        return None
    resets = [w.resets_at for w in windows]
    return LimitBlock(windows, None if None in resets else max(resets))
