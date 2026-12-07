"""각 서비스 카드에 로그인 계정(이메일)을 표시한다."""

import json
from dataclasses import replace
from datetime import timedelta

from tests.helpers import NOW, antigravity, claude, codex
from usage_tracker import antigravity_fetcher as af
from usage_tracker import claude_fetcher as cf
from usage_tracker.codex_fetcher import parse_codex_account
from usage_tracker.models import ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY, Thresholds
from usage_tracker.popover import build_service_card, build_service_lines
from usage_tracker.state import StateStore

T = Thresholds(80, 90)


# ---------------------------------------------------------------- Claude


def write_claude_json(path, account):
    path.write_text(json.dumps({"numStartups": 3, "oauthAccount": account}))


def test_claude_account_from_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    cf._account_cache.clear()
    write_claude_json(tmp_path / ".claude.json", {"emailAddress": "me@example.com"})
    assert cf.load_claude_account() == "me@example.com"


def test_claude_account_prefers_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "alt"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    cf._account_cache.clear()
    write_claude_json(tmp_path / ".claude.json", {"emailAddress": "home@example.com"})
    write_claude_json(config / ".claude.json", {"emailAddress": "alt@example.com"})
    assert cf.load_claude_account() == "alt@example.com"


def test_claude_account_missing_or_broken(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    cf._account_cache.clear()
    assert cf.load_claude_account() is None
    (tmp_path / ".claude.json").write_text("{not json")
    assert cf.load_claude_account() is None
    write_claude_json(tmp_path / ".claude.json", "oops")
    assert cf.load_claude_account() is None


# ---------------------------------------------------------------- Codex


def test_parse_codex_account():
    assert parse_codex_account({"result": {"account": {"email": " me@example.com "}}}) == "me@example.com"
    assert parse_codex_account({"result": {"account": {"type": "apiKey"}}}) is None
    assert parse_codex_account({"result": {"account": None}}) is None
    assert parse_codex_account({"error": {"message": "x"}}) is None


# ---------------------------------------------------------------- Antigravity


def test_agy_account(monkeypatch, tmp_path):
    monkeypatch.setattr(af, "google_accounts_path", lambda: tmp_path / "google_accounts.json")
    assert af.load_agy_account() is None
    (tmp_path / "google_accounts.json").write_text(json.dumps({"active": "me@gmail.com", "old": []}))
    assert af.load_agy_account() == "me@gmail.com"
    (tmp_path / "google_accounts.json").write_text(json.dumps({"active": None}))
    assert af.load_agy_account() is None


# ---------------------------------------------------------------- 표시


def test_card_and_text_menu_show_account():
    store = StateStore()
    store.update("claude", replace(claude(), account="me@example.com"))
    state = store.get("claude")
    card = build_service_card(state, NOW, T, timedelta(minutes=10))
    assert card.account == "me@example.com"
    texts = [line.text for line in build_service_lines(state, NOW, T, timedelta(minutes=10))]
    assert texts[1].strip() == "me@example.com"


def test_no_account_line_when_unknown():
    store = StateStore()
    store.update("codex", codex())
    state = store.get("codex")
    assert build_service_card(state, NOW, T, timedelta(minutes=10)).account is None
    texts = [line.text for line in build_service_lines(state, NOW, T, timedelta(minutes=10))]
    assert "5시간" in texts[1]


def test_antigravity_cards_share_account():
    store = StateStore()
    for service in (ANTIGRAVITY_GEMINI, ANTIGRAVITY_THIRD_PARTY):
        store.update(service, replace(antigravity(), account="me@gmail.com"))
        assert build_service_card(store.get(service), NOW, T, timedelta(minutes=10)).account == "me@gmail.com"
