import threading
import time

from tests.helpers import claude, codex
from usage_tracker.refresh import STUCK_MESSAGE, RefreshCoordinator, fetch_all


class ManualSpawn:
    def __init__(self):
        self.jobs = []

    def __call__(self, target):
        self.jobs.append(target)


class ManualDispatch:
    def __init__(self):
        self.calls = []

    def __call__(self, fn):
        self.calls.append(fn)


def make(fetchers=None):
    results = []
    spawn, dispatch = ManualSpawn(), ManualDispatch()
    coordinator = RefreshCoordinator(
        fetchers or {"claude": claude, "codex": codex},
        on_result=results.append,
        dispatch=dispatch,
        spawn=spawn,
    )
    return coordinator, spawn, dispatch, results


def test_overlapping_requests_do_not_start_duplicate_fetch():
    coordinator, spawn, dispatch, results = make()
    assert coordinator.request() is True
    assert coordinator.request() is False  # 자동/수동이 겹침
    assert coordinator.running
    assert len(spawn.jobs) == 1

    spawn.jobs[0]()  # 작업 스레드
    assert results == []  # 메인 스레드로 넘기기 전에는 반영하지 않음
    assert coordinator.request() is False

    dispatch.calls[0]()  # 메인 스레드
    assert not coordinator.running
    assert set(results[0]) == {"claude", "codex"}
    assert coordinator.request() is True


def test_fetch_exception_becomes_error_and_releases_lock():
    def boom():
        raise RuntimeError("x")

    coordinator, spawn, dispatch, results = make({"claude": boom, "codex": codex})
    coordinator.request()
    spawn.jobs[0]()
    dispatch.calls[0]()
    assert results[0]["claude"].error
    assert results[0]["codex"].error is None
    assert not coordinator.running


def test_on_result_failure_still_allows_next_refresh():
    def bad(_results):
        raise ValueError("render failed")

    spawn, dispatch = ManualSpawn(), ManualDispatch()
    coordinator = RefreshCoordinator({"claude": claude}, on_result=bad, dispatch=dispatch, spawn=spawn)
    coordinator.request()
    spawn.jobs[0]()
    try:
        dispatch.calls[0]()
    except ValueError:
        pass
    assert coordinator.request() is True


def test_dispatch_failure_releases_lock():
    def bad_dispatch(_fn):
        raise RuntimeError("no main loop")

    spawn = ManualSpawn()
    coordinator = RefreshCoordinator({"claude": claude}, on_result=lambda r: None, dispatch=bad_dispatch, spawn=spawn)
    coordinator.request()
    spawn.jobs[0]()
    assert not coordinator.running


def test_work_runs_off_the_calling_thread_by_default():
    main = threading.get_ident()
    seen = {}
    done = threading.Event()

    def fetch():
        seen["thread"] = threading.get_ident()
        return claude()

    def dispatch(fn):
        fn()
        done.set()

    coordinator = RefreshCoordinator({"claude": fetch}, on_result=lambda r: None, dispatch=dispatch)
    coordinator.request()
    assert done.wait(5)
    assert seen["thread"] != main


def test_fetch_all_runs_services_concurrently():
    barrier = threading.Barrier(2, timeout=5)

    def wait_then(factory):
        def fetch():
            barrier.wait()  # 둘이 동시에 실행되지 않으면 타임아웃
            return factory()
        return fetch

    results = fetch_all({"claude": wait_then(claude), "codex": wait_then(codex)})
    assert results["claude"].error is None and results["codex"].error is None


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_stuck_fetch_is_abandoned_after_max_duration_and_late_result_ignored():
    release = threading.Event()

    def hangs():
        release.wait(10)
        return codex(99, 99)

    clock = FakeClock()
    results = []
    dispatch = ManualDispatch()
    coordinator = RefreshCoordinator(
        {"claude": claude, "codex": hangs},
        on_result=results.append,
        dispatch=dispatch,
        max_duration=90,
        clock=clock,
    )
    assert coordinator.request()
    time.sleep(0.2)  # claude는 끝나고 codex는 멈춤
    clock.now = 30
    assert coordinator.request() is False  # 아직 기다림

    clock.now = 91
    assert coordinator.request() is True  # 멈춘 조회를 버리고 새로 시작
    stuck = results[0]
    assert stuck["claude"].error is None  # 끝난 서비스 결과는 살림
    assert stuck["codex"].error == STUCK_MESSAGE

    release.set()  # 옛 조회와 새 조회 모두 끝남
    deadline = time.monotonic() + 5
    while len(dispatch.calls) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    for call in dispatch.calls:
        call()
    # 옛 세대 결과(99%)는 무시하고 새 세대 결과만 반영
    assert len(results) == 2
    assert not coordinator.running


def test_quick_requests_within_limit_still_skip():
    clock = FakeClock()
    coordinator = RefreshCoordinator(
        {"claude": claude}, on_result=lambda r: None, dispatch=ManualDispatch(), spawn=ManualSpawn(), clock=clock
    )
    coordinator.request()
    clock.now = 89
    assert coordinator.request() is False
