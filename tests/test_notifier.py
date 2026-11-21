import subprocess

from usage_tracker import notifier
from usage_tracker.notifier import OSASCRIPT, Notifier


def test_rumps_failure_falls_back_to_osascript_with_argv(monkeypatch):
    calls = []

    def rumps_fails(title, message):
        raise RuntimeError("Failed to setup the notification center")

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(notifier.subprocess, "run", fake_run)
    n = Notifier(senders=[rumps_fails, notifier._osascript_send])
    title, message = 'Claude "5시간" 한도', "it's 100% \\ done"
    assert n.send(title, message) is True
    assert n.last_error is None
    args, kwargs = calls[0]
    assert args[0] == OSASCRIPT and args[1] == "-e"
    # 제목·본문은 스크립트 소스가 아니라 argv로 전달 → 이스케이프 불필요
    assert args[3:] == [title, message]
    assert title not in args[2] and "argv" in args[2]
    assert kwargs["check"] is True and kwargs["timeout"] == 5


def test_both_fail_marks_unavailable_and_recovers(monkeypatch):
    def fails(title, message):
        raise RuntimeError("x")

    n = Notifier(senders=[fails, fails])
    assert n.send("t", "m") is False
    assert n.unavailable

    n.senders = [lambda t, m: None]
    assert n.send("t", "m") is True
    assert not n.unavailable


def test_send_async_runs_fallback_in_background_and_dispatches_result():
    import threading

    main = threading.get_ident()
    seen = {}
    done = threading.Event()
    dispatched = []

    def rumps_fails(t, m):
        raise RuntimeError("x")

    def osascript_ok(t, m):
        seen["thread"] = threading.get_ident()

    n = Notifier(senders=[rumps_fails, osascript_ok], dispatch=lambda fn: (dispatched.append(fn), done.set()))
    results = []
    n.send_async("t", "m", on_done=results.append)
    assert done.wait(5)
    assert seen["thread"] != main  # osascript는 메인 스레드를 막지 않는다
    assert results == []  # 결과는 dispatch로 넘긴 뒤 반영
    dispatched[0]()
    assert results == [True] and n.last_error is None


def test_send_async_first_sender_success_is_immediate():
    spawned = []
    n = Notifier(senders=[lambda t, m: None, lambda t, m: None], spawn=spawned.append)
    results = []
    n.send_async("t", "m", on_done=results.append)
    assert results == [True] and spawned == []


def test_send_async_all_fail_sets_error():
    def fails(t, m):
        raise OSError("x")

    n = Notifier(senders=[fails, fails], spawn=lambda fn: fn())
    results = []
    n.send_async("t", "m", on_done=results.append)
    assert results == [False] and n.last_error == "OSError"
