from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import httpx

from usage_tracker.models import ClaudeUsage, clean_percent

CLAUDE_USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
LOGIN_HINT = "터미널에서 `claude auth login` 실행"

# macOS: Claude Code는 기본적으로 키체인에 저장하고 .credentials.json은 대체 수단이다.
# 이름 규칙은 Claude Code CLI와 같다:
#   서비스 "Claude Code-credentials" (+ CLAUDE_CONFIG_DIR가 있으면 "-" + sha256(경로)[:8])
#   계정 $USER (허용 문자 외이면 "claude-code-user")
SECURITY_BIN = "/usr/bin/security"
KEYCHAIN_SERVICE = "Claude Code-credentials"
KEYCHAIN_TIMEOUT_SECONDS = 5
KEYCHAIN_NOT_FOUND_EXIT = 44
# 인증 JSON claudeAiOauth.subscriptionType의 값(Claude Code 2.1.330 기준).
CLAUDE_PLAN_LABELS = {
    "pro": "Pro",
    "max": "Max",
    "max_5x": "Max 5x",
    "max_20x": "Max 20x",
    "team": "Team",
    "enterprise": "Enterprise",
}
_SUBSCRIPTION_TYPES = ("pro", "max", "team", "enterprise")
# rateLimitTier는 Max의 배수 구분에만 쓴다. Team도 default_claude_max_5x를 가질 수 있고,
# 요금제를 바꾼 뒤 이전 tier가 남을 수도 있어 tier만으로 요금제를 정하지 않는다.
_MAX_TIERS = {"default_claude_max_5x": "max_5x", "default_claude_max_20x": "max_20x"}
_ACCOUNT_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def format_claude_plan(plan_type: str | None) -> str | None:
    return CLAUDE_PLAN_LABELS.get(plan_type) if plan_type else None


def claude_config_dir() -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(configured) if configured else Path.home() / ".claude"


def claude_settings_paths() -> list[Path]:
    """로그인 계정 정보(oauthAccount)가 있는 Claude Code 설정 파일 후보."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    paths = [Path(configured) / ".claude.json"] if configured else []
    paths.append(Path.home() / ".claude.json")
    return paths


_account_cache: dict[Path, tuple[float, str | None]] = {}


def load_claude_account() -> str | None:
    """로그인한 계정 이메일. 설정 파일이 커서 수정 시각이 같으면 다시 읽지 않는다. 실패하면 None."""
    for path in claude_settings_paths():
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        cached = _account_cache.get(path)
        if cached is not None and cached[0] == mtime:
            email = cached[1]
        else:
            email = None
            try:
                account = json.loads(path.read_text()).get("oauthAccount")
                value = account.get("emailAddress") if isinstance(account, dict) else None
                email = value.strip() if isinstance(value, str) and value.strip() else None
            except (OSError, ValueError, AttributeError):
                pass
            _account_cache[path] = (mtime, email)
        if email:
            return email
    return None


def credentials_paths() -> list[Path]:
    """$CLAUDE_CONFIG_DIR/.credentials.json → ~/.claude/.credentials.json 순서."""
    default = Path.home() / ".claude" / ".credentials.json"
    paths = [claude_config_dir() / ".credentials.json"]
    if paths[0] != default:
        paths.append(default)
    return paths


def keychain_service_name() -> str:
    override = os.environ.get("CLAUDE_SECURESTORAGE_CONFIG_DIR")
    if override is not None:
        source = override
    else:
        source = os.environ.get("CLAUDE_CONFIG_DIR") or ""
    if not source:
        return KEYCHAIN_SERVICE
    normalized = unicodedata.normalize("NFC", source)
    return f"{KEYCHAIN_SERVICE}-{hashlib.sha256(normalized.encode()).hexdigest()[:8]}"


def keychain_account() -> str:
    user = os.environ.get("USER")
    if not user:
        try:
            import pwd

            user = pwd.getpwuid(os.getuid()).pw_name
        except Exception:  # noqa: BLE001
            user = ""
    return user if user and _ACCOUNT_RE.match(user) else "claude-code-user"


@dataclass(frozen=True)
class TokenLookup:
    token: str | None
    problem: str | None = None  # 토큰을 못 찾은 이유(사용자 안내용, 비밀 값 없음)
    source: str | None = None  # "keychain" | "file"
    plan_type: str | None = None  # CLAUDE_PLAN_LABELS의 키만


def _plan_from_oauth(oauth: dict) -> str | None:
    """아는 값만 요금제로 바꾼다. 인증 JSON의 원래 문자열은 보관하지 않는다."""
    subscription = oauth.get("subscriptionType")
    if subscription not in _SUBSCRIPTION_TYPES:
        return None
    tier = oauth.get("rateLimitTier")
    if subscription == "max" and isinstance(tier, str):
        return _MAX_TIERS.get(tier, subscription)
    return subscription


def _credentials_from_json(text: str) -> tuple[str, str | None] | None:
    """(토큰, 요금제). 요금제를 몰라도 토큰은 쓴다."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    oauth = data.get("claudeAiOauth") or data.get("claude_ai_oauth") or {}
    if not isinstance(oauth, dict):
        return None
    token = oauth.get("accessToken") or oauth.get("access_token")
    if not isinstance(token, str) or not token:
        return None
    return token, _plan_from_oauth(oauth)


def _token_from_path(path: Path) -> TokenLookup:
    if not path.is_file():
        return TokenLookup(None)
    try:
        found = _credentials_from_json(path.read_text())
    except OSError:
        return TokenLookup(None, "인증 파일을 읽을 수 없음")
    if found is None:
        return TokenLookup(None, "인증 파일 형식 오류")
    token, plan = found
    return TokenLookup(token, source="file", plan_type=plan)


def _token_from_keychain() -> TokenLookup:
    """읽기만 한다(키체인 수정·토큰 갱신 없음). 출력값은 로그에 남기지 않는다."""
    if not os.path.isfile(SECURITY_BIN):
        return TokenLookup(None)
    try:
        result = subprocess.run(
            [
                SECURITY_BIN,
                "find-generic-password",
                "-a",
                keychain_account(),
                "-s",
                keychain_service_name(),
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=KEYCHAIN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return TokenLookup(None, "키체인 응답 시간 초과 (잠금 해제 확인)")
    except OSError:
        return TokenLookup(None, "키체인을 읽을 수 없음")
    if result.returncode == KEYCHAIN_NOT_FOUND_EXIT:
        return TokenLookup(None)
    if result.returncode != 0:
        return TokenLookup(None, "키체인 접근 거부 또는 잠김 (허용 후 새로고침)")
    found = _credentials_from_json(result.stdout.strip())
    if found is None:
        return TokenLookup(None, "키체인 인증 정보 형식 오류")
    token, plan = found
    return TokenLookup(token, source="keychain", plan_type=plan)


def find_access_token() -> TokenLookup:
    lookups = []
    if sys.platform == "darwin":
        lookups.append(_token_from_keychain)
    lookups.extend(lambda path=path: _token_from_path(path) for path in credentials_paths())
    problem = None
    for lookup in lookups:
        found = lookup()
        if found.token:
            return found
        problem = problem or found.problem
    return TokenLookup(None, problem)


def load_access_token() -> str | None:
    return find_access_token().token


def _parse_resets_at(resets_at: object) -> datetime | None:
    if not resets_at or not isinstance(resets_at, str):
        return None
    try:
        reset_dt = datetime.fromisoformat(resets_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if reset_dt.tzinfo is None:
        reset_dt = reset_dt.replace(tzinfo=timezone.utc)
    return reset_dt


def _reset_seconds(reset_dt: datetime | None, now: datetime) -> int:
    if reset_dt is None:
        return 0
    return max(0, int((reset_dt - now).total_seconds()))


def _bucket_utilization(bucket: dict | None) -> float | None:
    """한도 정보가 없거나 잘못된 값이면 None — 0%로 꾸미지 않는다(검증 방침: models.clean_percent)."""
    if not bucket:
        return None
    for key in ("utilization", "used_percentage"):
        if bucket.get(key) is not None:
            return clean_percent(bucket.get(key))
    return None


def parse_claude_usage(data: dict) -> ClaudeUsage:
    now = datetime.now(timezone.utc)
    if not isinstance(data, dict):
        raise ValueError("Claude 응답 형식 오류")
    five_hour = data.get("five_hour") if isinstance(data.get("five_hour"), dict) else None
    seven_day = data.get("seven_day") if isinstance(data.get("seven_day"), dict) else None
    five_reset = _parse_resets_at(five_hour.get("resets_at") if five_hour else None)
    seven_reset = _parse_resets_at(seven_day.get("resets_at") if seven_day else None)

    five_used, week_used = _bucket_utilization(five_hour), _bucket_utilization(seven_day)
    return ClaudeUsage(
        # 두 한도 모두 값이 없으면 오류로 보고 이전 정상 값을 보존한다.
        error="한도 데이터 없음" if five_used is None and week_used is None else None,
        five_hour_used_percent=five_used,
        five_hour_reset_seconds=_reset_seconds(five_reset, now),
        seven_day_used_percent=week_used,
        seven_day_reset_seconds=_reset_seconds(seven_reset, now),
        fetched_at=now,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=seven_reset,
    )


def _error(now: datetime, message: str) -> ClaudeUsage:
    return ClaudeUsage(None, 0, None, 0, fetched_at=now, error=message)


def _retry_after(response: httpx.Response | None) -> float | None:
    """Retry-After 헤더(초)를 읽는다. 없거나 날짜 형식이면 None."""
    try:
        raw = response.headers.get("retry-after") if response is not None else None
        value = float(raw) if raw is not None else None
    except (AttributeError, TypeError, ValueError):
        return None
    return value if value is not None and value > 0 else None


def _status_message(status: int | str) -> str:
    if status in (401, 403):
        return f"인증 만료 ({status}): 터미널에서 claude를 한 번 실행하면 토큰이 갱신됩니다"
    if status == 429:
        return "요청이 많아 잠시 제한됨 (429): 간격을 늘려 다시 시도합니다"
    return f"Claude 서버 오류 ({status})"


class ClaudeFetcher:
    def fetch(self) -> ClaudeUsage:
        now = datetime.now(timezone.utc)
        lookup = find_access_token()
        token = lookup.token
        if not token:
            if lookup.problem:
                return _error(now, lookup.problem)
            return _error(now, f"로그인 필요: {LOGIN_HINT}")

        headers = {
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
        }

        try:
            with httpx.Client(timeout=15.0) as client:
                response = client.get(CLAUDE_USAGE_URL, headers=headers)
                response.raise_for_status()
                return replace(
                    parse_claude_usage(response.json()),
                    plan_type=lookup.plan_type,
                    account=load_claude_account(),
                )
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            usage = _error(now, _status_message(status))
            if status == 429:
                usage.rate_limited = True
                usage.retry_after_seconds = _retry_after(exc.response)
            return usage
        except (ValueError, TypeError, AttributeError):
            return _error(now, "Claude 응답 형식을 읽을 수 없음")
        except httpx.TimeoutException:
            return _error(now, "응답 시간 초과: 네트워크를 확인하세요")
        except httpx.RequestError:
            return _error(now, "네트워크 연결 실패")
        except Exception as exc:  # noqa: BLE001
            return _error(now, f"조회 실패: {type(exc).__name__}")
