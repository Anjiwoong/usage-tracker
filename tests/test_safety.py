"""conftest 차단 자체를 확인한다. 차단이 깨져 있어도 무해한 대상만 쓴다."""

import socket
import subprocess
import sys

import httpx
import pytest


@pytest.fixture
def expect_blocked(blocked):
    def check(call):
        with pytest.raises(AssertionError, match="실제 접근 차단"):
            call()
        assert blocked
        blocked.clear()

    return check


def test_outside_process_is_blocked(expect_blocked):
    expect_blocked(lambda: subprocess.run(["/usr/bin/true"]))
    expect_blocked(lambda: subprocess.run("true", shell=True))


def test_guard_survives_monkeypatch_undo(monkeypatch, expect_blocked):
    monkeypatch.undo()
    expect_blocked(lambda: subprocess.run(["/usr/bin/true"]))


def test_network_is_blocked(expect_blocked):
    expect_blocked(lambda: httpx.get("http://127.0.0.1:9", trust_env=False))
    with socket.socket() as sock:
        expect_blocked(lambda: sock.connect(("127.0.0.1", 9)))


def test_protected_file_is_blocked(tmp_path, expect_blocked, request):
    secret = tmp_path / "fake-auth.json"
    secret.write_text("fake")
    guard = next(
        plugin for plugin in request.config.pluginmanager.get_plugins() if hasattr(plugin, "_protected_files")
    )
    guard._protect(secret)
    try:
        expect_blocked(secret.read_text)
    finally:
        guard._protected_files.difference_update((str(secret), str(secret.resolve())))


def test_fake_children_are_allowed(tmp_path):
    assert subprocess.run([sys.executable, "-c", "pass"]).returncode == 0
    script = tmp_path / "fake"
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    assert subprocess.run([str(script)]).returncode == 0


def test_swallowed_access_is_still_recorded(blocked):
    from usage_tracker.notifier import Notifier

    assert Notifier().send("t", "m") is False
    assert len(blocked) == 2  # 알림 센터와 osascript
    blocked.clear()


def test_dotenv_is_not_loaded(tmp_path, monkeypatch):
    import dotenv

    monkeypatch.delenv("USAGE_TRACKER_GUARD", raising=False)
    path = tmp_path / ".env"
    path.write_text("USAGE_TRACKER_GUARD=1\n")
    assert dotenv.load_dotenv(path) is False
