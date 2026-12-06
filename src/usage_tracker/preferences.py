"""메뉴에서 바꾸는 사용자 설정(메뉴바에 보일 서비스)을 저장한다.

`.env`는 재시작이 필요한 운영 설정이고, 여기는 메뉴에서 바로 바꾸고 다음 실행에도 유지할 값이다.
숨긴 서비스를 저장한다(나중에 추가되는 서비스는 기본으로 보이게). 메인 스레드에서만 쓴다.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from usage_tracker.models import SERVICES

PREFERENCES_VERSION = 1


def preferences_path() -> Path:
    return Path.home() / "Library" / "Application Support" / "usage-tracker" / "preferences.json"


@dataclass(frozen=True)
class Preferences:
    menubar_hidden: frozenset[str] = field(default_factory=frozenset)

    def menubar_visible(self, service: str) -> bool:
        return service not in self.menubar_hidden

    def menubar_services(self) -> tuple[str, ...]:
        return tuple(service for service in SERVICES if self.menubar_visible(service))

    def with_menubar_visible(self, service: str, visible: bool) -> Preferences:
        hidden = set(self.menubar_hidden)
        if visible:
            hidden.discard(service)
        else:
            hidden.add(service)
        return Preferences(menubar_hidden=frozenset(hidden))


def load_preferences(path: Path | None = None) -> Preferences:
    """파일이 없거나 깨졌으면 기본값(모두 표시). 모르는 서비스 이름은 무시한다."""
    path = path or preferences_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Preferences()
    except (OSError, ValueError) as exc:
        print(f"[usage-tracker] 설정 파일을 읽지 못해 기본값 사용: {exc!r}", file=sys.stderr)
        return Preferences()
    hidden = data.get("menubar_hidden") if isinstance(data, dict) else None
    if not isinstance(hidden, list):
        return Preferences()
    return Preferences(menubar_hidden=frozenset(s for s in hidden if isinstance(s, str) and s in SERVICES))


def save_preferences(preferences: Preferences, path: Path | None = None) -> bool:
    """원자적으로 저장한다(쓰는 도중 꺼져도 이전 파일이 남음). 실패하면 False."""
    path = path or preferences_path()
    payload = {
        "version": PREFERENCES_VERSION,
        "menubar_hidden": [s for s in SERVICES if s in preferences.menubar_hidden],
    }
    tmp_name: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, prefix=".preferences-", suffix=".json", delete=False
        ) as handle:
            tmp_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, path)
        return True
    except OSError as exc:
        print(f"[usage-tracker] 설정 저장 실패: {exc!r}", file=sys.stderr)
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False
