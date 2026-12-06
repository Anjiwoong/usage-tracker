from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from usage_tracker.models import DEFAULT_CRITICAL, DEFAULT_WARN, Thresholds

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

DEFAULT_POLL_INTERVAL = 60
MIN_POLL_INTERVAL = 15
MAX_POLL_INTERVAL = 3600
# Claude 사용량 API는 속도 제한이 빡빡해(1분 주기면 429) 따로 더 길게 조회한다.
DEFAULT_CLAUDE_POLL_INTERVAL = 300
MIN_CLAUDE_POLL_INTERVAL = 60
# Antigravity CLI는 조회할 때마다 언어 서버를 띄워 몇 초가 걸리므로 자주 실행하지 않는다.
DEFAULT_ANTIGRAVITY_POLL_INTERVAL = 180
MIN_ANTIGRAVITY_POLL_INTERVAL = 60


@dataclass(frozen=True)
class Config:
    poll_interval_seconds: int = DEFAULT_POLL_INTERVAL
    claude_poll_interval_seconds: int = DEFAULT_CLAUDE_POLL_INTERVAL
    antigravity_poll_interval_seconds: int = DEFAULT_ANTIGRAVITY_POLL_INTERVAL
    alert_threshold_warn: int = DEFAULT_WARN
    alert_threshold_critical: int = DEFAULT_CRITICAL
    warnings: tuple[str, ...] = field(default=())

    @property
    def thresholds(self) -> Thresholds:
        return Thresholds(self.alert_threshold_warn, self.alert_threshold_critical)


def _read_int(name: str, default: int, warnings: list[str]) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(float(raw.strip()))
    except (ValueError, OverflowError):
        warnings.append(f"{name}={raw!r}는 숫자가 아니어서 기본값 {default}을 사용합니다")
        return default


def _read_interval(name: str, default: int, minimum: int, warnings: list[str]) -> int:
    value = _read_int(name, default, warnings)
    if not minimum <= value <= MAX_POLL_INTERVAL:
        clamped = min(max(value, minimum), MAX_POLL_INTERVAL)
        warnings.append(
            f"{name}={value}는 범위({minimum}~{MAX_POLL_INTERVAL}초)를 벗어나 {clamped}초를 사용합니다"
        )
        value = clamped
    return value


def load_config() -> Config:
    load_dotenv(PROJECT_ROOT / ".env")
    warnings: list[str] = []

    interval = _read_int("POLL_INTERVAL_SECONDS", DEFAULT_POLL_INTERVAL, warnings)
    if not MIN_POLL_INTERVAL <= interval <= MAX_POLL_INTERVAL:
        clamped = min(max(interval, MIN_POLL_INTERVAL), MAX_POLL_INTERVAL)
        warnings.append(
            f"POLL_INTERVAL_SECONDS={interval}는 범위({MIN_POLL_INTERVAL}~{MAX_POLL_INTERVAL}초)를 "
            f"벗어나 {clamped}초를 사용합니다"
        )
        interval = clamped

    claude_interval = _read_interval(
        "CLAUDE_POLL_INTERVAL_SECONDS", DEFAULT_CLAUDE_POLL_INTERVAL, MIN_CLAUDE_POLL_INTERVAL, warnings
    )
    antigravity_interval = _read_interval(
        "ANTIGRAVITY_POLL_INTERVAL_SECONDS", DEFAULT_ANTIGRAVITY_POLL_INTERVAL, MIN_ANTIGRAVITY_POLL_INTERVAL, warnings
    )

    warn = _read_int("ALERT_THRESHOLD_WARN", DEFAULT_WARN, warnings)
    critical = _read_int("ALERT_THRESHOLD_CRITICAL", DEFAULT_CRITICAL, warnings)
    if not (1 <= warn < critical <= 100):
        warnings.append(
            f"임계값(경고 {warn}, 위험 {critical})은 1 ≤ 경고 < 위험 ≤ 100 이어야 해서 "
            f"기본값 {DEFAULT_WARN}/{DEFAULT_CRITICAL}을 사용합니다"
        )
        warn, critical = DEFAULT_WARN, DEFAULT_CRITICAL

    return Config(
        poll_interval_seconds=interval,
        claude_poll_interval_seconds=claude_interval,
        antigravity_poll_interval_seconds=antigravity_interval,
        alert_threshold_warn=warn,
        alert_threshold_critical=critical,
        warnings=tuple(warnings),
    )
