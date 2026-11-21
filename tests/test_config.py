import pytest

from usage_tracker.config import load_config

KEYS = ("POLL_INTERVAL_SECONDS", "ALERT_THRESHOLD_WARN", "ALERT_THRESHOLD_CRITICAL")


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    # 실제 .env를 읽지 않는다.
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *_a, **_k: True)
    for key in KEYS + ("CURSOR_SESSION_TOKEN",):
        monkeypatch.delenv(key, raising=False)


def test_load_config_from_env(monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "30")
    monkeypatch.setenv("ALERT_THRESHOLD_WARN", "75")
    monkeypatch.setenv("ALERT_THRESHOLD_CRITICAL", "85")
    config = load_config()

    assert config.poll_interval_seconds == 30
    assert config.thresholds.warn == 75
    assert config.thresholds.critical == 85
    assert config.warnings == ()


def test_load_config_defaults():
    config = load_config()
    assert config.poll_interval_seconds == 60
    assert config.alert_threshold_warn == 80
    assert config.alert_threshold_critical == 90
    assert config.warnings == ()


def test_config_has_no_cursor_setting(monkeypatch):
    monkeypatch.setenv("CURSOR_SESSION_TOKEN", "leftover")
    config = load_config()
    assert not hasattr(config, "cursor_session_token")
    assert config.warnings == ()


@pytest.mark.parametrize("value", ["abc", "", "nan", "inf", "1e999"])
def test_invalid_interval_falls_back_without_crashing(monkeypatch, value):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", value)
    config = load_config()
    assert config.poll_interval_seconds == 60


@pytest.mark.parametrize("value, expected", [("0", 15), ("-5", 15), ("5", 15), ("99999", 3600)])
def test_out_of_range_interval_is_clamped(monkeypatch, value, expected):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", value)
    config = load_config()
    assert config.poll_interval_seconds == expected
    assert config.warnings


@pytest.mark.parametrize(
    "warn, critical",
    [("95", "90"), ("90", "90"), ("0", "50"), ("80", "150"), ("x", "90")],
)
def test_invalid_thresholds_fall_back_to_defaults(monkeypatch, warn, critical):
    monkeypatch.setenv("ALERT_THRESHOLD_WARN", warn)
    monkeypatch.setenv("ALERT_THRESHOLD_CRITICAL", critical)
    config = load_config()
    assert (config.alert_threshold_warn, config.alert_threshold_critical) == (80, 90)
    assert config.warnings
