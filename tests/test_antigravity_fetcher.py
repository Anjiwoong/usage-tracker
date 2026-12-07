import json
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.helpers import NOW
from usage_tracker import antigravity_fetcher as af
from usage_tracker.models import ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY, display_percent, usage_windows
from usage_tracker.refresh import ThrottledFetch, error_usage

FIXTURE = Path(__file__).parent / "fixtures" / "agy_usage.json"
REAL_FIND = af.find_agy_executable  # conftest가 테스트마다 바꾸기 전의 원래 함수


def fixture_payload() -> dict:
    return json.loads(FIXTURE.read_text())


def test_parse_groups_into_two_services():
    results = af.parse_agy_usage(fixture_payload(), NOW)
    gemini = results[ANTIGRAVITY_GEMINI]
    assert gemini.error is None
    # 남은 비율 0.29 → 71% 사용. 부동소수 오차로 70%가 되면 안 된다.
    assert gemini.five_hour_used_percent == 71.0
    assert display_percent(gemini.five_hour_used_percent) == 71
    assert gemini.seven_day_used_percent == 29.0
    assert gemini.five_hour_resets_at == datetime(2026, 11, 22, 5, 0, tzinfo=timezone.utc)
    assert gemini.five_hour_reset_seconds == 2 * 3600

    third = results[ANTIGRAVITY_THIRD_PARTY]
    assert third.error is None
    assert third.five_hour_used_percent == 0.0
    # 1970-01-01은 '시각 없음'으로 본다(이미 지난 리셋으로 보면 '리셋됨 · 새 값 대기'가 됨).
    assert third.five_hour_resets_at is None and third.seven_day_resets_at is None
    five, _week = usage_windows(third)
    assert five.is_current(NOW)


def test_window_by_id_when_window_field_missing():
    payload = fixture_payload()
    for group in payload["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            bucket.pop("window")
    results = af.parse_agy_usage(payload, NOW)
    assert results[ANTIGRAVITY_GEMINI].five_hour_used_percent == 71.0
    assert results[ANTIGRAVITY_GEMINI].seven_day_used_percent == 29.0


def test_group_by_name_when_ids_unknown():
    payload = fixture_payload()
    for group in payload["command"]["data"]["groups"]:
        for bucket in group["buckets"]:
            bucket["id"] = "x"
    results = af.parse_agy_usage(payload, NOW)
    assert results[ANTIGRAVITY_GEMINI].five_hour_used_percent == 71.0
    assert results[ANTIGRAVITY_THIRD_PARTY].error is None


@pytest.mark.parametrize("bad", [None, True, "abc", -0.1, float("nan"), {}])
def test_invalid_fraction_is_missing_not_zero(bad):
    payload = fixture_payload()
    for bucket in payload["command"]["data"]["groups"][0]["buckets"]:
        bucket["remaining_fraction"] = bad
    gemini = af.parse_agy_usage(payload, NOW)[ANTIGRAVITY_GEMINI]
    assert gemini.five_hour_used_percent is None and gemini.seven_day_used_percent is None
    assert gemini.error == "한도 데이터 없음"


def test_fraction_above_one_is_zero_used():
    payload = fixture_payload()
    payload["command"]["data"]["groups"][0]["buckets"][1]["remaining_fraction"] = 1.2
    assert af.parse_agy_usage(payload, NOW)[ANTIGRAVITY_GEMINI].five_hour_used_percent == 0.0


def test_missing_group_is_error_for_that_service_only():
    payload = fixture_payload()
    payload["command"]["data"]["groups"] = payload["command"]["data"]["groups"][:1]
    results = af.parse_agy_usage(payload, NOW)
    assert results[ANTIGRAVITY_GEMINI].error is None
    assert results[ANTIGRAVITY_THIRD_PARTY].error == "한도 데이터 없음"


def test_not_logged_in_status():
    payload = {"status": "ERROR", "response": "You are not logged into Antigravity."}
    results = af.parse_agy_usage(payload, NOW)
    assert all(r.error == af.LOGIN_MESSAGE for r in results.values())


def test_unknown_shape_raises():
    with pytest.raises(ValueError):
        af.parse_agy_usage({"status": "SUCCESS"}, NOW)
    with pytest.raises(ValueError):
        af.parse_agy_usage([], NOW)


# ---------------------------------------------------------------- 실행


class FakeRun:
    def __init__(self, stdout=b"", stderr=b"", returncode=0, exc=None):
        self.calls = []
        self.stdout, self.stderr, self.returncode, self.exc = stdout, stderr, returncode, exc

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.exc is not None:
            raise self.exc
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, self.stderr)


@pytest.fixture
def agy(monkeypatch, tmp_path):
    exe = tmp_path / "bin" / "agy"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setattr(af, "find_agy_executable", lambda: str(exe))
    return exe


def install(monkeypatch, fake):
    monkeypatch.setattr(af.subprocess, "run", fake)
    return fake


def test_fetch_runs_cli_once_for_both_groups(monkeypatch, agy):
    fake = install(monkeypatch, FakeRun(FIXTURE.read_bytes()))
    fetcher = af.AntigravityFetcher()
    gemini = fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    third = fetcher.fetch_group(ANTIGRAVITY_THIRD_PARTY)
    assert gemini.five_hour_used_percent == 71.0 and third.error is None
    assert len(fake.calls) == 1
    args, kwargs = fake.calls[0]
    assert args == [str(agy), "usage", "--json"]
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["env"]["PATH"].startswith(str(agy.parent))


def test_concurrent_group_fetches_share_one_run(monkeypatch, agy):
    fake = install(monkeypatch, FakeRun(FIXTURE.read_bytes()))
    fetcher = af.AntigravityFetcher()
    results = {}
    threads = [
        threading.Thread(target=lambda s=s: results.__setitem__(s, fetcher.fetch_group(s)))
        for s in (ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake.calls) == 1 and len(results) == 2


def test_shared_result_expires_and_invalidate_forces_rerun(monkeypatch, agy):
    fake = install(monkeypatch, FakeRun(FIXTURE.read_bytes()))
    clock = [0.0]
    fetcher = af.AntigravityFetcher(share_seconds=20, clock=lambda: clock[0])
    fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    clock[0] = 10
    fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    assert len(fake.calls) == 1
    fetcher.invalidate()
    fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    assert len(fake.calls) == 2
    clock[0] = 40
    fetcher.fetch_group(ANTIGRAVITY_THIRD_PARTY)
    assert len(fake.calls) == 3


def test_not_installed(monkeypatch):
    monkeypatch.setattr(af, "find_agy_executable", lambda: None)
    usage = af.AntigravityFetcher().fetch_group(ANTIGRAVITY_GEMINI)
    assert usage.error == af.NOT_INSTALLED_MESSAGE


@pytest.mark.parametrize(
    ("fake", "message"),
    [
        (FakeRun(exc=subprocess.TimeoutExpired("agy", 45)), "Antigravity 응답 없음 (시간 초과)"),
        (FakeRun(exc=FileNotFoundError()), af.NOT_INSTALLED_MESSAGE),
        (FakeRun(b"", b"Error: You are not logged into Antigravity.", 1), af.LOGIN_MESSAGE),
        (FakeRun(b"", b"boom\nsomething failed", 2), "Antigravity 오류: boom something failed"),
        (FakeRun(b"", b"", 3), "Antigravity 오류: 종료 코드 3"),
        (FakeRun(b'{"status": "SUCCESS"}'), "Antigravity 응답 형식을 읽을 수 없음"),
        (FakeRun(exc=RuntimeError("x")), "Antigravity 조회 실패: RuntimeError"),
    ],
)
def test_failures_become_errors_for_both_groups(monkeypatch, agy, fake, message):
    install(monkeypatch, fake)
    fetcher = af.AntigravityFetcher()
    for service in (ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY):
        usage = fetcher.fetch_group(service)
        assert usage.error == message
        assert usage.fetched_at == NOW


def test_json_after_log_lines(monkeypatch, agy):
    stdout = b"some log line\n" + json.dumps(fixture_payload()).encode() + b"\n"
    install(monkeypatch, FakeRun(stdout))
    assert af.AntigravityFetcher().fetch_group(ANTIGRAVITY_GEMINI).five_hour_used_percent == 71.0


def test_executable_falls_back_to_local_bin(monkeypatch, tmp_path):
    exe = tmp_path / ".local" / "bin" / "agy"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    exe.chmod(0o755)
    monkeypatch.setattr(af.shutil, "which", lambda _name: None)
    monkeypatch.setattr(af.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(af, "find_in_login_shell", lambda _name: pytest.fail("로그인 셸까지 가면 안 됨"))
    assert REAL_FIND() == str(exe)


def test_executable_is_cached(monkeypatch, agy):
    calls = []
    monkeypatch.setattr(af, "find_agy_executable", lambda: calls.append(1) or str(agy))
    assert af.resolve_agy_executable() == str(agy)
    assert af.resolve_agy_executable() == str(agy)
    assert len(calls) == 1


def test_throttled_fetch_and_error_usage_for_antigravity(monkeypatch, agy):
    install(monkeypatch, FakeRun(FIXTURE.read_bytes()))
    fetcher = af.AntigravityFetcher()
    throttled = ThrottledFetch(fetcher.fetcher_for(ANTIGRAVITY_GEMINI), 180, clock=lambda: 0.0)
    assert throttled().five_hour_used_percent == 71.0
    assert throttled() is None  # 주기 안에서는 건너뜀
    err = error_usage(ANTIGRAVITY_THIRD_PARTY, "x")
    assert type(err).__name__ == "AntigravityUsage" and err.error == "x"


def test_missing_executable_is_remembered_for_a_while(monkeypatch):
    calls = []
    monkeypatch.setattr(af, "find_agy_executable", lambda: calls.append(1) and None)
    clock = [0.0]
    assert af.resolve_agy_executable(lambda: clock[0]) is None
    clock[0] = af.MISSING_RECHECK_SECONDS - 1
    assert af.resolve_agy_executable(lambda: clock[0]) is None
    assert len(calls) == 1  # 매 주기 로그인 셸을 띄우지 않는다
    clock[0] = af.MISSING_RECHECK_SECONDS + 1
    af.resolve_agy_executable(lambda: clock[0])
    assert len(calls) == 2
    af.AntigravityFetcher().invalidate()  # 수동 새로고침은 바로 다시 찾는다
    af.resolve_agy_executable(lambda: clock[0])
    assert len(calls) == 3


def test_invalidate_during_run_is_not_lost(monkeypatch, agy):
    fetcher = af.AntigravityFetcher()
    runs = []

    def run(args, **kwargs):
        runs.append(1)
        if len(runs) == 1:
            fetcher.invalidate()  # 실행 도중 수동 새로고침
        return subprocess.CompletedProcess(args, 0, FIXTURE.read_bytes(), b"")

    install(monkeypatch, run)
    fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    fetcher.fetch_group(ANTIGRAVITY_GEMINI)
    assert len(runs) == 2


def test_fetch_attaches_account_to_both_groups(monkeypatch, agy, tmp_path):
    install(monkeypatch, FakeRun(FIXTURE.read_bytes()))
    accounts = tmp_path / "google_accounts.json"
    accounts.write_text('{"active": "me@gmail.com", "old": []}')
    monkeypatch.setattr(af, "google_accounts_path", lambda: accounts)
    fetcher = af.AntigravityFetcher()
    assert fetcher.fetch_group(ANTIGRAVITY_GEMINI).account == "me@gmail.com"
    assert fetcher.fetch_group(ANTIGRAVITY_THIRD_PARTY).account == "me@gmail.com"
