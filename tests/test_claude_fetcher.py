import hashlib
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from usage_tracker import claude_fetcher
from usage_tracker.claude_fetcher import (
    ClaudeFetcher,
    TokenLookup,
    find_access_token,
    keychain_service_name,
    parse_claude_usage,
)
from usage_tracker.state import StateStore
from usage_tracker.popover import build_menu_lines, menubar_entries
from usage_tracker.models import Thresholds

FIXTURE = Path(__file__).parent / "fixtures" / "claude_usage.json"
CREDS = json.dumps({"claudeAiOauth": {"accessToken": "fake-token"}})


def mock_client(response=None, exc=None, seen=None):
    class MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, headers=None):
            if seen is not None:
                seen.update(headers)
            if exc is not None:
                raise exc
            return response

    return MockClient


class JsonResponse:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=None, response=self)

    def json(self):
        return self._data


def use_token(monkeypatch, token="fake-token"):
    monkeypatch.setattr(
        "usage_tracker.claude_fetcher.find_access_token", lambda: TokenLookup(token, source="file")
    )


# ------------------------------------------------------------------ 파싱


def test_parse_claude_usage():
    usage = parse_claude_usage(json.loads(FIXTURE.read_text()))
    assert usage.five_hour_used_percent == 23.5
    assert usage.five_hour_reset_seconds > 0
    assert usage.seven_day_used_percent == 41.2
    assert usage.error is None
    assert usage.five_hour_resets_at.isoformat() == "2030-06-12T14:30:00+00:00"


def test_parse_missing_buckets_are_none_not_zero():
    usage = parse_claude_usage({"five_hour": {"utilization": 12.0, "resets_at": None}, "seven_day": None})
    assert usage.five_hour_used_percent == 12.0
    assert usage.five_hour_resets_at is None
    assert usage.seven_day_used_percent is None
    assert usage.error is None


@pytest.mark.parametrize("bad", ["NaN", float("nan"), float("inf"), "inf", -5, True, "abc", [], {}])
def test_invalid_utilization_becomes_no_data(bad):
    usage = parse_claude_usage({"five_hour": {"utilization": bad}, "seven_day": {"utilization": 30}})
    assert usage.five_hour_used_percent is None
    assert usage.seven_day_used_percent == 30.0


def test_over_100_is_kept_not_clamped():
    usage = parse_claude_usage({"five_hour": {"utilization": 120}})
    assert usage.five_hour_used_percent == 120.0


def test_nan_does_not_break_menu():
    """재현 사례: {'five_hour': {'utilization': 'NaN'}} → 예전엔 메뉴 생성 시 ValueError."""
    usage = parse_claude_usage({"five_hour": {"utilization": "NaN"}, "seven_day": {"utilization": 10}})
    store = StateStore()
    store.update("claude", usage)
    text = "\n".join(line.text for line in build_menu_lines(store, usage.fetched_at, Thresholds(), 60))
    assert "한도 데이터 없음" in text
    assert [e.text for e in menubar_entries(store, usage.fetched_at, Thresholds())][0] == "—"  # 메뉴바는 5시간 기준


def test_all_windows_missing_is_error_so_last_good_is_kept():
    usage = parse_claude_usage({"five_hour": None, "seven_day": {"utilization": None}})
    assert usage.error == "한도 데이터 없음"


@pytest.mark.parametrize("bad", [None, [], "x"])
def test_non_dict_response_is_format_error(monkeypatch, bad):
    use_token(monkeypatch)
    monkeypatch.setattr(httpx, "Client", mock_client(JsonResponse(bad)))
    assert ClaudeFetcher().fetch().error == "Claude 응답 형식을 읽을 수 없음"


# ------------------------------------------------------------------ 토큰 조회


def fake_security(monkeypatch, tmp_path, *, returncode=0, stdout=CREDS, exc=None, calls=None):
    security = tmp_path / "security"
    security.write_text("")
    monkeypatch.setattr("usage_tracker.claude_fetcher.SECURITY_BIN", str(security))
    monkeypatch.setattr("usage_tracker.claude_fetcher.sys.platform", "darwin")

    def run(args, **kwargs):
        if calls is not None:
            calls.append((args, kwargs))
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr("usage_tracker.claude_fetcher.subprocess.run", run)
    return security


def test_keychain_lookup_uses_security_with_policy_names_and_timeout(monkeypatch, tmp_path):
    calls = []
    security = fake_security(monkeypatch, tmp_path, calls=calls)
    monkeypatch.setenv("USER", "someone")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_SECURESTORAGE_CONFIG_DIR", raising=False)

    found = find_access_token()

    assert found == TokenLookup("fake-token", source="keychain")
    args, kwargs = calls[0]
    assert args == [
        str(security), "find-generic-password", "-a", "someone", "-s", "Claude Code-credentials", "-w",
    ]
    assert kwargs["timeout"] == claude_fetcher.KEYCHAIN_TIMEOUT_SECONDS
    # 읽기 전용: 수정/삭제 명령을 쓰지 않는다
    assert not any(cmd in args for cmd in ("add-generic-password", "delete-generic-password"))


def test_security_bin_is_absolute_system_path():
    source = Path(claude_fetcher.__file__).read_text()
    assert 'SECURITY_BIN = "/usr/bin/security"' in source


def test_keychain_service_name_with_claude_config_dir(monkeypatch):
    monkeypatch.delenv("CLAUDE_SECURESTORAGE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/Users/x/.claude-work")
    digest = hashlib.sha256(b"/Users/x/.claude-work").hexdigest()[:8]
    assert keychain_service_name() == f"Claude Code-credentials-{digest}"
    monkeypatch.setenv("CLI_CONFIG_DIR", "/ignored")  # CLI_CONFIG_DIR는 정책에 없음
    assert keychain_service_name() == f"Claude Code-credentials-{digest}"


def test_invalid_user_name_uses_fallback_account(monkeypatch):
    monkeypatch.setenv("USER", "bad name!")
    assert claude_fetcher.keychain_account() == "claude-code-user"


def test_keychain_missing_falls_back_to_config_dir_then_home_file(monkeypatch, tmp_path):
    fake_security(monkeypatch, tmp_path, returncode=44, stdout="")
    config_file = tmp_path / "cfg" / ".credentials.json"
    home_file = tmp_path / "home" / ".credentials.json"
    home_file.parent.mkdir()
    home_file.write_text(json.dumps({"claudeAiOauth": {"accessToken": "home-token"}}))
    monkeypatch.setattr("usage_tracker.claude_fetcher.credentials_paths", lambda: [config_file, home_file])
    assert find_access_token() == TokenLookup("home-token", source="file")

    config_file.parent.mkdir()
    config_file.write_text(CREDS)
    assert find_access_token() == TokenLookup("fake-token", source="file")


def test_credentials_paths_order(monkeypatch, tmp_path):
    monkeypatch.undo()  # conftest의 차단을 풀고 경로 계산만 확인(파일은 읽지 않음)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    paths = claude_fetcher.credentials_paths()
    assert paths == [tmp_path / "cfg" / ".credentials.json", Path.home() / ".claude" / ".credentials.json"]
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert claude_fetcher.credentials_paths() == [Path.home() / ".claude" / ".credentials.json"]


@pytest.mark.parametrize(
    "kwargs, problem",
    [
        ({"returncode": 44, "stdout": ""}, None),
        ({"returncode": 51, "stdout": ""}, "키체인 접근 거부 또는 잠김 (허용 후 새로고침)"),
        ({"exc": subprocess.TimeoutExpired("security", 5)}, "키체인 응답 시간 초과 (잠금 해제 확인)"),
        ({"stdout": "not json"}, "키체인 인증 정보 형식 오류"),
    ],
)
def test_keychain_problems_are_distinguished(monkeypatch, tmp_path, kwargs, problem):
    fake_security(monkeypatch, tmp_path, **kwargs)
    found = find_access_token()
    assert found.token is None
    assert found.problem == problem


def test_fetch_messages_for_missing_and_denied(monkeypatch, tmp_path):
    fake_security(monkeypatch, tmp_path, returncode=44, stdout="")
    assert ClaudeFetcher().fetch().error == "로그인 필요: 터미널에서 `claude auth login` 실행"
    fake_security(monkeypatch, tmp_path, returncode=51, stdout="")
    assert "키체인 접근 거부" in ClaudeFetcher().fetch().error


def test_non_macos_skips_keychain(monkeypatch, tmp_path):
    calls = []
    fake_security(monkeypatch, tmp_path, calls=calls)
    monkeypatch.setattr("usage_tracker.claude_fetcher.sys.platform", "linux")
    assert find_access_token().token is None
    assert calls == []


def test_malformed_credentials_file(monkeypatch, tmp_path):
    path = tmp_path / ".credentials.json"
    path.write_text("{broken")
    monkeypatch.setattr("usage_tracker.claude_fetcher.credentials_paths", lambda: [path])
    monkeypatch.setattr("usage_tracker.claude_fetcher.sys.platform", "linux")
    assert find_access_token() == TokenLookup(None, "인증 파일 형식 오류")


# ------------------------------------------------------------------ HTTP


def test_fetch_success(monkeypatch):
    seen = {}
    use_token(monkeypatch)
    monkeypatch.setattr(httpx, "Client", mock_client(JsonResponse(json.loads(FIXTURE.read_text())), seen=seen))
    usage = ClaudeFetcher().fetch()
    assert usage.five_hour_used_percent == 23.5
    assert usage.error is None
    assert seen["Authorization"] == "Bearer fake-token"
    assert seen["anthropic-beta"] == "oauth-2025-04-20"


def test_fetch_auth_error(monkeypatch):
    use_token(monkeypatch)
    monkeypatch.setattr(httpx, "Client", mock_client(JsonResponse({}, status=401)))
    error = ClaudeFetcher().fetch().error
    assert "401" in error
    assert "claude를 한 번 실행하면 토큰이 갱신됩니다" in error


def test_fetch_network_error_is_short(monkeypatch):
    use_token(monkeypatch)
    monkeypatch.setattr(httpx, "Client", mock_client(exc=httpx.ConnectError("boom")))
    usage = ClaudeFetcher().fetch()
    assert usage.error == "네트워크 연결 실패"
    assert usage.five_hour_used_percent is None


def test_fetch_rate_limited_marks_usage(monkeypatch):
    use_token(monkeypatch)
    response = JsonResponse({}, status=429)
    response.headers = {"retry-after": "120"}
    monkeypatch.setattr(httpx, "Client", mock_client(response))
    usage = ClaudeFetcher().fetch()
    assert "429" in usage.error
    assert usage.rate_limited is True
    assert usage.retry_after_seconds == 120


def test_fetch_rate_limited_without_headers(monkeypatch):
    use_token(monkeypatch)
    monkeypatch.setattr(httpx, "Client", mock_client(JsonResponse({}, status=429)))
    usage = ClaudeFetcher().fetch()
    assert usage.rate_limited is True
    assert usage.retry_after_seconds is None
