from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from usage_tracker.models import CodexUsage, clean_epoch, clean_percent


CODEX_PLAN_LABELS = {
    "free": "Free",
    "plus": "Plus",
    "pro": "Pro",
    "team": "Team",
    "business": "Business",
    "enterprise": "Enterprise",
}


_FIVE_HOUR_MINUTES = 5 * 60
_WEEK_MINUTES = 7 * 24 * 60
_DURATION_TOLERANCE = 0.05  # 공식 Codex 클라이언트와 같은 ±5%


def format_plan_label(plan_type: str | None) -> str:
    if not plan_type:
        return "Codex"
    return CODEX_PLAN_LABELS.get(
        plan_type,
        plan_type.replace("_", " ").title(),
    )


def _is_duration(minutes: object, expected: int) -> bool:
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        return False
    return abs(minutes - expected) <= expected * _DURATION_TOLERANCE


def _assign_windows(primary: dict | None, secondary: dict | None) -> tuple[dict | None, dict | None]:
    """(5시간, 주간). windowDurationMins로 배정하고, 필드가 없을 때만 위치로 추정한다.
    모르는 기간은 어느 쪽으로도 꾸미지 않는다. 추정은 기간이 명시된 창을 밀어내지 않는다."""
    assigned: list[dict | None] = [None, None]
    guessed: list[tuple[int, dict]] = []
    for position, bucket in enumerate((primary, secondary)):
        if bucket is None:
            continue
        minutes = bucket.get("windowDurationMins")
        if minutes is None:
            guessed.append((position, bucket))
            continue
        for slot, expected in enumerate((_FIVE_HOUR_MINUTES, _WEEK_MINUTES)):
            if _is_duration(minutes, expected) and assigned[slot] is None:
                assigned[slot] = bucket
    for position, bucket in guessed:
        if assigned[position] is None:
            assigned[position] = bucket
    return assigned[0], assigned[1]


def parse_codex_rate_limits(data: dict) -> CodexUsage:
    rate_limits = data.get("rateLimits", data)
    if not isinstance(rate_limits, dict):
        raise ValueError("rateLimits 형식 오류")

    def bucket(name: str) -> dict | None:
        value = rate_limits.get(name)
        return value if isinstance(value, dict) and value else None

    five_hour, seven_day = _assign_windows(bucket("primary"), bucket("secondary"))
    now = datetime.now(timezone.utc)

    def used_percent(b: dict | None) -> float | None:
        # 한도 정보가 없거나 잘못된 값이면 None — 0%로 꾸미지 않는다.
        return clean_percent(b.get("usedPercent")) if b else None

    def resets_at(b: dict | None) -> datetime | None:
        return clean_epoch(b.get("resetsAt")) if b else None

    def reset_seconds(at: datetime | None) -> int:
        return max(0, int((at - now).total_seconds())) if at else 0

    five_reset, week_reset = resets_at(five_hour), resets_at(seven_day)
    plan = rate_limits.get("planType")
    five_used, week_used = used_percent(five_hour), used_percent(seven_day)
    return CodexUsage(
        five_hour_used_percent=five_used,
        five_hour_reset_seconds=reset_seconds(five_reset),
        seven_day_used_percent=week_used,
        seven_day_reset_seconds=reset_seconds(week_reset),
        fetched_at=now,
        plan_type=plan if isinstance(plan, str) else None,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=week_reset,
        # 두 한도 모두 값이 없으면 오류로 보고 이전 정상 값을 보존한다.
        error="한도 데이터 없음" if five_used is None and week_used is None else None,
    )


def parse_codex_account(payload: dict) -> str | None:
    """account/read 응답에서 이메일. API 키 로그인처럼 이메일이 없으면 None."""
    result = payload.get("result") if isinstance(payload, dict) else None
    account = result.get("account") if isinstance(result, dict) else None
    email = account.get("email") if isinstance(account, dict) else None
    return email.strip() if isinstance(email, str) and email.strip() else None


def find_codex_executable() -> str | None:
    found = shutil.which("codex")
    if found:
        return found
    return _codex_from_login_shell()


def _codex_from_login_shell() -> str | None:
    return find_in_login_shell("codex")


def find_in_login_shell(command: str) -> str | None:
    """자동 시작(launchd)처럼 PATH가 짧을 때 로그인 셸의 PATH로 실행 파일을 찾는다."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    if not os.path.isfile(shell) or not os.access(shell, os.X_OK):
        shell = "/bin/zsh" if os.access("/bin/zsh", os.X_OK) else "/bin/bash"
    try:
        result = subprocess.run(
            [shell, "-lic", f"command -v {command}"],
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in reversed(result.stdout.splitlines()):
        candidate = line.strip()
        if candidate.startswith("/") and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


_cached_executable: str | None = None


def resolve_codex_executable() -> str | None:
    """찾은 codex 경로를 캐시한다(자동 시작 PATH에선 매번 로그인 셸을 띄우는 비용이 큼).
    캐시된 파일이 사라졌거나 실행에 실패하면 clear_codex_executable_cache()로 비운다."""
    global _cached_executable
    cached = _cached_executable
    if cached and os.path.isfile(cached) and os.access(cached, os.X_OK):
        return cached
    found = find_codex_executable()
    _cached_executable = found if found and os.path.isabs(found) else None
    return found


def clear_codex_executable_cache() -> None:
    global _cached_executable
    _cached_executable = None


_AUTH_HINTS = ("auth", "login", "unauthorized", "401", "token", "credential", "sign in", "not logged")


def describe_rpc_error(error: object) -> str:
    """JSON-RPC error를 짧은 안내로. 인증 관련일 때만 login을 안내한다."""
    message = ""
    code = None
    if isinstance(error, dict):
        message = str(error.get("message") or "")
        code = error.get("code")
    elif error is not None:
        message = str(error)
    lowered = message.lower()
    if code == 401 or any(hint in lowered for hint in _AUTH_HINTS):
        return "인증 필요: 터미널에서 `codex login` 실행"
    short = " ".join(message.split())[:60] or (f"code {code}" if code is not None else "알 수 없는 오류")
    return f"Codex 오류: {short}"


def _codex_subprocess_env(executable: str) -> dict[str, str]:
    env = os.environ.copy()
    bin_dir = str(Path(executable).parent)
    current = env.get("PATH", "")
    env["PATH"] = bin_dir + os.pathsep + current if current else bin_dir
    return env


MAX_BUFFER_BYTES = 4 * 1024 * 1024


class JsonLineReader:
    """app-server stdout을 줄 단위 JSON으로 읽는다.

    select + TextIOWrapper.readline은 줄 일부만 도착하면 readline에서 무기한 멈춘다.
    여기서는 원시 fd를 os.read로 읽고 부분 행은 버퍼에 남겨, 절대 마감(monotonic) 안에서만 기다린다.
    한 번에 여러 메시지가 도착해도 남은 메시지는 다음 호출에서 쓴다.
    """

    def __init__(self, stream) -> None:
        self._fd = stream.fileno()
        self._buffer = b""
        self._eof = False

    def _next_line(self) -> bytes | None:
        if b"\n" not in self._buffer:
            return None
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line

    def read_response(self, request_id: int, deadline: float) -> dict:
        while True:
            line = self._next_line()
            while line is not None:
                try:
                    payload = json.loads(line) if line.strip() else None
                except ValueError:
                    payload = None  # JSON이 아닌 로그 줄은 건너뛴다
                if isinstance(payload, dict) and payload.get("id") == request_id:
                    return payload
                line = self._next_line()
            if self._eof:
                raise ConnectionError("Codex app-server가 응답 전에 종료됨")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Codex app-server 응답 없음 (id={request_id})")
            ready, _, _ = select.select([self._fd], [], [], remaining)
            if not ready:
                continue
            chunk = os.read(self._fd, 65536)
            if not chunk:
                self._eof = True
                continue
            self._buffer += chunk
            if len(self._buffer) > MAX_BUFFER_BYTES:
                raise ValueError("Codex app-server 응답이 너무 큼")


def _read_json_response(proc: subprocess.Popen, request_id: int, timeout: float = 15.0) -> dict:
    assert proc.stdout is not None
    reader = getattr(proc, "_usage_json_reader", None)
    if reader is None:
        reader = JsonLineReader(proc.stdout)
        proc._usage_json_reader = reader  # type: ignore[attr-defined]
    return reader.read_response(request_id, time.monotonic() + timeout)


def _send(proc: subprocess.Popen, message: dict) -> None:
    assert proc.stdin is not None
    proc.stdin.write((json.dumps(message) + "\n").encode())
    proc.stdin.flush()


def _error(now: datetime, message: str) -> CodexUsage:
    return CodexUsage(None, 0, None, 0, fetched_at=now, error=message)


def _stop(proc: subprocess.Popen) -> None:
    """terminate → (안 끝나면) kill → wait, 그리고 파이프를 닫는다."""
    for stream in (proc.stdin,):
        try:
            if stream is not None:
                stream.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            pass
    try:
        if proc.stdout is not None:
            proc.stdout.close()
    except Exception:  # noqa: BLE001
        pass


class CodexFetcher:
    def __init__(self, timeout: float = 15.0) -> None:
        self._timeout = timeout

    def _read_account(self, proc: subprocess.Popen) -> str | None:
        """계정은 부가 정보라 실패해도 사용량 조회 결과는 그대로 쓴다."""
        try:
            _send(proc, {"jsonrpc": "2.0", "id": 3, "method": "account/read", "params": {}})
            return parse_codex_account(_read_json_response(proc, request_id=3, timeout=min(self._timeout, 5.0)))
        except Exception:  # noqa: BLE001
            return None

    def fetch(self) -> CodexUsage:
        now = datetime.now(timezone.utc)
        executable = resolve_codex_executable()
        if executable is None:
            return _error(now, "codex CLI가 설치되지 않았습니다")
        proc: subprocess.Popen | None = None
        try:
            proc = subprocess.Popen(
                [executable, "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=_codex_subprocess_env(executable),
            )

            _send(proc, {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "usage-tracker", "version": "0.1.0"}},
            })
            init = _read_json_response(proc, request_id=1, timeout=self._timeout)
            if "error" in init:
                return _error(now, describe_rpc_error(init["error"]))
            # 프로토콜: initialize 응답을 받은 뒤 initialized 알림을 보내야 다른 요청을 받는다.
            _send(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})

            _send(proc, {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "account/rateLimits/read",
                "params": {},
            })
            payload = _read_json_response(proc, request_id=2, timeout=self._timeout)

            if "error" in payload:
                return _error(now, describe_rpc_error(payload["error"]))

            result = payload.get("result")
            if not isinstance(result, dict):
                return _error(now, "Codex 응답 형식을 읽을 수 없음")
            usage = parse_codex_rate_limits(result)
            usage.account = self._read_account(proc)
            return usage
        except (FileNotFoundError, PermissionError):
            clear_codex_executable_cache()
            return _error(now, "codex CLI가 설치되지 않았습니다")
        except TimeoutError:
            return _error(now, "Codex 응답 없음 (시간 초과)")
        except ConnectionError:
            return _error(now, "Codex app-server가 비정상 종료됨")
        except (KeyError, TypeError, AttributeError, ValueError):
            return _error(now, "Codex 응답 형식을 읽을 수 없음")
        except Exception as exc:  # noqa: BLE001
            return _error(now, f"Codex 조회 실패: {type(exc).__name__}")
        finally:
            # 시간 초과·오류 때도 app-server 프로세스와 파이프가 남지 않게 한다.
            if proc is not None:
                _stop(proc)
