"""백그라운드 조회와 메인 스레드 반영을 조율한다.

- 조회(네트워크·서브프로세스)는 작업 스레드에서 실행한다.
- 결과 반영 콜백은 `dispatch`로 메인 스레드에 넘긴다(AppKit/rumps 갱신은 메인 스레드에서만).
- 조회가 진행 중이면 자동·수동 요청 모두 새로 시작하지 않는다.
- 단, 조회가 `max_duration`을 넘기면(어떤 fetch가 반환하지 않음) 멈춘 서비스를 '갱신 시간 초과'
  오류로 반영하고 새 조회를 허용한다. 늦게 도착한 옛 결과는 세대 번호로 버린다.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Callable

from usage_tracker.models import ANTIGRAVITY_SERVICES, AntigravityUsage, ClaudeUsage, CodexUsage, Usage

FetchFn = Callable[[], "Usage | None"]  # None이면 이번엔 건너뜀(상태 변경 없음)
ResultFn = Callable[[dict[str, Usage]], None]
DispatchFn = Callable[[Callable[[], None]], None]
SpawnFn = Callable[[Callable[[], None]], None]

DEFAULT_MAX_DURATION = 90.0
DEFAULT_BACKOFF_MAX = 1800.0
STUCK_MESSAGE = "갱신 시간 초과 (응답이 멈춤)"

_ERROR_FACTORIES = {
    "claude": lambda now, msg: ClaudeUsage(None, 0, None, 0, fetched_at=now, error=msg),
    "codex": lambda now, msg: CodexUsage(None, 0, None, 0, fetched_at=now, error=msg),
    **{
        service: (lambda now, msg: AntigravityUsage(None, 0, None, 0, fetched_at=now, error=msg))
        for service in ANTIGRAVITY_SERVICES
    },
}


def error_usage(service: str, message: str) -> Usage:
    factory = _ERROR_FACTORIES.get(service, _ERROR_FACTORIES["claude"])
    return factory(datetime.now(timezone.utc), message)


def _spawn_daemon(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="usage-refresh", daemon=True).start()


class ThrottledFetch:
    """fetch를 최소 `interval`초 간격으로만 실행하고, 그 사이 호출은 None(건너뜀)을 돌려준다.

    속도 제한(429, `usage.rate_limited`)을 받으면 연속 횟수만큼 간격을 두 배씩 늘린다
    (Retry-After가 더 길면 그 값, 최대 `backoff_max`초). 정상 응답이 오면 원래 간격으로 돌아온다.
    """

    def __init__(
        self,
        fetch: Callable[[], Usage],
        interval: float,
        *,
        backoff_max: float = DEFAULT_BACKOFF_MAX,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._interval = interval
        self._backoff_max = backoff_max
        self._clock = clock
        self._lock = threading.Lock()
        self._next_at: float | None = None  # 이 시각 전에는 조회하지 않음
        self._backoff_until: float | None = None  # 429 대기(수동 새로고침도 지킴)
        self._limited_count = 0

    def allow_next(self) -> None:
        """수동 새로고침: 일반 대기는 건너뛰되 429 대기는 지킨다."""
        with self._lock:
            self._next_at = self._backoff_until

    def __call__(self) -> Usage | None:
        with self._lock:
            now = self._clock()
            if self._next_at is not None and now < self._next_at:
                return None
            # 진행 중 중복 호출을 막기 위해 미리 다음 시각을 잡아 둔다.
            self._next_at = now + self._interval
        usage = self._fetch()
        with self._lock:
            now = self._clock()
            if getattr(usage, "rate_limited", False):
                self._limited_count += 1
                delay = min(self._interval * (2 ** (self._limited_count - 1)), self._backoff_max)
                retry_after = getattr(usage, "retry_after_seconds", None)
                if retry_after:
                    delay = min(max(delay, retry_after), self._backoff_max)
                self._backoff_until = now + delay
                self._next_at = self._backoff_until
            else:
                if usage.error is None:
                    self._limited_count = 0
                self._backoff_until = None
                self._next_at = now + self._interval
        return usage


def _safe_fetch(service: str, fetch: FetchFn) -> Usage | None:
    try:
        return fetch()
    except Exception as exc:  # noqa: BLE001 — 한 서비스의 예외가 전체 갱신을 막지 않게
        return error_usage(service, f"조회 실패: {type(exc).__name__}")


def fetch_all(fetchers: dict[str, FetchFn], sink: dict[str, Usage | None] | None = None) -> dict[str, Usage]:
    """서비스를 동시에 조회한다. 데몬 스레드라 멈춘 fetch가 앱 종료를 막지 않는다.
    sink에는 끝나는 대로 결과를 넣는다(멈춤 감지 시 끝난 결과는 살리기 위함).
    건너뛴(None) 서비스는 결과에서 빠지고 sink에는 None으로 남는다."""
    results: dict[str, Usage] = {}
    lock = threading.Lock()

    def run(name: str, fn: FetchFn) -> None:
        usage = _safe_fetch(name, fn)
        with lock:
            if usage is not None:
                results[name] = usage
            if sink is not None:
                sink[name] = usage

    threads = [
        threading.Thread(target=run, args=(name, fn), name=f"usage-fetch-{name}", daemon=True)
        for name, fn in fetchers.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with lock:
        return dict(results)


class RefreshCoordinator:
    def __init__(
        self,
        fetchers: dict[str, FetchFn],
        on_result: ResultFn,
        dispatch: DispatchFn,
        spawn: SpawnFn = _spawn_daemon,
        *,
        max_duration: float = DEFAULT_MAX_DURATION,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetchers = fetchers
        self._on_result = on_result
        self._dispatch = dispatch
        self._spawn = spawn
        self._max_duration = max_duration
        self._clock = clock
        self._lock = threading.Lock()
        self._running = False
        self._generation = 0
        self._started_at = 0.0
        self._partial: dict[str, Usage | None] = {}

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def request(self) -> bool:
        """조회를 시작했으면 True, 이미 진행 중이라 건너뛰면 False. 메인 스레드에서 호출한다."""
        abandoned: dict[str, Usage] | None = None
        with self._lock:
            if self._running:
                if self._clock() - self._started_at < self._max_duration:
                    return False
                abandoned = dict(self._partial)  # 멈춘 조회를 버린다
            self._generation += 1
            generation = self._generation
            self._running = True
            self._started_at = self._clock()
            self._partial = partial = {}

        if abandoned is not None:
            results = {
                name: abandoned.get(name) or error_usage(name, STUCK_MESSAGE)
                for name in self._fetchers
                if not (name in abandoned and abandoned[name] is None)  # 건너뛴 서비스는 그대로
            }
            try:
                self._on_result(results)
            except Exception:  # noqa: BLE001
                pass

        try:
            self._spawn(lambda: self._work(generation, partial))
        except Exception:
            with self._lock:
                if self._generation == generation:
                    self._running = False
            raise
        return True

    def _work(self, generation: int, partial: dict[str, Usage | None]) -> None:
        try:
            results = fetch_all(self._fetchers, sink=partial)
        except Exception:  # noqa: BLE001
            results = {name: error_usage(name, "조회 실패") for name in self._fetchers}
        try:
            self._dispatch(lambda: self._finish(generation, results))
        except Exception:  # noqa: BLE001 — 반영을 못 넘기면 다음 조회라도 가능하게
            with self._lock:
                if self._generation == generation:
                    self._running = False

    def _finish(self, generation: int, results: dict[str, Usage]) -> None:
        # 메인 스레드에서 실행된다. 반영이 실패해도 다음 갱신은 가능해야 한다.
        with self._lock:
            if generation != self._generation:
                return  # 멈춤으로 버린 옛 조회의 늦은 결과
            self._running = False
        self._on_result(results)
