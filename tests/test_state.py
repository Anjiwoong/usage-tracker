from datetime import timedelta

from tests.helpers import NOW, claude, claude_error, codex, codex_error
from usage_tracker.state import ServiceStatus, StateStore


def test_initial_status_is_loading():
    store = StateStore()
    assert [s.service for s in store.services()] == ["claude", "codex", "antigravity_gemini", "antigravity_3p"]
    assert store.status("claude", NOW) == ServiceStatus.LOADING


def test_first_failure_is_failed_without_fake_data():
    store = StateStore()
    store.update("codex", codex_error())
    state = store.get("codex")
    assert store.status("codex", NOW) == ServiceStatus.FAILED
    assert state.last_good is None
    assert state.last_success_at is None


def test_failure_keeps_last_good_value_and_real_success_time():
    store = StateStore()
    good = codex(52, 41, at=NOW)
    store.update("codex", good)
    later = NOW + timedelta(minutes=2)
    store.update("codex", codex_error(at=later))

    state = store.get("codex")
    assert store.status("codex", later) == ServiceStatus.ERROR
    assert state.last_good is good
    assert state.last_success_at == NOW  # 실패 시각으로 덮어쓰지 않는다
    assert state.last_attempt_at == later
    assert state.last_error


def test_recovery_after_failure_clears_error():
    store = StateStore()
    store.update("claude", claude_error())
    store.update("claude", claude(30, 20, at=NOW + timedelta(minutes=1)))
    assert store.status("claude", NOW + timedelta(minutes=1)) == ServiceStatus.OK
    assert store.get("claude").last_error is None


def test_stale_when_last_success_is_old():
    store = StateStore(stale_after=timedelta(minutes=5))
    store.update("claude", claude(at=NOW))
    assert store.status("claude", NOW + timedelta(minutes=4)) == ServiceStatus.OK
    assert store.status("claude", NOW + timedelta(minutes=6)) == ServiceStatus.STALE


def test_update_all_records_refresh_time_and_ignores_missing_services():
    store = StateStore()
    store.update_all({"claude": claude()}, at=NOW)
    assert store.last_refresh_at == NOW
    assert store.status("codex", NOW) == ServiceStatus.LOADING
