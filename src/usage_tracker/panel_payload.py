"""SwiftUI 패널(native/UsagePanel)에 보낼 JSON 내용.

문구·판단은 메뉴 카드와 같은 popover.build_service_card 결과를 그대로 쓴다. 여기서는
- Antigravity의 두 그룹(Gemini, Claude·GPT)을 카드 하나로 합치고
- 맨 위 요약(지금 가장 급한 한도)을 정하고
- 막대 칸에 맞게 리셋 문구를 나눈다.
AppKit에 의존하지 않는 순수 함수라 테스트에서 그대로 검증한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from usage_tracker.models import (
    ANTIGRAVITY_GEMINI,
    ANTIGRAVITY_SERVICES,
    ANTIGRAVITY_THIRD_PARTY,
    StatusLevel,
    display_percent,
)
from usage_tracker.popover import CardNote, CardRow, ServiceCard
from usage_tracker.state import ServiceStatus

PAYLOAD_VERSION = 1
ANTIGRAVITY_CARD = "antigravity"
ANTIGRAVITY_GROUP_LABELS = {ANTIGRAVITY_GEMINI: "Gemini", ANTIGRAVITY_THIRD_PARTY: "Claude·GPT"}
# 여러 그룹을 합칠 때 더 나쁜 상태를 카드 상태로 쓴다.
_STATUS_ORDER = (ServiceStatus.FAILED, ServiceStatus.ERROR, ServiceStatus.STALE, ServiceStatus.LOADING, ServiceStatus.OK)


@dataclass(frozen=True)
class MenubarChoice:
    service: str
    name: str
    on: bool
    can_toggle: bool
    unavailable: bool


def split_reset_detail(detail: str) -> tuple[str, str]:
    """"2시간 후 리셋 · 14:00" → ("2시간 후 리셋", "14:00"). 좁은 칸에 나눠 싣는다."""
    relative, _, absolute = (detail or "").partition(" · ")
    return relative, absolute


def _level(level: StatusLevel | None) -> str:
    return level.value if level is not None else "none"


def _note(note: CardNote) -> dict:
    return {"kind": note.kind, "text": note.text, "level": _level(note.level) if note.level else None}


def _window(row: CardRow, key: str) -> dict:
    if row.kind == "value" and row.percent is not None:
        relative, absolute = split_reset_detail(row.detail)
        return {
            "id": key,
            "label": row.label,
            "kind": "value",
            "percent": float(row.percent),
            "display": f"{display_percent(row.percent)}%",
            "level": _level(row.level),
            "relative": relative,
            "absolute": absolute,
        }
    return {
        "id": key, "label": row.label, "kind": row.kind, "percent": None, "display": "—",
        "level": "none", "relative": row.detail, "absolute": "",
    }


def _group(item, label: str | None) -> dict:
    card: ServiceCard = item.card
    keys = ("five_hour", "seven_day")
    return {
        "id": card.service,
        "label": label,
        "menubarOn": item.menubar_on,
        "canToggle": item.can_toggle,
        "windows": [_window(row, keys[i] if i < len(keys) else str(i)) for i, row in enumerate(card.rows)],
        "notes": [],
    }


def _worst_status(cards: list[ServiceCard]) -> ServiceCard:
    return min(cards, key=lambda c: _STATUS_ORDER.index(c.status) if c.status in _STATUS_ORDER else 99)


def _card_payload(items: list, icon: Callable[[str], str | None]) -> dict:
    """같은 카드로 보일 서비스들(대부분 하나, Antigravity는 둘)."""
    first = items[0].card
    merged = len(items) > 1 or first.service in ANTIGRAVITY_SERVICES
    worst = _worst_status([item.card for item in items])
    groups, notes = [], []
    for item in items:
        label = ANTIGRAVITY_GROUP_LABELS.get(item.card.service) if merged else None
        group = _group(item, label)
        if merged:
            group["notes"] = [_note(n) for n in item.card.notes]
        else:
            notes = [_note(n) for n in item.card.notes]
        groups.append(group)
    account = next((item.card.account for item in items if item.card.account), None)
    return {
        "id": ANTIGRAVITY_CARD if merged else first.service,
        "name": "Antigravity" if merged else first.name,
        "plan": first.plan,
        "icon": icon(first.service),
        "badge": worst.badge or None,
        "status": worst.status.value,
        "dimmed": all(item.card.dimmed for item in items),
        "account": account,
        "groups": groups,
        "notes": notes,
    }


def _display_name(card: ServiceCard) -> str:
    return card.name


def build_summary(items: Iterable) -> dict | None:
    """지금 가장 급한 한도. 소진 알림 > 가장 높은 사용률 순."""
    items = list(items)
    for item in items:
        card = item.card
        for note in card.notes:
            if note.kind == "alert" and note.level == StatusLevel.RED and not card.dimmed:
                head, _, rest = note.text.partition(" · ")
                return {"text": f"{_display_name(card)} {head}", "detail": rest or None, "level": "red"}
    best: tuple[float, ServiceCard, CardRow] | None = None
    for item in items:
        card = item.card
        if card.dimmed:
            continue
        for row in card.rows:
            if row.kind == "value" and row.percent is not None and (best is None or row.percent > best[0]):
                best = (row.percent, card, row)
    if best is None:
        return None
    percent, card, row = best
    relative, _ = split_reset_detail(row.detail)
    where = f"{_display_name(card)} {row.label}"
    if row.level in (StatusLevel.YELLOW, StatusLevel.RED):
        return {"text": f"{where} {display_percent(percent)}% 사용", "detail": relative or None, "level": _level(row.level)}
    return {"text": "모든 한도에 여유가 있어요", "detail": f"가장 높은 건 {where} {display_percent(percent)}%", "level": "green"}


def build_payload(
    data,
    *,
    icon: Callable[[str], str | None],
    menubar_choices: Iterable[MenubarChoice],
    info: Iterable[str],
) -> dict:
    """data는 panel.PanelData(카드는 서비스 순서대로)."""
    groups: list[list] = []
    antigravity: list | None = None
    for item in data.cards:
        if item.card.service in ANTIGRAVITY_SERVICES:
            if antigravity is None:
                antigravity = []
                groups.append(antigravity)
            antigravity.append(item)
        else:
            groups.append([item])
    notes = [{"kind": "error", "text": f"{name}: 표시 오류", "level": None} for name in data.broken]
    notes += [_note(n) for n in data.notes]
    return {
        "version": PAYLOAD_VERSION,
        "subtitle": data.subtitle,
        "refreshing": data.refreshing,
        "summary": build_summary(data.cards),
        "cards": [_card_payload(items, icon) for items in groups],
        "notes": notes,
        "settings": {
            "menubar": [
                {"service": c.service, "name": c.name, "on": c.on, "canToggle": c.can_toggle,
                 "unavailable": c.unavailable}
                for c in menubar_choices
            ],
            "info": list(info),
        },
    }
