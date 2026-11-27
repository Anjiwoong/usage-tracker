from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from usage_tracker.models import SERVICES, Usage

STALE_AFTER = timedelta(minutes=5)


class ServiceStatus(str, Enum):
    LOADING = "loading"  # 아직 조회 결과가 없음
    OK = "ok"  # 최신 조회 성공
    STALE = "stale"  # 최신 조회는 성공했지만 오래됨(조회가 멈춤)
    ERROR = "error"  # 최신 조회 실패, 마지막 정상 값 표시 중
    FAILED = "failed"  # 정상 값이 한 번도 없고 조회 실패


@dataclass
class ServiceState:
    service: str
    last_good: Usage | None = None
    last_error: str | None = None
    last_attempt_at: datetime | None = None
    min_stale_after: timedelta | None = None  # 조회 주기가 긴 서비스는 '오래됨' 기준도 늘린다

    @property
    def last_success_at(self) -> datetime | None:
        return self.last_good.fetched_at if self.last_good else None

    def is_stale(self, now: datetime, stale_after: timedelta) -> bool:
        if self.min_stale_after is not None:
            stale_after = max(stale_after, self.min_stale_after)
        success = self.last_success_at
        return success is not None and now - success > stale_after

    def status(self, now: datetime, stale_after: timedelta) -> ServiceStatus:
        if self.last_good is None:
            return ServiceStatus.FAILED if self.last_error else ServiceStatus.LOADING
        if self.last_error:
            return ServiceStatus.ERROR
        if self.is_stale(now, stale_after):
            return ServiceStatus.STALE
        return ServiceStatus.OK


class StateStore:
    """서비스별 마지막 정상 값과 최신 오류를 따로 보관한다. 메인 스레드에서만 갱신한다."""

    def __init__(
        self,
        stale_after: timedelta = STALE_AFTER,
        service_stale_after: dict[str, timedelta] | None = None,
    ) -> None:
        self.stale_after = stale_after
        overrides = service_stale_after or {}
        self._services = {
            service: ServiceState(service, min_stale_after=overrides.get(service)) for service in SERVICES
        }
        self.last_refresh_at: datetime | None = None

    def update(self, service: str, usage: Usage) -> None:
        state = self._services[service]
        state.last_attempt_at = usage.fetched_at
        if usage.error:
            # 마지막 정상 값과 그 조회 시각은 그대로 둔다.
            state.last_error = usage.error
        else:
            state.last_good = usage
            state.last_error = None

    def update_all(self, results: dict[str, Usage], at: datetime | None = None) -> None:
        for service in SERVICES:
            if service in results:
                self.update(service, results[service])
        self.last_refresh_at = at or datetime.now(timezone.utc)

    def get(self, service: str) -> ServiceState:
        return self._services[service]

    def services(self) -> list[ServiceState]:
        return [self._services[service] for service in SERVICES]

    def status(self, service: str, now: datetime | None = None) -> ServiceStatus:
        now = now or datetime.now(timezone.utc)
        return self._services[service].status(now, self.stale_after)
