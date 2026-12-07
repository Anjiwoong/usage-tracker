import json
import os
import subprocess
from pathlib import Path

from usage_tracker.codex_fetcher import (
    CodexFetcher,
    _codex_subprocess_env,
    find_codex_executable,
    format_plan_label,
    parse_codex_rate_limits,
)

FIXTURE = Path(__file__).parent / "fixtures" / "codex_rate_limits.json"


def test_format_plan_label():
    assert format_plan_label("team") == "Team"
    assert format_plan_label("plus") == "Plus"
    assert format_plan_label("unknown_tier") == "Unknown Tier"
    assert format_plan_label(None) == "Codex"


def test_parse_codex_rate_limits():
    data = json.loads(FIXTURE.read_text())
    usage = parse_codex_rate_limits(data)

    assert usage.five_hour_used_percent == 52.0
    assert usage.five_hour_reset_seconds > 0
    assert usage.seven_day_used_percent == 41.0
    assert usage.seven_day_reset_seconds > 0
    assert usage.plan_type == "team"
    assert usage.error is None


def test_fetch_via_mocked_subprocess(monkeypatch):
    fixture_result = json.loads(FIXTURE.read_text())

    class FakeProcess:
        def __init__(self):
            self._responses = iter([
                '{"id":1,"result":{"userAgent":"test"}}\n',
                '{"method":"remoteControl/status/changed","params":{}}\n',
                json.dumps({"id": 2, "result": fixture_result}) + "\n",
            ])

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        @property
        def stdin(self):
            return self

        @property
        def stdout(self):
            return self

        def write(self, data):
            pass

        def flush(self):
            pass

        def readline(self):
            return next(self._responses)

    monkeypatch.setattr(
        "usage_tracker.codex_fetcher.find_codex_executable",
        lambda: "codex",
    )
    monkeypatch.setattr(
        "usage_tracker.codex_fetcher.subprocess.Popen",
        lambda *args, **kwargs: FakeProcess(),
    )
    monkeypatch.setattr(
        "usage_tracker.codex_fetcher._read_json_response",
        lambda proc, request_id, timeout=15.0: (
            {"id": 1, "result": {}}
            if request_id == 1
            else {"id": 2, "result": fixture_result}
        ),
    )

    usage = CodexFetcher().fetch()
    assert usage.five_hour_used_percent == 52.0
    assert usage.error is None


def test_find_codex_executable_asks_login_shell_when_path_misses(monkeypatch, tmp_path):
    binary = tmp_path / "bin" / "codex"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setattr("usage_tracker.codex_fetcher.shutil.which", lambda _name: None)

    def fake_run(args, **kwargs):
        assert args == ["/bin/zsh", "-lic", "command -v codex"]
        return subprocess.CompletedProcess(args, 0, stdout=f"nvm ready\n{binary}\n", stderr="")

    monkeypatch.setattr("usage_tracker.codex_fetcher.subprocess.run", fake_run)

    assert find_codex_executable() == str(binary)


def test_fetch_uses_resolved_codex_and_puts_its_bin_on_path(monkeypatch, tmp_path):
    binary = tmp_path / "bin" / "codex"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setattr("usage_tracker.codex_fetcher.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "usage_tracker.codex_fetcher.find_codex_executable",
        lambda: str(binary),
    )
    captured: dict[str, object] = {}

    class FakeProcess:
        def __init__(self):
            self.stdin = self
            self.stdout = self

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def write(self, data):
            pass

        def flush(self):
            pass

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["path"] = kwargs["env"]["PATH"]
        return FakeProcess()

    monkeypatch.setattr("usage_tracker.codex_fetcher.subprocess.Popen", fake_popen)
    fixture_result = json.loads(FIXTURE.read_text())
    monkeypatch.setattr(
        "usage_tracker.codex_fetcher._read_json_response",
        lambda proc, request_id, timeout=15.0: (
            {"id": 1, "result": {}}
            if request_id == 1
            else {"id": 2, "result": fixture_result}
        ),
    )

    usage = CodexFetcher().fetch()

    assert usage.error is None
    assert captured["cmd"] == [str(binary), "app-server"]
    assert str(captured["path"]).split(os.pathsep)[0] == str(binary.parent)


def test_codex_subprocess_env_keeps_symlink_bin_on_path(tmp_path):
    real = tmp_path / "lib" / "codex"
    real.parent.mkdir()
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    link_dir = tmp_path / "bin"
    link_dir.mkdir()
    link = link_dir / "codex"
    link.symlink_to(real)

    env = _codex_subprocess_env(str(link))

    assert env["PATH"].split(os.pathsep)[0] == str(link_dir)


def test_parse_without_secondary_has_no_weekly_data():
    usage = parse_codex_rate_limits({"rateLimits": {"primary": {"usedPercent": 10, "resetsAt": 4102444800}}})
    assert usage.five_hour_used_percent == 10.0
    assert usage.five_hour_resets_at is not None
    assert usage.five_hour_resets_at.timestamp() == 4102444800
    assert usage.seven_day_used_percent is None
    assert usage.seven_day_resets_at is None


def test_fetch_timeout_stops_app_server(monkeypatch):
    stopped = []

    class FakeProcess:
        def __init__(self):
            self.stdin = self
            self.stdout = self

        def write(self, data):
            pass

        def flush(self):
            pass

        def terminate(self):
            stopped.append("terminate")

        def wait(self, timeout=None):
            return 0

    def no_response(proc, request_id, timeout=15.0):
        raise TimeoutError("no response")

    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: "codex")
    monkeypatch.setattr("usage_tracker.codex_fetcher.subprocess.Popen", lambda *a, **k: FakeProcess())
    monkeypatch.setattr("usage_tracker.codex_fetcher._read_json_response", no_response)

    usage = CodexFetcher().fetch()
    assert usage.error == "Codex 응답 없음 (시간 초과)"
    assert usage.five_hour_used_percent is None
    assert stopped == ["terminate"]


# ---------------------------------------------------------------- 실제 파이프로 읽기 검증

import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

import pytest  # noqa: E402

from usage_tracker import codex_fetcher  # noqa: E402
from usage_tracker.codex_fetcher import _read_json_response, describe_rpc_error  # noqa: E402


def spawn_child(code: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def test_two_messages_written_at_once_are_both_read():
    child = spawn_child(
        "import sys,time\n"
        "sys.stdout.write('{\"method\":\"notice\"}\\n{\"id\":1,\"result\":{}}\\n{\"id\":2,\"result\":{\"ok\":1}}\\n')\n"
        "sys.stdout.flush(); time.sleep(5)\n"
    )
    try:
        start = time.monotonic()
        assert _read_json_response(child, 1, timeout=2.0) == {"id": 1, "result": {}}
        # 두 번째 응답은 이미 내부 버퍼에 있다 — select로 기다리지 않고 바로 반환해야 한다
        assert _read_json_response(child, 2, timeout=2.0) == {"id": 2, "result": {"ok": 1}}
        assert time.monotonic() - start < 1.5
    finally:
        codex_fetcher._stop(child)


def test_partial_line_then_stall_respects_timeout():
    child = spawn_child("import sys,time\nsys.stdout.write('{\"id\":'); sys.stdout.flush(); time.sleep(30)\n")
    try:
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            _read_json_response(child, 1, timeout=0.3)
        assert time.monotonic() - start < 1.5
    finally:
        codex_fetcher._stop(child)
    assert child.poll() is not None  # 종료됨
    assert child.stdout.closed and child.stdin.closed


def test_non_json_lines_are_ignored():
    child = spawn_child(
        "import sys,time\n"
        "sys.stdout.write('WARN starting up\\n\\n[1,2]\\n{\"id\":3,\"result\":{}}\\n'); sys.stdout.flush(); time.sleep(5)\n"
    )
    try:
        assert _read_json_response(child, 3, timeout=2.0)["id"] == 3
    finally:
        codex_fetcher._stop(child)


def test_early_exit_is_connection_error_not_hang():
    child = spawn_child("import sys\nsys.stdout.write('{\"id\":'); sys.stdout.flush()\n")
    try:
        with pytest.raises(ConnectionError):
            _read_json_response(child, 1, timeout=5.0)
    finally:
        codex_fetcher._stop(child)


def test_stop_kills_process_that_ignores_terminate():
    child = spawn_child(
        "import signal,sys,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "sys.stdout.write('ready\\n'); sys.stdout.flush(); time.sleep(60)\n"
    )
    child.stdout.readline()
    start = time.monotonic()
    codex_fetcher._stop(child)
    assert child.poll() is not None
    assert time.monotonic() - start < 5


# ---------------------------------------------------------------- 가짜 app-server로 전체 fetch 검증

FAKE_SERVER = r'''
import json, sys
log = open(sys.argv[1], "w")
def read():
    line = sys.stdin.readline()
    log.write(line); log.flush()
    return json.loads(line)
init = read()
assert init["method"] == "initialize"
sys.stdout.write(json.dumps({"id": init["id"], "result": {}}) + "\n" + json.dumps({"method": "notice"}) + "\n")
sys.stdout.flush()
notice = read()
if notice.get("method") != "initialized" or "id" in notice:
    sys.exit(3)   # 핸드셰이크 위반이면 응답하지 않고 종료
req = read()
assert req["method"] == "account/rateLimits/read"
sys.stdout.write(json.dumps({"id": req["id"], "result": RESULT}) + "\n")
sys.stdout.flush()
account = read()
assert account["method"] == "account/read"
sys.stdout.write(json.dumps({"id": account["id"], "result": ACCOUNT}) + "\n")
sys.stdout.flush()
sys.stdin.readline()
'''


def make_server(tmp_path, result: dict, account: dict | None = None) -> tuple[Path, Path]:
    log = tmp_path / "received.jsonl"
    script = tmp_path / "codex"
    script.write_text(
        f"#!{sys.executable}\nimport sys\nsys.argv = [sys.argv[0], {str(log)!r}]\nRESULT = {result!r}\nACCOUNT = {account or {}!r}\n"
        + FAKE_SERVER
    )
    script.chmod(0o755)
    return script, log


def test_fetch_sends_initialized_before_rate_limits(monkeypatch, tmp_path):
    result = json.loads(FIXTURE.read_text())
    script, log = make_server(tmp_path, result)
    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: str(script))

    usage = CodexFetcher(timeout=5).fetch()

    assert usage.error is None
    assert usage.five_hour_used_percent == 52.0
    methods = [json.loads(line).get("method") for line in log.read_text().splitlines()]
    assert methods == ["initialize", "initialized", "account/rateLimits/read", "account/read"]


def test_fetch_reads_account_email(monkeypatch, tmp_path):
    account = {"account": {"type": "chatgpt", "email": "me@example.com", "planType": "team"}}
    script, _ = make_server(tmp_path, json.loads(FIXTURE.read_text()), account)
    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: str(script))

    usage = CodexFetcher(timeout=5).fetch()

    assert usage.error is None
    assert usage.account == "me@example.com"


def test_fetch_without_account_keeps_usage(monkeypatch, tmp_path):
    script, _ = make_server(tmp_path, json.loads(FIXTURE.read_text()), {"account": None})
    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: str(script))

    usage = CodexFetcher(timeout=5).fetch()

    assert usage.error is None
    assert usage.five_hour_used_percent == 52.0
    assert usage.account is None


def test_fetch_with_stalled_server_times_out_and_coordinator_recovers(monkeypatch, tmp_path):
    from usage_tracker.refresh import RefreshCoordinator

    script = tmp_path / "codex"
    script.write_text(f"#!{sys.executable}\nimport sys,time\nsys.stdout.write('{{\"id\":'); sys.stdout.flush(); time.sleep(60)\n")
    script.chmod(0o755)
    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: str(script))

    done = threading.Event()
    results = []
    coordinator = RefreshCoordinator(
        {"codex": CodexFetcher(timeout=0.3).fetch},
        on_result=lambda r: (results.append(r), done.set()),
        dispatch=lambda fn: fn(),
    )
    start = time.monotonic()
    assert coordinator.request()
    assert done.wait(5)
    assert time.monotonic() - start < 4
    assert results[0]["codex"].error == "Codex 응답 없음 (시간 초과)"
    assert not coordinator.running


# ---------------------------------------------------------------- 응답 검증 / 오류 문구


@pytest.mark.parametrize("bad", ["NaN", float("inf"), -1, True, None, "x"])
def test_invalid_used_percent_becomes_no_data(bad):
    usage = parse_codex_rate_limits(
        {"rateLimits": {"primary": {"usedPercent": bad, "resetsAt": "nan"}, "secondary": {"usedPercent": 5}}}
    )
    assert usage.five_hour_used_percent is None
    assert usage.five_hour_resets_at is None
    assert usage.seven_day_used_percent == 5.0
    assert usage.error is None


def test_both_windows_missing_is_error():
    usage = parse_codex_rate_limits({"rateLimits": {"primary": None, "secondary": None}})
    assert usage.error == "한도 데이터 없음"


def test_rate_limits_null_is_format_error():
    with pytest.raises(ValueError):
        parse_codex_rate_limits({"rateLimits": None})


def test_over_100_percent_is_kept():
    usage = parse_codex_rate_limits({"rateLimits": {"primary": {"usedPercent": 130}}})
    assert usage.five_hour_used_percent == 130.0


@pytest.mark.parametrize(
    "error, expected",
    [
        ({"code": -32600, "message": "Not logged in: run codex login"}, "인증 필요: 터미널에서 `codex login` 실행"),
        ({"code": 401, "message": "denied"}, "인증 필요: 터미널에서 `codex login` 실행"),
        ({"code": -32601, "message": "Method not found: account/rateLimits/read"},
         "Codex 오류: Method not found: account/rateLimits/read"),
        ({"code": -32000}, "Codex 오류: code -32000"),
    ],
)
def test_describe_rpc_error(error, expected):
    assert describe_rpc_error(error) == expected


def test_rpc_error_in_fetch_is_not_always_login(monkeypatch, tmp_path):
    def fake_read(proc, request_id, timeout=15.0):
        if request_id == 1:
            return {"id": 1, "result": {}}
        return {"id": 2, "error": {"code": -32601, "message": "Method not found"}}

    class FakeProcess:
        stdin = stdout = None

        def __init__(self):
            self.stdin = self

        def write(self, data):
            pass

        def flush(self):
            pass

        def close(self):
            pass

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", lambda: "codex")
    monkeypatch.setattr("usage_tracker.codex_fetcher.subprocess.Popen", lambda *a, **k: FakeProcess())
    monkeypatch.setattr("usage_tracker.codex_fetcher._read_json_response", fake_read)
    assert CodexFetcher().fetch().error == "Codex 오류: Method not found"


# ---------------------------------------------------------------- 실행 파일 경로 캐시


def test_executable_path_is_cached_and_cleared_on_launch_failure(monkeypatch, tmp_path):
    binary = tmp_path / "codex"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    lookups = []

    def find():
        lookups.append(1)
        return str(binary)

    monkeypatch.setattr("usage_tracker.codex_fetcher.find_codex_executable", find)
    assert codex_fetcher.resolve_codex_executable() == str(binary)
    assert codex_fetcher.resolve_codex_executable() == str(binary)
    assert len(lookups) == 1  # 로그인 셸 탐색은 한 번만

    def fail(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr("usage_tracker.codex_fetcher.subprocess.Popen", fail)
    assert CodexFetcher().fetch().error == "codex CLI가 설치되지 않았습니다"
    codex_fetcher.resolve_codex_executable()
    assert len(lookups) == 2  # fetch는 캐시를 썼고, 실행 실패로 캐시를 비운 뒤 다시 탐색


def test_cache_is_dropped_when_binary_disappears(monkeypatch, tmp_path):
    binary = tmp_path / "codex"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    lookups = []
    monkeypatch.setattr(
        "usage_tracker.codex_fetcher.find_codex_executable", lambda: lookups.append(1) or str(binary)
    )
    codex_fetcher.resolve_codex_executable()
    binary.unlink()
    codex_fetcher.resolve_codex_executable()
    assert len(lookups) == 2
