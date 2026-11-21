from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_install_script_sets_bundle_identifier_idempotently():
    script = (ROOT / "scripts" / "install-autostart.sh").read_text()
    assert "Print :CFBundleIdentifier" in script  # 있으면 건너뜀
    assert "Add :CFBundleIdentifier string \"com.usage-tracker.menubar\"" in script
    assert script.index("PlistBuddy") < script.index("launchctl bootstrap")


def test_readme_uses_current_claude_login_command():
    readme = (ROOT / "README.md").read_text()
    assert "claude auth login" in readme
    assert "`claude login`" not in readme
