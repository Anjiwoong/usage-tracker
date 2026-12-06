from __future__ import annotations

from datetime import datetime, timedelta, timezone

from usage_tracker.models import ClaudeUsage, CodexUsage

NOW = datetime(2026, 11, 22, 3, 0, tzinfo=timezone.utc)


def claude(
    five: float | None = 24.0,
    week: float | None = 17.0,
    *,
    at: datetime = NOW,
    five_reset: datetime | None = None,
    week_reset: datetime | None = None,
    error: str | None = None,
    plan_type: str | None = None,
) -> ClaudeUsage:
    five_reset = five_reset or at + timedelta(hours=2)
    week_reset = week_reset or at + timedelta(days=4)
    return ClaudeUsage(
        five_hour_used_percent=five,
        five_hour_reset_seconds=int((five_reset - at).total_seconds()),
        seven_day_used_percent=week,
        seven_day_reset_seconds=int((week_reset - at).total_seconds()),
        fetched_at=at,
        error=error,
        plan_type=plan_type,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=week_reset,
    )


def codex(
    five: float | None = 52.0,
    week: float | None = 41.0,
    *,
    at: datetime = NOW,
    five_reset: datetime | None = None,
    week_reset: datetime | None = None,
    plan_type: str | None = None,
) -> CodexUsage:
    five_reset = five_reset or at + timedelta(hours=3)
    week_reset = week_reset or at + timedelta(days=5)
    return CodexUsage(
        five_hour_used_percent=five,
        five_hour_reset_seconds=int((five_reset - at).total_seconds()),
        seven_day_used_percent=week,
        seven_day_reset_seconds=int((week_reset - at).total_seconds()),
        fetched_at=at,
        plan_type=plan_type,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=week_reset,
    )


def claude_error(message: str = "네트워크 연결 실패", at: datetime = NOW) -> ClaudeUsage:
    return ClaudeUsage(None, 0, None, 0, fetched_at=at, error=message)


def codex_error(message: str = "Codex 응답 없음 (시간 초과)", at: datetime = NOW) -> CodexUsage:
    return CodexUsage(None, 0, None, 0, fetched_at=at, error=message)


def antigravity(
    five: float | None = 30.0,
    week: float | None = 12.0,
    *,
    at: datetime = NOW,
    five_reset: datetime | None = None,
    week_reset: datetime | None = None,
    error: str | None = None,
):
    from usage_tracker.models import AntigravityUsage

    five_reset = five_reset or at + timedelta(hours=1)
    week_reset = week_reset or at + timedelta(days=3)
    return AntigravityUsage(
        five_hour_used_percent=five,
        five_hour_reset_seconds=int((five_reset - at).total_seconds()),
        seven_day_used_percent=week,
        seven_day_reset_seconds=int((week_reset - at).total_seconds()),
        fetched_at=at,
        error=error,
        five_hour_resets_at=five_reset,
        seven_day_resets_at=week_reset,
    )


def sync_antigravity(app) -> None:
    """앱의 Antigravity 조회를 동기로 바꾼다(앱 루프가 없어 결과 반영이 오지 않으면 '진행 중'에 머문다)."""
    app.antigravity_refresher._spawn = lambda work: work()
    app.antigravity_refresher._dispatch = lambda fn: fn()
