import pytest


@pytest.fixture(autouse=True)
def _no_real_credentials(monkeypatch, tmp_path):
    """테스트가 실제 키체인·인증 파일을 절대 읽지 않게 한다.
    키체인 테스트는 SECURITY_BIN과 subprocess.run을 각자 mock으로 바꾼다."""
    monkeypatch.setattr("usage_tracker.claude_fetcher.SECURITY_BIN", str(tmp_path / "no-security"))
    monkeypatch.setattr(
        "usage_tracker.claude_fetcher.credentials_paths",
        lambda: [tmp_path / "no-claude" / ".credentials.json"],
    )


@pytest.fixture(autouse=True)
def _reset_codex_cache():
    from usage_tracker import codex_fetcher

    codex_fetcher.clear_codex_executable_cache()
    yield
    codex_fetcher.clear_codex_executable_cache()
