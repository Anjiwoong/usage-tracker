"""계정 전환: 각 CLI의 공식 로그인 명령을 터미널에서 띄운다.

앱은 인증 정보를 직접 읽고 쓰지 않는다. 로그인은 CLI가 하고, 앱은 계정이 바뀐 것을 알아채면
새로고침만 한다. 터미널은 `.command` 파일을 `open`으로 열어 띄운다(자동화 권한이 필요 없다).
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from usage_tracker.antigravity_fetcher import load_agy_account, resolve_agy_executable
from usage_tracker.claude_fetcher import load_claude_account
from usage_tracker.codex_fetcher import find_in_login_shell, resolve_codex_executable

CLAUDE = "claude"
CODEX = "codex"
ANTIGRAVITY = "antigravity"
PROVIDERS = (CLAUDE, CODEX, ANTIGRAVITY)


@dataclass(frozen=True)
class LoginProvider:
    key: str
    name: str
    command: str  # 실행 파일 이름
    args: tuple[str, ...]
    guide: str  # 터미널에 먼저 보여 줄 안내


LOGIN_PROVIDERS = {
    CLAUDE: LoginProvider(
        CLAUDE,
        "Claude",
        "claude",
        ("auth", "login"),
        "브라우저가 열리면 바꿀 계정으로 로그인하세요.",
    ),
    CODEX: LoginProvider(
        CODEX,
        "Codex",
        "codex",
        ("login",),
        "브라우저가 열리면 바꿀 ChatGPT 계정으로 로그인하세요.",
    ),
    ANTIGRAVITY: LoginProvider(
        ANTIGRAVITY,
        "Antigravity",
        "agy",
        (),
        "agy가 열리면 /logout 을 입력한 뒤 /login 으로 바꿀 Google 계정에 로그인하세요.\n"
        "로그인이 끝나면 /exit 또는 Ctrl+C 로 나오면 됩니다.",
    ),
}


def scripts_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "usage-tracker"


def _find_claude() -> str | None:
    return shutil.which("claude") or find_in_login_shell("claude")


def resolve_executable(provider: str) -> str | None:
    if provider == CLAUDE:
        return _find_claude()
    if provider == CODEX:
        return resolve_codex_executable()
    if provider == ANTIGRAVITY:
        return resolve_agy_executable()
    return None


def build_login_script(provider: LoginProvider, executable: str | None, current: str | None) -> str:
    """터미널에서 실행할 zsh 스크립트. 인증 정보나 토큰은 넣지 않는다."""
    command = shlex.join([executable or provider.command, *provider.args])
    lines = [
        "#!/bin/zsh -l",
        "clear",
        f"echo {shlex.quote(f'[usage-tracker] {provider.name} 계정 전환')}",
        f"echo {shlex.quote('현재 계정: ' + (current or '알 수 없음'))}",
        "echo",
    ]
    lines += [f"echo {shlex.quote(line)}" for line in provider.guide.splitlines()]
    lines += [
        "echo",
        command,
        "echo",
        f"echo {shlex.quote('끝났습니다. 계정이 바뀌면 메뉴바 앱이 알아서 새로고침합니다. 이 창은 닫아도 됩니다.')}",
    ]
    return "\n".join(lines) + "\n"


def current_account(provider: str) -> str | None:
    if provider == CLAUDE:
        return load_claude_account()
    if provider == ANTIGRAVITY:
        return load_agy_account()
    return None  # Codex 이메일은 app-server로만 알 수 있다(account_marker는 파일 시각으로 본다)


def codex_auth_path() -> Path:
    home = os.environ.get("CODEX_HOME")
    return (Path(home) if home else Path.home() / ".codex") / "auth.json"


def account_marker(provider: str) -> object:
    """로그인이 바뀌었는지 비교할 값. 인증 내용은 읽지 않는다."""
    if provider == CODEX:
        try:
            return codex_auth_path().stat().st_mtime_ns
        except OSError:
            return None
    return current_account(provider)


def open_login_terminal(
    provider_key: str,
    *,
    current: str | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> str | None:
    """터미널에 로그인 명령을 띄운다. 실패하면 사용자에게 보여 줄 문구, 성공하면 None."""
    provider = LOGIN_PROVIDERS[provider_key]
    executable = resolve_executable(provider_key)
    if executable is None:
        return f"{provider.command} CLI를 찾을 수 없습니다"
    folder = scripts_dir()
    path = folder / f"login-{provider_key}.command"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(build_login_script(provider, executable, current))
        path.chmod(0o700)
    except OSError as exc:
        return f"로그인 스크립트를 만들 수 없음: {type(exc).__name__}"
    try:
        result = run(["/usr/bin/open", "-a", "Terminal", str(path)], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"터미널을 열 수 없음: {type(exc).__name__}"
    if result.returncode != 0:
        return "터미널을 열 수 없음"
    return None


class AccountWatcher:
    """터미널을 띄운 뒤 일정 시간 동안 로그인이 바뀌는지 보고, 바뀌면 on_change를 한 번 부른다."""

    def __init__(self, provider: str, *, checks: int, marker: Callable[[str], object] = account_marker) -> None:
        self.provider = provider
        self._marker = marker
        self._initial = marker(provider)
        self._left = checks

    def check(self) -> bool | None:
        """True: 바뀜(끝), None: 계속 지켜봄, False: 시간이 다 됨(끝)."""
        if self._marker(self.provider) != self._initial:
            return True
        self._left -= 1
        return None if self._left > 0 else False
