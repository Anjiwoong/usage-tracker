"""테스트가 mock을 빠뜨려도 실제 인증 정보·프로세스·네트워크·알림에 닿지 않게 한다.

전역 차단은 pytest_configure에서 걸고 되돌리지 않는다. 테스트 수집 중, monkeypatch.undo() 뒤,
테스트가 끝난 뒤까지 남은 스레드에서도 유지된다. 막힌 시도는 기록해 그 테스트를 실패시킨다
(앱 코드가 예외를 삼켜도 드러나게).
"""

import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_REAL_HOME = Path.home()


class RealAccessBlocked(AssertionError):
    pass


_blocked: list[str] = []
_protected_files: set[str] = set()
_child_roots: list[str] = []  # 이 아래 실행 파일(가짜 app-server 등)과 테스트용 python만 자식으로 허용


def _block(what: str):
    _blocked.append(what)
    raise RealAccessBlocked(f"테스트에서 실제 접근 차단: {what}")


def _protect(path: Path) -> None:
    _protected_files.update((os.path.abspath(path), os.path.realpath(path)))


def _audit(event: str, args: tuple) -> None:
    if event == "open" and isinstance(args[0], (str, bytes)):
        path = os.path.abspath(os.fsdecode(args[0]))
        if path in _protected_files:
            _block(f"open {path}")


def _child_allowed(args, executable=None, shell=False) -> bool:
    if shell:
        return False
    program = executable or (args if isinstance(args, (str, bytes, os.PathLike)) else args[0])
    program = os.fsdecode(program)
    if program == sys.executable:
        return True
    if not os.path.isabs(program):
        return False
    real = os.path.realpath(program)
    return any(real.startswith(root + os.sep) for root in _child_roots)


def _guard_files_and_env() -> None:
    claude_dirs = [_REAL_HOME / ".claude"]
    codex_dirs = [_REAL_HOME / ".codex"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        claude_dirs.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    if os.environ.get("CODEX_HOME"):
        codex_dirs.append(Path(os.environ["CODEX_HOME"]))
    for path in (_ROOT / ".env", _REAL_HOME / ".claude.json"):
        _protect(path)
    for directory in claude_dirs:
        _protect(directory / ".credentials.json")
        _protect(directory / ".claude.json")
    for directory in codex_dirs:
        _protect(directory / "auth.json")
    sys.addaudithook(_audit)

    fake_home = tempfile.mkdtemp(prefix="usage-tracker-test-home-")
    atexit.register(shutil.rmtree, fake_home, True)
    os.environ["HOME"] = fake_home
    for name in ("CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR", "CODEX_HOME"):
        os.environ.pop(name, None)

    import dotenv

    dotenv.load_dotenv = dotenv.main.load_dotenv = lambda *_a, **_k: False


def _guard_processes() -> None:
    real_init = subprocess.Popen.__init__

    def guarded_init(self, args, *rest, **kwargs):
        if not _child_allowed(args, kwargs.get("executable"), kwargs.get("shell", False)):
            program = args if isinstance(args, (str, bytes, os.PathLike)) else args[0]
            _block(f"실행 {program}")
        real_init(self, args, *rest, **kwargs)

    subprocess.Popen.__init__ = guarded_init
    os.system = lambda command: _block("os.system")


def _guard_network() -> None:
    import httpx

    def guarded(real):
        def call(self, address):
            if self.family in (socket.AF_INET, socket.AF_INET6):
                _block("네트워크 연결")
            return real(self, address)

        return call

    socket.socket.connect = guarded(socket.socket.connect)
    socket.socket.connect_ex = guarded(socket.socket.connect_ex)
    socket.getaddrinfo = lambda *_a, **_k: _block("DNS 조회")
    # MockTransport는 그대로 쓸 수 있게 실제 전송 계층만 막는다.
    httpx.HTTPTransport.handle_request = lambda *_a, **_k: _block("HTTP 요청")


def _guard_desktop() -> None:
    try:
        import rumps
    except ImportError:
        return
    rumps.notification = rumps.notifications.notify = lambda *_a, **_k: _block("알림")
    rumps.alert = lambda *_a, **_k: _block("경고 창")
    rumps.App.run = lambda *_a, **_k: _block("앱 실행")


def pytest_configure(config):
    _guard_files_and_env()
    _guard_processes()
    _guard_network()
    _guard_desktop()


@pytest.fixture(scope="session", autouse=True)
def _allow_fake_children(tmp_path_factory):
    _child_roots.append(os.path.realpath(tmp_path_factory.getbasetemp()))


@pytest.fixture(autouse=True)
def _fail_on_blocked_access():
    yield
    seen = _blocked[:]
    _blocked.clear()
    assert not seen, f"mock이 빠져 실제 접근을 시도함: {seen}"


@pytest.fixture
def blocked():
    """차단 자체를 시험하는 테스트용. 기대한 기록은 테스트가 직접 비운다."""
    return _blocked


@pytest.fixture(autouse=True)
def _no_real_credentials(monkeypatch, tmp_path):
    """테스트가 실제 키체인·인증 파일을 절대 읽지 않게 한다.
    키체인 테스트는 SECURITY_BIN과 subprocess.run을 각자 mock으로 바꾼다."""
    monkeypatch.setattr("usage_tracker.claude_fetcher.SECURITY_BIN", str(tmp_path / "no-security"))
    monkeypatch.setattr(
        "usage_tracker.claude_fetcher.credentials_paths",
        lambda: [tmp_path / "no-claude" / ".credentials.json"],
    )
    monkeypatch.setattr("usage_tracker.config.load_dotenv", lambda *_a, **_k: False)


@pytest.fixture(autouse=True)
def _fixed_clock():
    """앱이 읽는 현재 시각을 가짜 데이터의 기준 시각(tests.helpers.NOW)에, 현지 시간대를 KST에 고정한다.
    실행한 날짜·시각에 따라 리셋됨·오래됨 판정이 바뀌지 않게.
    시간대도 고정해야 9999-12-31 UTC의 현지 변환 오류(이상 값 격리 테스트)가 어디서나 재현된다. monkeypatch.undo()와 무관하게 유지된다."""
    from tests.helpers import NOW

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.astimezone().replace(tzinfo=None)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "Asia/Seoul")
        time.tzset()
        # datetime.now를 부르는 모듈 전부. main.utcnow는 popover의 시계를 쓴다.
        for module in ("claude_fetcher", "codex_fetcher", "antigravity_fetcher", "popover", "refresh", "state"):
            patch.setattr(f"usage_tracker.{module}.datetime", FixedClock)
        yield
    time.tzset()


@pytest.fixture(autouse=True)
def _reset_codex_cache():
    from usage_tracker import antigravity_fetcher, codex_fetcher

    codex_fetcher.clear_codex_executable_cache()
    antigravity_fetcher.clear_agy_executable_cache()
    yield
    codex_fetcher.clear_codex_executable_cache()
    antigravity_fetcher.clear_agy_executable_cache()


@pytest.fixture(autouse=True)
def _no_real_agy(monkeypatch):
    """실제 PATH의 agy를 찾지 않게 한다(앱을 만드는 테스트가 실제 CLI를 실행하지 않게).
    실행 파일 찾기를 시험하는 테스트는 원래 함수를 직접 쓴다."""
    monkeypatch.setattr("usage_tracker.antigravity_fetcher.find_agy_executable", lambda: None)


@pytest.fixture(autouse=True)
def _isolated_preferences(monkeypatch, tmp_path):
    """메뉴바 표시 설정은 테스트마다 빈 임시 파일에서 시작한다(테스트끼리 섞이지 않게)."""
    monkeypatch.setattr(
        "usage_tracker.preferences.preferences_path",
        lambda: tmp_path / "prefs" / "preferences.json",
    )
