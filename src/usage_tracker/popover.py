"""메뉴바·드롭다운 메뉴에 들어갈 텍스트를 만든다. AppKit에 의존하지 않는다."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from usage_tracker.antigravity_fetcher import NOT_INSTALLED_MESSAGE as AGY_NOT_INSTALLED
from usage_tracker.claude_fetcher import format_claude_plan
from usage_tracker.codex_fetcher import format_plan_label
from usage_tracker.models import (
    ANTIGRAVITY_SERVICES,
    SERVICE_NAMES,
    SERVICE_SHORT_NAMES,
    SERVICE_TAGS,
    SEVEN_DAY,
    ClaudeUsage,
    CodexUsage,
    LimitBlock,
    StatusLevel,
    Thresholds,
    Usage,
    UsageWindow,
    binding_window,
    display_percent,
    display_remaining,
    limit_block,
    usage_windows,
)
from usage_tracker.state import ServiceState, ServiceStatus, StateStore

WEEKDAYS_KO = ("월", "화", "수", "목", "금", "토", "일")

BAR_WIDTH = 10
FILLED_CHAR = "█"
EMPTY_CHAR = "▒"
FIGURE_SPACE = " "  # 숫자 폭과 같은 공백 — 퍼센트 자리 맞춤용
INDENT = "      "

# 라벨 폭을 대략 맞춘다("5시간" ≈ "주간" + 공백 두 칸).
_LABEL_PAD = {"5시간": "5시간", "주간": "주간  "}


# ---------------------------------------------------------------- 기본 포맷


def format_duration(seconds: int) -> str:
    seconds = max(int(seconds), 0)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60

    if days:
        return f"{days}일 {hours}시간" if hours else f"{days}일"
    if hours:
        return f"{hours}시간 {minutes}분" if minutes else f"{hours}시간"
    if minutes:
        return f"{minutes}분"
    return "1분 미만"


def format_local_time(dt: datetime) -> str:
    return dt.astimezone().strftime("%H:%M")


def format_local_date(dt: datetime) -> str:
    local = dt.astimezone()
    return f"{local.month}/{local.day}({WEEKDAYS_KO[local.weekday()]})"


def format_local_datetime(dt: datetime, now: datetime) -> str:
    """오늘이면 시각만, 아니면 날짜와 시각."""
    if dt.astimezone().date() == now.astimezone().date():
        return format_local_time(dt)
    return f"{format_local_date(dt)} {format_local_time(dt)}"


def format_ago(dt: datetime, now: datetime) -> str:
    seconds = int((now - dt).total_seconds())
    if seconds < 60:
        return "방금"
    if seconds < 3600:
        return f"{seconds // 60}분 전"
    if seconds < 86400:
        return f"{seconds // 3600}시간 전"
    return f"{seconds // 86400}일 전"


def format_reset(resets_at: datetime | None, now: datetime) -> str:
    """리셋까지 남은 시간은 항상 '지금' 기준으로 계산한다."""
    if resets_at is None:
        return "리셋 시각 정보 없음"
    remaining = int((resets_at - now).total_seconds())
    if remaining <= 0:
        return f"{format_local_datetime(resets_at, now)}에 리셋됨 · 다음 조회에 반영"
    return f"{format_duration(remaining)} 후 리셋 · {format_local_datetime(resets_at, now)}"


def format_recovery(block: LimitBlock, now: datetime) -> str:
    if block.resets_at is None:
        return "재사용 시각 알 수 없음"
    return f"{format_duration(int((block.resets_at - now).total_seconds()))} 후 다시 사용 가능"


def progress_bar_parts(percent: float, width: int = BAR_WIDTH) -> tuple[str, str]:
    if not math.isfinite(percent):
        percent = 0.0
    filled_count = round(min(max(percent, 0), 100) / 100 * width)
    if percent < 100:
        filled_count = min(filled_count, width - 1)  # 가득 찬 막대는 소진일 때만
    return FILLED_CHAR * filled_count, EMPTY_CHAR * (width - filled_count)


def progress_bar(percent: float, width: int = BAR_WIDTH) -> str:
    filled, empty = progress_bar_parts(percent, width)
    return filled + empty


def _pct(value: int) -> str:
    return f"{value}%".rjust(4, FIGURE_SPACE)


# ---------------------------------------------------------------- 메뉴 줄


@dataclass(frozen=True)
class MenuLine:
    kind: str  # header | metric | reset | alert | error | info | footer | separator
    text: str = ""
    service: str | None = None
    percent: float | None = None
    level: StatusLevel | None = None
    dimmed: bool = False
    # metric 줄을 색칠하기 위한 조각
    prefix: str = ""
    suffix: str = ""


SEPARATOR = MenuLine("separator")

STATUS_SUFFIX = {
    ServiceStatus.LOADING: "조회 중…",
    ServiceStatus.FAILED: "조회 실패",
    ServiceStatus.ERROR: "조회 실패 · 이전 값",
    ServiceStatus.STALE: "오래된 값",
    ServiceStatus.OK: "",
}


def plan_label(usage: Usage | None) -> str | None:
    if isinstance(usage, ClaudeUsage):
        return format_claude_plan(usage.plan_type)
    if isinstance(usage, CodexUsage) and usage.plan_type:
        return format_plan_label(usage.plan_type)
    return None


def service_title(state: ServiceState) -> str:
    name = SERVICE_NAMES[state.service]
    plan = plan_label(state.last_good)
    return f"{name} {plan}" if plan else name


def metric_line(
    window: UsageWindow,
    thresholds: Thresholds,
    *,
    dimmed: bool,
    service: str,
    now: datetime | None = None,
) -> MenuLine:
    label = _LABEL_PAD.get(window.label, window.label)
    if window.used_percent is None:
        return MenuLine("info", f"{label}   한도 데이터 없음", service=service, dimmed=True)
    if window.is_expired(now):
        # 리셋 시각이 지났다: 옛 사용률을 현재 값처럼 보여주지 않는다.
        return MenuLine("info", f"{label}   리셋됨 · 새 값 대기", service=service, dimmed=True)
    used = window.used_percent
    filled, empty = progress_bar_parts(used)
    prefix = f"{label}  {_pct(display_percent(used))} 사용  "
    suffix = f"  {_pct(display_remaining(used))} 남음"
    return MenuLine(
        "metric",
        prefix + filled + empty + suffix,
        service=service,
        percent=used,
        level=thresholds.level(used),
        dimmed=dimmed,
        prefix=prefix,
        suffix=suffix,
    )


def limit_alert_line(state: ServiceState, thresholds: Thresholds, now: datetime) -> MenuLine | None:
    """한도 소진, 또는 주간 한도가 5시간보다 먼저 찰 상황을 한 줄로 강조한다."""
    usage = state.last_good
    if usage is None:
        return None
    block = limit_block(usage, now)
    if block is not None:
        text = f"⛔ {block.label} 한도 소진 — {format_recovery(block, now)}"
        return MenuLine("alert", text, service=state.service, level=StatusLevel.RED)
    five, _week = usage_windows(usage)
    binding = binding_window(usage, now)
    if (
        binding is not None
        and binding.key == SEVEN_DAY
        and five.is_current(now)
        and binding.used_percent > five.used_percent  # type: ignore[operator]
        and binding.used_percent >= thresholds.warn  # type: ignore[operator]
    ):
        return MenuLine(
            "alert",
            "⚠ 주간 한도가 먼저 소진될 수 있습니다",
            service=state.service,
            level=thresholds.level(binding.used_percent),  # type: ignore[arg-type]
        )
    return None


def build_service_lines(
    state: ServiceState,
    now: datetime,
    thresholds: Thresholds,
    stale_after: timedelta,
) -> list[MenuLine]:
    status = state.status(now, stale_after)
    title = service_title(state)
    suffix = STATUS_SUFFIX[status]
    header_text = f"{title}  ·  {suffix}" if suffix else title
    lines = [MenuLine("header", header_text, service=state.service)]
    account = state.last_good.account if state.last_good is not None else None
    if account:
        lines.append(MenuLine("info", INDENT + account, service=state.service, dimmed=True))

    dimmed = status in (ServiceStatus.ERROR, ServiceStatus.STALE)
    if state.last_good is not None:
        for window in usage_windows(state.last_good):
            lines.append(metric_line(window, thresholds, dimmed=dimmed, service=state.service, now=now))
            if window.is_current(now):
                lines.append(
                    MenuLine("reset", INDENT + format_reset(window.resets_at, now), service=state.service)
                )
        alert = limit_alert_line(state, thresholds, now)
        if alert is not None:
            lines.append(alert)

    if state.last_error:
        lines.append(MenuLine("error", f"⚠ {state.last_error}", service=state.service))
    if dimmed and state.last_success_at is not None:
        success = state.last_success_at
        lines.append(
            MenuLine(
                "info",
                f"마지막 정상 조회 {format_local_datetime(success, now)} ({format_ago(success, now)})",
                service=state.service,
                dimmed=True,
            )
        )
    return lines


def safe_service_lines(state, now, thresholds, stale_after) -> list[MenuLine]:
    try:
        return build_service_lines(state, now, thresholds, stale_after)
    except Exception:  # noqa: BLE001 — 한 서비스의 이상 데이터가 메뉴 전체를 깨지 않게
        return [
            MenuLine("header", f"{SERVICE_NAMES[state.service]}  ·  표시 오류", service=state.service),
            MenuLine("error", "⚠ 받은 데이터를 표시할 수 없습니다", service=state.service),
        ]


# ---------------------------------------------------------------- 카드(메뉴 뷰용 구조화 데이터)

BADGE_TEXT = {
    ServiceStatus.LOADING: "조회 중",
    ServiceStatus.FAILED: "조회 실패",
    ServiceStatus.ERROR: "갱신 실패",
    ServiceStatus.STALE: "오래됨",
    ServiceStatus.OK: "",
}


@dataclass(frozen=True)
class CardRow:
    label: str
    kind: str  # value | missing | expired
    percent: float | None = None
    remaining: float | None = None
    level: StatusLevel | None = None
    detail: str = ""  # 리셋 안내 또는 상태 문구


@dataclass(frozen=True)
class CardNote:
    kind: str  # alert | error | info
    text: str
    level: StatusLevel | None = None


@dataclass(frozen=True)
class ServiceCard:
    service: str
    name: str
    plan: str | None
    status: ServiceStatus
    badge: str
    dimmed: bool
    rows: tuple[CardRow, ...]
    notes: tuple[CardNote, ...]
    account: str | None = None


def _strip_symbol(text: str) -> str:
    return text.split(" ", 1)[1] if text[:1] in ("⚠", "⛔") and " " in text else text


def build_service_card(
    state: ServiceState,
    now: datetime,
    thresholds: Thresholds,
    stale_after: timedelta,
) -> ServiceCard:
    """메뉴 카드 뷰가 그릴 내용. 문구·판단은 build_service_lines와 같은 규칙을 쓴다."""
    status = state.status(now, stale_after)
    dimmed = status in (ServiceStatus.ERROR, ServiceStatus.STALE)
    usage = state.last_good
    plan = plan_label(usage)

    rows: list[CardRow] = []
    notes: list[CardNote] = []
    if usage is not None:
        for window in usage_windows(usage):
            if window.used_percent is None:
                rows.append(CardRow(window.label, "missing", detail="한도 데이터 없음"))
            elif window.is_expired(now):
                rows.append(CardRow(window.label, "expired", detail="리셋됨 · 새 값 대기"))
            else:
                rows.append(
                    CardRow(
                        window.label,
                        "value",
                        percent=window.used_percent,
                        remaining=window.remaining_percent,
                        level=thresholds.level(window.used_percent),
                        detail=format_reset(window.resets_at, now),
                    )
                )
        alert = limit_alert_line(state, thresholds, now)
        if alert is not None:
            block = limit_block(usage, now)
            if block is not None:
                text = f"{block.label} 한도 소진 · {format_recovery(block, now)}"
            else:
                text = _strip_symbol(alert.text)
            notes.append(CardNote("alert", text, alert.level))
    if state.last_error:
        notes.append(CardNote("error", state.last_error))
    if dimmed and state.last_success_at is not None:
        success = state.last_success_at
        notes.append(
            CardNote("info", f"마지막 정상 조회 {format_local_datetime(success, now)} ({format_ago(success, now)})")
        )
    return ServiceCard(
        service=state.service,
        name=SERVICE_NAMES[state.service],
        plan=plan,
        status=status,
        badge=BADGE_TEXT[status],
        dimmed=dimmed,
        rows=tuple(rows),
        notes=tuple(notes),
        account=usage.account if usage is not None else None,
    )


def format_interval(seconds: int) -> str:
    if seconds % 60 == 0:
        return f"{seconds // 60}분"
    return f"{seconds}초"


def footer_text(store: StateStore, now: datetime, poll_interval: int, refreshing: bool) -> str:
    auto = f"{format_interval(poll_interval)}마다 자동 갱신"
    if refreshing:
        return f"새로고침 중… · {auto}"
    if store.last_refresh_at is None:
        return auto
    return f"확인 {format_local_time(store.last_refresh_at)} · {auto}"


# ---------------------------------------------------------------- 설치되지 않은 서비스

UNAVAILABLE_NOTE = "Antigravity CLI(agy) 없음 — 설치하면 자동으로 표시됩니다"


def is_unavailable(state: ServiceState) -> bool:
    """CLI가 없어 한 번도 조회하지 못한 Antigravity 그룹. 쓰지 않는 사람에게 ⚠를 늘어놓지 않는다.
    한 번이라도 정상 값을 받았다면(설치 후 삭제 등) 평소처럼 실패를 보여준다."""
    return (
        state.service in ANTIGRAVITY_SERVICES
        and state.last_good is None
        and state.last_error == AGY_NOT_INSTALLED
    )


def menu_states(store: StateStore) -> tuple[list[ServiceState], bool]:
    """메뉴에 카드로 보일 서비스와, 설치되지 않아 뺀 서비스가 있는지."""
    states = store.services()
    shown = [state for state in states if not is_unavailable(state)]
    return shown, len(shown) != len(states)


def visible_menubar_services(store: StateStore, chosen: Iterable[str]) -> tuple[str, ...]:
    """고른 서비스 중 메뉴바에 실제로 둘 것. 설치되지 않은 서비스는 빼되, 다 빠지면 고른 대로 둔다."""
    chosen = tuple(chosen)
    available = tuple(s for s in chosen if not is_unavailable(store.get(s)))
    return available or chosen


def build_menu_lines(
    store: StateStore,
    now: datetime,
    thresholds: Thresholds,
    poll_interval: int,
    refreshing: bool = False,
    notification_error: str | None = None,
) -> list[MenuLine]:
    lines: list[MenuLine] = []
    states, hid_unavailable = menu_states(store)
    for state in states:
        if lines:
            lines.append(SEPARATOR)
        lines.extend(safe_service_lines(state, now, thresholds, store.stale_after))
    lines.append(SEPARATOR)
    if hid_unavailable:
        lines.append(MenuLine("info", UNAVAILABLE_NOTE, dimmed=True))
    if notification_error:
        lines.append(MenuLine("error", "⚠ 알림 사용 불가 — README의 알림 설정 참고"))
    lines.append(MenuLine("footer", footer_text(store, now, poll_interval, refreshing), dimmed=True))
    return lines


def build_detail_text(store: StateStore, now: datetime, thresholds: Thresholds, poll_interval: int = 60) -> str:
    return "\n".join(
        "" if line.kind == "separator" else line.text
        for line in build_menu_lines(store, now, thresholds, poll_interval)
    )


# ---------------------------------------------------------------- 메뉴바


@dataclass(frozen=True)
class MenubarEntry:
    service: str
    text: str
    level: StatusLevel | None
    dimmed: bool

    @property
    def tag(self) -> str | None:
        """같은 아이콘을 쓰는 서비스(Antigravity의 두 그룹)를 구분하는 짧은 표시."""
        return SERVICE_TAGS.get(self.service)


def menubar_entry(state: ServiceState, now: datetime, thresholds: Thresholds, stale_after: timedelta) -> MenubarEntry:
    status = state.status(now, stale_after)
    if status == ServiceStatus.LOADING:
        return MenubarEntry(state.service, "…", None, True)
    if status == ServiceStatus.FAILED:
        return MenubarEntry(state.service, "⚠", None, True)
    # 메뉴바는 항상 5시간 한도를 보여준다(주간 한도는 메뉴의 카드·경고 줄과 소진 시 ⛔로 알린다).
    dimmed = status != ServiceStatus.OK
    block = limit_block(state.last_good, now)  # type: ignore[arg-type]
    if block is not None:
        # 어느 한도든 소진되면 다시 쓸 수 있을 때까지의 시간을, 그 시각을 모르면 소진된 한도의 값을 보여준다.
        if block.resets_at is not None:
            text = f"⛔{format_short_countdown(int((block.resets_at - now).total_seconds()))}"
        else:
            text = f"{display_percent(max(w.used_percent or 0.0 for w in block.windows))}%"
        return MenubarEntry(state.service, text, StatusLevel.RED, dimmed)
    window, _week = usage_windows(state.last_good)  # type: ignore[arg-type]
    if not window.is_current(now):
        # 데이터가 없거나 5시간 한도가 리셋되어 새 값을 기다리는 중
        return MenubarEntry(state.service, "—", None, True)
    used = window.used_percent or 0.0
    text = f"{display_percent(used)}%"
    return MenubarEntry(
        state.service,
        text,
        thresholds.level(used),
        status != ServiceStatus.OK,
    )


def format_short_countdown(seconds: int) -> str:
    """메뉴바용 짧은 남은 시간: 1시간 이상 "1:20", 미만 "35m", 1일 이상 "2d3h"."""
    seconds = max(seconds, 0)
    if seconds >= 86400:
        days, rem = divmod(seconds, 86400)
        return f"{days}d{rem // 3600}h"
    if seconds >= 3600:
        return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}"
    return f"{max(seconds // 60, 1)}m"


def _selected_states(store: StateStore, services: Iterable[str] | None) -> list[ServiceState]:
    if services is None:
        return store.services()
    wanted = set(services)
    return [state for state in store.services() if state.service in wanted]


def menubar_entries(
    store: StateStore,
    now: datetime,
    thresholds: Thresholds,
    services: Iterable[str] | None = None,
) -> list[MenubarEntry]:
    """고른 서비스(None이면 전부)를 항상 같은 순서(Claude → Codex → Antigravity)로 보여준다.
    조회에 실패해도 사라지지 않는다."""
    entries = []
    for state in _selected_states(store, services):
        try:
            entries.append(menubar_entry(state, now, thresholds, store.stale_after))
        except Exception:  # noqa: BLE001
            entries.append(MenubarEntry(state.service, "⚠", None, True))
    return entries


def menubar_fallback_title(entries: list[MenubarEntry]) -> str:
    if not entries:
        return "Usage"
    return "  ".join(f"{SERVICE_SHORT_NAMES.get(e.service, e.service[:2])} {e.text}" for e in entries)


def _window_summary(window: UsageWindow, now: datetime | None = None) -> str:
    if window.used_percent is None:
        return f"{window.label} 데이터 없음"
    if window.is_expired(now):
        return f"{window.label} 리셋됨(새 값 대기)"
    used = window.used_percent
    text = f"{window.label} {display_percent(used)}% 사용({display_remaining(used)}% 남음)"
    if window.used_percent >= 100 and now is not None:
        text += f" 한도 소진, {format_reset(window.resets_at, now)}"
    return text


def service_summary(state: ServiceState, now: datetime, stale_after: timedelta) -> str:
    name = service_title(state)
    status = state.status(now, stale_after)
    if status == ServiceStatus.LOADING:
        return f"{name}: 조회 중"
    if status == ServiceStatus.FAILED:
        return f"{name}: 조회 실패 — {state.last_error}"
    parts = ", ".join(_window_summary(w, now) for w in usage_windows(state.last_good))  # type: ignore[arg-type]
    text = f"{name}: {parts}"
    block = limit_block(state.last_good, now)  # type: ignore[arg-type]
    if block is not None:
        text += f" — {format_recovery(block, now)}"
    if status in (ServiceStatus.ERROR, ServiceStatus.STALE):
        success = state.last_success_at
        text += f" — {STATUS_SUFFIX[status]}, {format_ago(success, now)} 정상 조회"  # type: ignore[arg-type]
    return text


def menubar_tooltip(
    store: StateStore,
    now: datetime,
    refreshing: bool = False,
    services: Iterable[str] | None = None,
) -> str:
    """메뉴바에 보이는 서비스만 요약한다(하나도 없으면 전부)."""
    lines = []
    for state in _selected_states(store, services) or store.services():
        try:
            lines.append(service_summary(state, now, store.stale_after))
        except Exception:  # noqa: BLE001
            lines.append(f"{SERVICE_NAMES[state.service]}: 표시 오류")
    lines.append("메뉴바 숫자: 5시간 한도 사용률 (⛔는 한도 소진, 다시 쓸 수 있을 때까지 남은 시간)")
    if refreshing:
        lines.append("새로고침 중…")
    return "\n".join(lines)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
