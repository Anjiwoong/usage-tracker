from __future__ import annotations

import glob
import os
from pathlib import Path

from usage_tracker.models import ANTIGRAVITY_SERVICES

_PACKAGE_DIR = Path(__file__).resolve().parent
BUNDLED_CLAUDE_ICON = _PACKAGE_DIR / "assets" / "claude.png"
BUNDLED_CODEX_ICON = _PACKAGE_DIR / "assets" / "codex.png"
BUNDLED_ANTIGRAVITY_ICON = _PACKAGE_DIR / "assets" / "antigravity.png"
ANTIGRAVITY_APP_ICON_GLOB = "/Applications/Antigravity.app/Contents/Resources/*.icns"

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


def antigravity_icon_path() -> str | None:
    """Antigravity 앱이 있으면 그 아이콘, 없으면(CLI만 설치) 번들 아이콘."""
    app_icons = sorted(glob.glob(ANTIGRAVITY_APP_ICON_GLOB))
    return resolve_icon_path((*app_icons, str(BUNDLED_ANTIGRAVITY_ICON)))


def service_icon_path(service: str) -> str | None:
    if service == "claude":
        return claude_icon_path()
    if service == "codex":
        return codex_icon_path()
    if service in ANTIGRAVITY_SERVICES:
        return antigravity_icon_path()
    return None
