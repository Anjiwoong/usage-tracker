from usage_tracker.icons import (
    BUNDLED_CLAUDE_ICON,
    BUNDLED_CODEX_ICON,
    claude_icon_path,
    codex_icon_path,
)


def test_bundled_claude_icon_exists():
    assert BUNDLED_CLAUDE_ICON.is_file()


def test_claude_icon_path_uses_bundled_fallback(monkeypatch):
    monkeypatch.setattr("usage_tracker.icons.os.path.isfile", lambda path: path == str(BUNDLED_CLAUDE_ICON))
    assert claude_icon_path() is not None
    assert claude_icon_path().endswith("claude.png")


def test_bundled_codex_icon_exists():
    assert BUNDLED_CODEX_ICON.is_file()


def test_codex_icon_path_resolves():
    assert codex_icon_path() is not None


def test_antigravity_icon_uses_bundle_icon_file(monkeypatch, tmp_path):
    import plistlib

    from usage_tracker import icons

    app = tmp_path / "Antigravity.app"
    resources = app / "Contents" / "Resources"
    resources.mkdir(parents=True)
    for name in ("a-file-type.icns", "Antigravity.icns"):
        (resources / name).write_bytes(b"")
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIconFile": "Antigravity"}))
    monkeypatch.setattr(icons, "ANTIGRAVITY_APP", app)
    assert icons.service_icon_path("antigravity_gemini") == str(resources / "Antigravity.icns")

    (app / "Contents" / "Info.plist").write_bytes(b"broken")
    assert icons.service_icon_path("antigravity_3p") == str(icons.BUNDLED_ANTIGRAVITY_ICON)
    monkeypatch.setattr(icons, "ANTIGRAVITY_APP", tmp_path / "missing.app")
    assert icons.service_icon_path("antigravity_3p") == str(icons.BUNDLED_ANTIGRAVITY_ICON)
