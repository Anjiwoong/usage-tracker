"""SwiftUI 패널로 보내는 JSON: Antigravity 합치기, 요약, 리셋 문구 나누기."""

import json
from dataclasses import replace
from datetime import timedelta

from tests.helpers import NOW, antigravity, claude, codex, codex_error
from usage_tracker.models import SERVICES, SERVICE_NAMES, Thresholds
from usage_tracker.panel import PanelCard, PanelData
from usage_tracker.panel_payload import MenubarChoice, build_payload, build_summary
from usage_tracker.popover import CardNote, build_service_card
from usage_tracker.state import StateStore

T = Thresholds(80, 90)


def items(**usages):
    store = StateStore()
    out = []
    for service, usage in usages.items():
        store.update(service, usage)
        card = build_service_card(store.get(service), NOW, T, timedelta(minutes=10))
        out.append(PanelCard(card, menubar_on=True, can_toggle=True))
    return out


def payload(cards, **kw):
    data = PanelData("확인 12:00", False, tuple(cards), kw.pop("notes", ()), kw.pop("broken", ()))
    choices = [MenubarChoice(s, SERVICE_NAMES[s], True, True, False) for s in SERVICES]
    return build_payload(data, icon=lambda s: f"/icons/{s}.png", menubar_choices=choices, info=["줄"])


def test_payload_is_json_and_merges_antigravity():
    result = payload(items(
        claude=replace(claude(62, 17, plan_type="max_5x"), account="a@x.com"),
        codex=codex(30, 10),
        antigravity_gemini=replace(antigravity(29, 5), account="g@x.com"),
        antigravity_3p=replace(antigravity(7, 1), account="g@x.com"),
    ))
    json.dumps(result, ensure_ascii=False)  # 직렬화 가능
    assert [c["id"] for c in result["cards"]] == ["claude", "codex", "antigravity"]
    claude_card, _, agy = result["cards"]
    assert claude_card["plan"] == "Max 5x" and claude_card["account"] == "a@x.com"
    assert claude_card["icon"] == "/icons/claude.png"
    window = claude_card["groups"][0]["windows"][0]
    assert window["display"] == "62%" and window["level"] == "green"
    assert window["relative"].endswith("후 리셋") and window["absolute"]
    assert agy["name"] == "Antigravity" and agy["account"] == "g@x.com"
    assert [(g["id"], g["label"]) for g in agy["groups"]] == [
        ("antigravity_gemini", "Gemini"), ("antigravity_3p", "Claude·GPT"),
    ]
    assert len(result["settings"]["menubar"]) == 4 and result["settings"]["info"] == ["줄"]


def test_summary_prefers_exhausted_limit():
    summary = build_summary(items(codex=codex(50, 10), antigravity_3p=antigravity(100, 30)))
    assert summary["level"] == "red"
    assert summary["text"].startswith("Antigravity Claude·GPT")
    assert "소진" in summary["text"]


def test_summary_highest_usage_and_calm_state():
    warn = build_summary(items(claude=claude(85, 10), codex=codex(30, 10)))
    assert warn["level"] == "yellow" and warn["text"] == "Claude 5시간 85% 사용"
    calm = build_summary(items(claude=claude(20, 10), codex=codex(30, 40)))
    assert calm == {"text": "모든 한도에 여유가 있어요", "detail": "가장 높은 건 Codex 주간 40%", "level": "green"}


def test_failed_service_and_missing_values():
    result = payload(items(codex=codex_error(), claude=claude(None, 10)),
                     notes=(CardNote("info", "안내"),), broken=("Antigravity Gemini",))
    codex_card = next(c for c in result["cards"] if c["id"] == "codex")
    assert codex_card["status"] == "failed" and codex_card["groups"][0]["windows"] == []
    assert codex_card["notes"][0]["kind"] == "error"
    missing = next(c for c in result["cards"] if c["id"] == "claude")["groups"][0]["windows"][0]
    assert missing["display"] == "—" and missing["percent"] is None
    assert [n["text"] for n in result["notes"]] == ["Antigravity Gemini: 표시 오류", "안내"]


def test_merged_status_is_worst_of_groups():
    agy = payload(items(antigravity_gemini=antigravity(10, 1), antigravity_3p=antigravity(10, 1, error="x")))
    card = agy["cards"][0]
    assert card["status"] == "failed" and card["badge"] == "조회 실패"
    assert card["groups"][1]["notes"][0] == {"kind": "error", "text": "x", "level": None}
    assert card["notes"] == []


def test_card_shows_account_without_switch_fields():
    cards = items(
        claude=replace(claude(), account="work@x.com"),
        antigravity_gemini=replace(antigravity(), account="g@x.com"),
    )
    result = build_payload(PanelData("", False, tuple(cards)), icon=lambda s: None, menubar_choices=[], info=[])
    by_id = {c["id"]: c for c in result["cards"]}
    assert by_id["claude"]["account"] == "work@x.com"
    assert by_id["antigravity"]["account"] == "g@x.com"
    assert all("accounts" not in c and "loginProvider" not in c for c in result["cards"])
