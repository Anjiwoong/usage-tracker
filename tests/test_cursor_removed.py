import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_cursor_module_is_gone():
    assert importlib.util.find_spec("usage_tracker.cursor_fetcher") is None


def test_no_cursor_references_in_app_docs_or_settings():
    paths = list((ROOT / "src").rglob("*.py")) + [
        ROOT / "README.md",
        ROOT / ".env.example",
        ROOT / "pyproject.toml",
    ]
    offenders = [str(p.relative_to(ROOT)) for p in paths if "cursor" in p.read_text().lower()]
    assert offenders == []
