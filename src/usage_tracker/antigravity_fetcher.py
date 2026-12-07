"""Antigravity 사용량을 `agy usage --json`(Antigravity CLI)으로 읽는다.

응답에는 모델 그룹(Gemini / Claude·GPT)이 있고, 그룹마다 5시간·주간 한도의 남은 비율이 있다.
그룹 하나를 서비스 하나로 보여준다. 두 서비스가 같은 갱신에서 동시에 조회해도 CLI는 한 번만
실행되도록 결과를 잠깐 캐시한다(실행할 때마다 언어 서버를 띄워 수 초가 걸린다).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from usage_tracker.codex_fetcher import find_in_login_shell
from usage_tracker.models import (
    ANTIGRAVITY_GEMINI,
    ANTIGRAVITY_SERVICES,
    ANTIGRAVITY_THIRD_PARTY,
    AntigravityUsage,
    clean_percent,
)

AGY_COMMAND = "agy"
DEFAULT_TIMEOUT = 45.0
# 같은 갱신의 두 그룹 조회가 결과를 나눠 쓰는 시간. 조회 주기(최소 60초)보다 충분히 짧다.
SHARED_RESULT_SECONDS = 20.0
MAX_OUTPUT_BYTES = 1024 * 1024
_EPOCH_FLOOR = datetime(2000, 1, 1, tzinfo=timezone.utc)  # 1970-01-01 같은 '시각 없음' 값

LOGIN_MESSAGE = "로그인 필요: 터미널에서 `agy`를 실행해 로그인"
NOT_INSTALLED_MESSAGE = "Antigravity CLI(agy)가 설치되지 않았습니다"
_AUTH_HINTS = ("not logged", "log in", "login", "sign in", "unauthenticated", "unauthorized", "401", "credential")

_FIVE_HOUR_WINDOWS = ("5h", "five_hour", "5_hour", "fivehour")
_WEEK_WINDOWS = ("weekly", "week", "7d", "seven_day")


# ---------------------------------------------------------------- 실행 파일


def find_agy_executable() -> str | None:
    found = shutil.which(AGY_COMMAND)
    if found:
        return found
    # 설치 스크립트의 기본 위치. 자동 시작(launchd)의 PATH에는 보통 없다.
    default = Path.home() / ".local" / "bin" / AGY_COMMAND
    if default.is_file() and os.access(default, os.X_OK):
        return str(default)
    return find_in_login_shell(AGY_COMMAND)


# 못 찾았다는 결과도 잠시 기억한다. 설치하지 않은 사람에게 매 주기 로그인 셸을 띄우지 않게.
MISSING_RECHECK_SECONDS = 30 * 60

_cached_executable: str | None = None
_missing_until: float | None = None


def resolve_agy_executable(clock: Callable[[], float] = time.monotonic) -> str | None:
    global _cached_executable, _missing_until
    cached = _cached_executable
    if cached and os.path.isfile(cached) and os.access(cached, os.X_OK):
        return cached
    if _missing_until is not None and clock() < _missing_until:
        return None
    found = find_agy_executable()
    _cached_executable = found if found and os.path.isabs(found) else None
    _missing_until = None if found else clock() + MISSING_RECHECK_SECONDS
    return found


def clear_agy_executable_cache() -> None:
    global _cached_executable, _missing_until
    _cached_executable = None
    _missing_until = None


# ---------------------------------------------------------------- 응답 해석


def _parse_reset(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed if parsed > _EPOCH_FLOOR else None


def _used_percent(remaining_fraction: object) -> float | None:
    """남은 비율(0~1) → 사용률(%). 잘못된 값은 None — 0%로 꾸미지 않는다."""
    if remaining_fraction is None or isinstance(remaining_fraction, bool):
        return None
    if not isinstance(remaining_fraction, (int, float, str)):
        return None
    try:
        fraction = float(remaining_fraction)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(fraction) or fraction < 0:
        return None
    # 부동소수 오차(1 - 0.29 = 0.71000…01)가 내림 표시에서 1%p 어긋나지 않게 반올림한다.
    return clean_percent(round(max(0.0, 1.0 - fraction) * 100.0, 6))


def _window_key(bucket: dict) -> str | None:
    window = str(bucket.get("window") or "").strip().lower()
    if window in _FIVE_HOUR_WINDOWS:
        return "five_hour"
    if window in _WEEK_WINDOWS:
        return "seven_day"
    bucket_id = str(bucket.get("id") or "").lower()
    if bucket_id.endswith("-5h"):
        return "five_hour"
    if bucket_id.endswith("-weekly"):
        return "seven_day"
    return None


def _group_service(group: dict) -> str | None:
    buckets = group.get("buckets")
    ids = [str(b.get("id") or "").lower() for b in buckets if isinstance(b, dict)] if isinstance(buckets, list) else []
    if any(i.startswith("gemini") for i in ids):
        return ANTIGRAVITY_GEMINI
    if any(i.startswith("3p") for i in ids):
        return ANTIGRAVITY_THIRD_PARTY
    name = str(group.get("name") or "").lower()
    if "gemini" in name:
        return ANTIGRAVITY_GEMINI
    if "claude" in name or "gpt" in name:
        return ANTIGRAVITY_THIRD_PARTY
    return None


def _group_usage(group: dict, now: datetime) -> AntigravityUsage:
    windows: dict[str, tuple[float | None, datetime | None]] = {}
    buckets = group.get("buckets")
    for bucket in buckets if isinstance(buckets, list) else []:
        if not isinstance(bucket, dict):
            continue
        key = _window_key(bucket)
        if key is None or key in windows:
            continue
        windows[key] = (_used_percent(bucket.get("remaining_fraction")), _parse_reset(bucket.get("reset_time")))

    def reset_seconds(at: datetime | None) -> int:
        return max(0, int((at - now).total_seconds())) if at else 0

    five_used, five_reset = windows.get("five_hour", (None, None))
    week_used, week_reset = windows.get("seven_day", (None, None))
    return AntigravityUsage(
        five_hour_used_percent=five_used,
        five_hour_reset_seconds=reset_seconds(five_reset),
        seven_day_used_percent=week_used,
        seven_day_reset_seconds=reset_seconds(week_reset),
        fetched_at=now,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=week_reset,
        error="한도 데이터 없음" if five_used is None and week_used is None else None,
    )


def _error(now: datetime, message: str) -> AntigravityUsage:
    return AntigravityUsage(None, 0, None, 0, fetched_at=now, error=message)


def _looks_like_auth(text: str) -> bool:
    lowered = text.lower()
    return any(hint in lowered for hint in _AUTH_HINTS)


def parse_agy_usage(payload: object, now: datetime | None = None) -> dict[str, AntigravityUsage]:
    """`agy usage --json` 출력 → 서비스별 사용량. 응답에 없는 그룹은 '한도 데이터 없음'."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(payload, dict):
        raise ValueError("응답 형식 오류")
    status = payload.get("status")
    command = payload.get("command")
    data = command.get("data") if isinstance(command, dict) else None
    groups = data.get("groups") if isinstance(data, dict) else None
    if status not in (None, "SUCCESS") or not isinstance(groups, list):
        detail = " ".join(str(payload.get(k) or "") for k in ("error", "response", "status"))
        if _looks_like_auth(detail):
            return {service: _error(now, LOGIN_MESSAGE) for service in ANTIGRAVITY_SERVICES}
        raise ValueError("응답 형식 오류")

    results: dict[str, AntigravityUsage] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        service = _group_service(group)
        if service is not None and service not in results:
            results[service] = _group_usage(group, now)
    for service in ANTIGRAVITY_SERVICES:
        results.setdefault(service, _error(now, "한도 데이터 없음"))
    return results


# ---------------------------------------------------------------- 계정


def google_accounts_path() -> Path:
    return Path.home() / ".gemini" / "google_accounts.json"


def load_agy_account() -> str | None:
    """agy가 로그인한 Google 계정(~/.gemini/google_accounts.json의 active). 실패하면 None."""
    try:
        active = json.loads(google_accounts_path().read_text()).get("active")
    except (OSError, ValueError, AttributeError):
        return None
    return active.strip() if isinstance(active, str) and active.strip() else None


# ---------------------------------------------------------------- 조회


def _subprocess_env(executable: str) -> dict[str, str]:
    env = os.environ.copy()
    bin_dir = str(Path(executable).parent)
    current = env.get("PATH", "")
    env["PATH"] = bin_dir + os.pathsep + current if current else bin_dir
    env.setdefault("NO_COLOR", "1")
    return env


def _short(text: str, limit: int = 60) -> str:
    return " ".join(text.split())[:limit]


class AntigravityFetcher:
    """`agy usage --json`을 실행해 두 그룹을 함께 읽는다. 스레드 안전하다."""

    def __init__(
        self,
        timeout: float = DEFAULT_TIMEOUT,
        *,
        share_seconds: float = SHARED_RESULT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timeout = timeout
        self._share_seconds = share_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: dict[str, AntigravityUsage] | None = None
        self._cached_at = 0.0
        self._generation = 0  # invalidate()마다 증가. 실행 중에 무효화되면 그 결과는 나눠 쓰지 않는다

    def fetch_group(self, service: str) -> AntigravityUsage:
        with self._lock:
            if self._cached is None or self._clock() - self._cached_at >= self._share_seconds:
                generation = self._generation
                self._cached = self._fetch_all()
                self._cached_at = self._clock() if generation == self._generation else -math.inf
            return self._cached[service]

    def invalidate(self) -> None:
        """수동 새로고침: 다음 조회는 나눠 쓰던 결과 대신 CLI를 다시 실행하고, 실행 파일도 다시 찾는다."""
        # 조회 중에는 잠금을 오래 잡고 있으므로(메인 스레드가 기다리지 않게) 잠금 없이 표시만 한다.
        self._generation += 1
        self._cached_at = -math.inf
        global _missing_until
        _missing_until = None

    def fetcher_for(self, service: str) -> Callable[[], AntigravityUsage]:
        return lambda: self.fetch_group(service)

    def _fetch_all(self) -> dict[str, AntigravityUsage]:
        now = datetime.now(timezone.utc)
        try:
            return self._run(now)
        except Exception as exc:  # noqa: BLE001 — 어떤 실패도 두 그룹의 오류로만 보여준다
            message = f"Antigravity 조회 실패: {type(exc).__name__}"
            return {service: _error(now, message) for service in ANTIGRAVITY_SERVICES}

    def _run(self, now: datetime) -> dict[str, AntigravityUsage]:
        def all_error(message: str) -> dict[str, AntigravityUsage]:
            return {service: _error(now, message) for service in ANTIGRAVITY_SERVICES}

        executable = resolve_agy_executable()
        if executable is None:
            return all_error(NOT_INSTALLED_MESSAGE)
        try:
            result = subprocess.run(
                [executable, "usage", "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self._timeout,
                env=_subprocess_env(executable),
            )
        except (FileNotFoundError, PermissionError):
            clear_agy_executable_cache()
            return all_error(NOT_INSTALLED_MESSAGE)
        except subprocess.TimeoutExpired:
            return all_error("Antigravity 응답 없음 (시간 초과)")

        stdout = (result.stdout or b"")[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")
        stderr = (result.stderr or b"")[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")
        payload = None
        try:
            payload = json.loads(stdout)
        except ValueError:
            pass
        for line in [] if payload is not None else reversed(stdout.strip().splitlines()):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                continue
        if payload is None:
            if _looks_like_auth(stdout + " " + stderr):
                return all_error(LOGIN_MESSAGE)
            detail = _short(stderr or stdout) or f"종료 코드 {result.returncode}"
            return all_error(f"Antigravity 오류: {detail}")
        try:
            results = parse_agy_usage(payload, now)
        except (ValueError, TypeError, AttributeError, KeyError):
            if _looks_like_auth(stderr):
                return all_error(LOGIN_MESSAGE)
            return all_error("Antigravity 응답 형식을 읽을 수 없음")
        account = load_agy_account()
        for usage in results.values():
            usage.account = account
        return results
