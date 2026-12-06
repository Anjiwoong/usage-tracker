import json

from usage_tracker.models import SERVICES
from usage_tracker import preferences as prefs_module
from usage_tracker.preferences import Preferences, load_preferences, save_preferences


def test_default_shows_every_service(tmp_path):
    prefs = load_preferences(tmp_path / "missing.json")
    assert prefs.menubar_services() == SERVICES


def test_round_trip_keeps_service_order(tmp_path):
    path = tmp_path / "a" / "prefs.json"
    prefs = Preferences().with_menubar_visible("antigravity_3p", False).with_menubar_visible("claude", False)
    assert save_preferences(prefs, path)
    loaded = load_preferences(path)
    assert loaded.menubar_services() == ("codex", "antigravity_gemini")
    assert json.loads(path.read_text())["menubar_hidden"] == ["claude", "antigravity_3p"]
    assert loaded.with_menubar_visible("claude", True).menubar_services()[0] == "claude"
    assert not list(path.parent.glob(".preferences-*"))  # 임시 파일이 남지 않음


def test_broken_or_unknown_values_fall_back(tmp_path):
    path = tmp_path / "prefs.json"
    path.write_text("{not json")
    assert load_preferences(path) == Preferences()
    path.write_text(json.dumps({"menubar_hidden": "claude"}))
    assert load_preferences(path) == Preferences()
    path.write_text(json.dumps({"menubar_hidden": ["cursor", 3, "codex"]}))
    assert load_preferences(path).menubar_hidden == frozenset({"codex"})


def test_save_failure_returns_false(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    assert save_preferences(Preferences(), blocker / "sub" / "prefs.json") is False


def test_tests_use_isolated_path(tmp_path):
    # conftest가 모듈의 경로 함수를 바꿔, 기본 경로로 저장해도 실제 홈에 쓰지 않는다.
    assert prefs_module.preferences_path().is_relative_to(tmp_path)
    assert save_preferences(Preferences().with_menubar_visible("codex", False))
    assert load_preferences().menubar_services()[1:] == ("antigravity_gemini", "antigravity_3p")
