from __future__ import annotations

import os
import plistlib
from pathlib import Path

from usage_tracker.models import ANTIGRAVITY_SERVICES

_PACKAGE_DIR = Path(__file__).resolve().parent
BUNDLED_CLAUDE_ICON = _PACKAGE_DIR / "assets" / "claude.png"
BUNDLED_CODEX_ICON = _PACKAGE_DIR / "assets" / "codex.png"
BUNDLED_ANTIGRAVITY_ICON = _PACKAGE_DIR / "assets" / "antigravity.png"
ANTIGRAVITY_APP = Path("/Applications/Antigravity.app")

CODEX_ICON_CANDIDATES = (
    "/Applications/Codex.app/Contents/Resources/icon.icns",
    "/Applications/Codex.app/Contents/Resources/app.icns",
    "/Applications/ChatGPT.app/Contents/Resources/icon-codex-dark-color.png",
    "/Applications/ChatGPT.app/Contents/Resources/icon-codex-light.png",
    str(BUNDLED_CODEX_ICON),
)

CLAUDE_ICON_CANDIDATES = (
    "/Applications/Claude.app/Contents/Resources/AppIcon.icns",
    "/Applications/Claude.app/Contents/Resources/app.icns",
    str(BUNDLED_CLAUDE_ICON),
)


def resolve_icon_path(candidates: tuple[str, ...]) -> str | None:
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def codex_icon_path() -> str | None:
    return resolve_icon_path(CODEX_ICON_CANDIDATES)


def claude_icon_path() -> str | None:
    return resolve_icon_path(CLAUDE_ICON_CANDIDATES)


def app_bundle_icon(app: Path) -> str | None:
    """Info.plist의 CFBundleIconFile. Resources의 .icns는 대개 파일 형식 아이콘이 더 많아 이름으로 고른다."""
    try:
        with open(app / "Contents" / "Info.plist", "rb") as handle:
            name = plistlib.load(handle).get("CFBundleIconFile")
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    if not isinstance(name, str) or not name or "/" in name:
        return None
    if not name.endswith(".icns"):
        name += ".icns"
    return str(app / "Contents" / "Resources" / name)


def antigravity_icon_path() -> str | None:
    """Antigravity 앱이 있으면 그 아이콘, 없으면(CLI만 설치) 번들 아이콘."""
    app_icon = app_bundle_icon(ANTIGRAVITY_APP)
    return resolve_icon_path(tuple(p for p in (app_icon, str(BUNDLED_ANTIGRAVITY_ICON)) if p))


def service_icon_path(service: str) -> str | None:
    if service == "claude":
        return claude_icon_path()
    if service == "codex":
        return codex_icon_path()
    if service in ANTIGRAVITY_SERVICES:
        return antigravity_icon_path()
    return None
