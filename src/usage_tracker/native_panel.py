"""SwiftUI 패널(native/UsagePanel → libUsagePanel.dylib)을 읽어 쓴다.

dylib이 없거나(빌드 전) 읽지 못하면 None을 돌려주고, 앱은 PyObjC로 그린 패널을 쓴다.
USAGE_TRACKER_NATIVE_PANEL=0 이면 일부러 끈다. 빌드: scripts/build-panel.sh
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Callable

import objc
from Foundation import NSObject

PACKAGE_DIR = Path(__file__).resolve().parent
DYLIB_PATH = PACKAGE_DIR / "native" / "libUsagePanel.dylib"
HOST_CLASS = "UsagePanelHost"


class PanelBridge(NSObject):
    """Swift 패널 → 파이썬. 패널은 panelAction:(JSON 문자열)을 부른다."""

    def initWithHandler_(self, handler):
        self = objc.super(PanelBridge, self).init()
        if self is None:
            return None
        self.handler = handler
        return self

    @objc.typedSelector(b"v@:@")
    def panelAction_(self, payload):
        try:
            action = json.loads(str(payload))
        except ValueError:
            return
        if isinstance(action, dict):
            try:
                self.handler(action)
            except Exception as exc:  # noqa: BLE001 — 동작 하나의 실패가 앱을 멈추지 않게
                print(f"[usage-tracker] 패널 동작 실패: {exc!r}", file=sys.stderr)


class NativePanel:
    """UsagePanelHost를 감싼다. update가 실패하면 failed가 켜지고 앱은 예전 패널로 돌아간다."""

    def __init__(self, host, on_action: Callable[[dict], None]) -> None:
        self._host = host
        self._bridge = PanelBridge.alloc().initWithHandler_(on_action)
        host.setActionTarget_(self._bridge)
        self.failed = False

    def view_controller(self):
        return self._host.viewController()

    def update(self, payload: dict) -> bool:
        ok = bool(self._host.update_(json.dumps(payload, ensure_ascii=False)))
        if not ok:
            self.failed = True
        return ok

    def will_show(self) -> None:
        self._host.panelWillShow()

    def did_close(self) -> None:
        self._host.panelDidClose()


def load_native_panel(on_action: Callable[[dict], None], path: Path = DYLIB_PATH) -> NativePanel | None:
    if os.environ.get("USAGE_TRACKER_NATIVE_PANEL", "1") == "0":
        return None
    if not path.is_file():
        print(f"[usage-tracker] SwiftUI 패널 없음({path.name}) — scripts/build-panel.sh로 빌드하면 사용", file=sys.stderr)
        return None
    try:
        ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
        host = objc.lookUpClass(HOST_CLASS).alloc().init()
        return NativePanel(host, on_action)
    except Exception as exc:  # noqa: BLE001
        print(f"[usage-tracker] SwiftUI 패널을 읽지 못해 기본 패널 사용: {exc!r}", file=sys.stderr)
        return None


# ---------------------------------------------------------------- 아이콘


def icon_cache_dir() -> Path:
    return Path.home() / "Library" / "Caches" / "usage-tracker" / "icons"


_icon_paths: dict[str, str | None] = {}


def service_icon_png(service: str, points: float = 22.0, scale: int = 4) -> str | None:
    """메뉴바와 같은 정규화 아이콘을 PNG로 캐시해 경로를 준다(SwiftUI가 파일로 읽는다)."""
    from usage_tracker.icons import service_icon_path

    source = service_icon_path(service)
    if not source:
        return None
    try:
        stamp = f"{source}|{os.stat(source).st_mtime_ns}|{points}|{scale}"
    except OSError:
        return None
    key = hashlib.sha1(stamp.encode()).hexdigest()[:12]
    cached = _icon_paths.get(key)
    if cached and os.path.isfile(cached):
        return cached
    target = icon_cache_dir() / f"{service}-{key}.png"
    if not target.is_file():
        try:
            _write_png(source, points, scale, target)
        except Exception as exc:  # noqa: BLE001 — 아이콘은 없어도 된다
            print(f"[usage-tracker] {service} 아이콘 저장 실패: {exc!r}", file=sys.stderr)
            return None
    _icon_paths[key] = str(target)
    return str(target)


def _write_png(source: str, points: float, scale: int, target: Path) -> None:
    from AppKit import (
        NSBitmapImageFileTypePNG,
        NSBitmapImageRep,
        NSCalibratedRGBColorSpace,
        NSCompositingOperationSourceOver,
        NSGraphicsContext,
        NSMakeRect,
    )

    from usage_tracker.icon_image import normalized_icon

    image = normalized_icon(source, points)
    if image is None:
        raise ValueError("아이콘 없음")
    pixels = int(points * scale)
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, pixels, pixels, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    context = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(context)
    image.drawInRect_fromRect_operation_fraction_(
        NSMakeRect(0, 0, pixels, pixels), NSMakeRect(0, 0, 0, 0), NSCompositingOperationSourceOver, 1.0
    )
    context.flushGraphics()
    NSGraphicsContext.restoreGraphicsState()
    data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, None)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    data.writeToFile_atomically_(str(tmp), True)
    os.replace(tmp, target)
