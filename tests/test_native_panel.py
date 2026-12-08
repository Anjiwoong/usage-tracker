"""SwiftUI 패널 dylib 읽기와 동작 전달. dylib이 없으면(빌드 전) 건너뛴다."""

import json

import pytest

from usage_tracker import native_panel


def test_missing_dylib_returns_none(tmp_path):
    assert native_panel.load_native_panel(lambda a: None, tmp_path / "none.dylib") is None


def test_disabled_by_env(monkeypatch):
    monkeypatch.setenv("USAGE_TRACKER_NATIVE_PANEL", "0")
    assert native_panel.load_native_panel(lambda a: None) is None


def test_bridge_parses_actions():
    got = []
    bridge = native_panel.PanelBridge.alloc().initWithHandler_(got.append)
    bridge.panelAction_('{"type": "refresh"}')
    bridge.panelAction_("not json")
    assert got == [{"type": "refresh"}]


@pytest.mark.skipif(not native_panel.DYLIB_PATH.is_file(), reason="SwiftUI 패널 빌드 전")
def test_native_host_accepts_payload_and_rejects_garbage():
    from AppKit import NSApplication

    from tests.test_panel_payload import items, payload
    from tests.helpers import claude

    NSApplication.sharedApplication()
    panel = native_panel.load_native_panel(lambda a: None)
    assert panel is not None
    assert panel.update(payload(items(claude=claude())))
    assert panel.view_controller().view() is not None
    panel.will_show()
    panel.did_close()
    assert not panel.update({"cards": "wrong"})
    assert panel.failed


def test_icon_png_is_cached(monkeypatch, tmp_path):
    from AppKit import NSApplication

    from usage_tracker.icons import BUNDLED_CLAUDE_ICON

    NSApplication.sharedApplication()
    monkeypatch.setattr(native_panel, "icon_cache_dir", lambda: tmp_path)
    monkeypatch.setattr("usage_tracker.icons.service_icon_path", lambda s: str(BUNDLED_CLAUDE_ICON))
    native_panel._icon_paths.clear()
    first = native_panel.service_icon_png("claude")
    assert first is not None and first.startswith(str(tmp_path))
    assert native_panel.service_icon_png("claude") == first
    with open(first, "rb") as handle:
        assert handle.read(8) == b"\x89PNG\r\n\x1a\n"
