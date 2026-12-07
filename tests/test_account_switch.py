"""계정 전환: 공식 로그인 명령을 터미널에 띄우고, 로그인이 바뀌면 새로고침한다."""

import subprocess

import pytest

from usage_tracker import account_switch as acs


class FakeRun:
    def __init__(self, returncode=0, exc=None):
        self.calls = []
        self.returncode, self.exc = returncode, exc

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        if self.exc is not None:
            raise self.exc
        return subprocess.CompletedProcess(args, self.returncode, b"", b"")


@pytest.fixture
def exe(monkeypatch, tmp_path):
    path = tmp_path / "bin" / "my cli"
    path.parent.mkdir()
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    monkeypatch.setattr(acs, "resolve_executable", lambda provider: str(path))
    monkeypatch.setattr(acs, "scripts_dir", lambda: tmp_path / "support")
    return path


@pytest.mark.parametrize(
    ("provider", "args"),
    [("claude", "auth login"), ("codex", "login"), ("antigravity", "")],
)
def test_script_runs_official_login(provider, args, exe, tmp_path):
    fake = FakeRun()
    assert acs.open_login_terminal(provider, current="me@example.com", run=fake) is None
    script = tmp_path / "support" / f"login-{provider}.command"
    text = script.read_text()
    assert text.startswith("#!/bin/zsh -l\n")
    assert f"'{exe}' {args}".rstrip() + "\n" in text  # 공백 있는 경로도 따옴표로 감싼다
    assert "현재 계정: me@example.com" in text
    assert script.stat().st_mode & 0o777 == 0o700
    assert fake.calls == [["/usr/bin/open", "-a", "Terminal", str(script)]]


def test_antigravity_script_explains_logout_login(exe, tmp_path):
    acs.open_login_terminal("antigravity", run=FakeRun())
    text = (tmp_path / "support" / "login-antigravity.command").read_text()
    assert "/logout" in text and "/login" in text
    assert "현재 계정: 알 수 없음" in text


def test_missing_cli(monkeypatch):
    monkeypatch.setattr(acs, "resolve_executable", lambda provider: None)
    fake = FakeRun()
    assert acs.open_login_terminal("codex", run=fake) == "codex CLI를 찾을 수 없습니다"
    assert fake.calls == []


def test_open_failure_is_reported(exe):
    assert acs.open_login_terminal("claude", run=FakeRun(returncode=1)) == "터미널을 열 수 없음"
    assert acs.open_login_terminal("claude", run=FakeRun(exc=OSError())) == "터미널을 열 수 없음: OSError"


def test_watcher_detects_change_once():
    values = {"claude": "a@example.com"}
    watcher = acs.AccountWatcher("claude", checks=3, marker=lambda p: values[p])
    assert watcher.check() is None
    values["claude"] = "b@example.com"
    assert watcher.check() is True


def test_watcher_gives_up():
    watcher = acs.AccountWatcher("codex", checks=2, marker=lambda p: 1)
    assert watcher.check() is None
    assert watcher.check() is False


def test_codex_marker_uses_auth_file_time(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert acs.account_marker("codex") is None
    (tmp_path / "auth.json").write_text("{}")
    assert isinstance(acs.account_marker("codex"), int)
