from __future__ import annotations

from contextlib import contextmanager

import rumps
from AppKit import (
    NSAttributedString,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSMutableAttributedString,
)

from usage_tracker.icon_image import normalized_icon
from usage_tracker.icons import service_icon_path
from usage_tracker.models import StatusLevel
from usage_tracker.popover import MenuLine

MENU_ICON_SIZE = 16


def _noop(_sender) -> None:
    pass


def level_color(level: StatusLevel | None) -> NSColor:
    """메뉴·메뉴바가 같은 기준(경고/위험 임계값)으로 같은 색을 쓴다."""
    if level == StatusLevel.RED:
        return NSColor.systemRedColor()
    if level == StatusLevel.YELLOW:
        return NSColor.systemOrangeColor()
    return NSColor.systemGreenColor()


def _append(result: NSMutableAttributedString, text: str, font: NSFont, color: NSColor) -> None:
    if not text:
        return
    result.appendAttributedString_(
        NSAttributedString.alloc().initWithString_attributes_(
            text, {NSFontAttributeName: font, NSForegroundColorAttributeName: color}
        )
    )


def _item_with_title(plain: str, attributed: NSAttributedString, *, enabled: bool = True) -> rumps.MenuItem:
    # 정보 줄은 클릭해도 아무 일도 없지만, 회색 비활성 글자로 흐려지지 않게 빈 콜백을 단다.
    item = rumps.MenuItem(plain, callback=_noop if enabled else None)
    item._menuitem.setAttributedTitle_(attributed)
    item._menuitem.setEnabled_(enabled)
    return item


def _text_item(line: MenuLine) -> rumps.MenuItem:
    if line.kind == "header":
        font, color = NSFont.boldSystemFontOfSize_(13), NSColor.labelColor()
    elif line.kind in ("reset", "footer", "info") or line.dimmed:
        font, color = NSFont.systemFontOfSize_(12), NSColor.secondaryLabelColor()
    elif line.kind == "alert":
        font, color = NSFont.boldSystemFontOfSize_(12), level_color(line.level)
    elif line.kind == "error":
        font, color = NSFont.systemFontOfSize_(12), NSColor.systemRedColor()
    else:
        font, color = NSFont.systemFontOfSize_(13), NSColor.labelColor()
    result = NSMutableAttributedString.alloc().init()
    _append(result, line.text, font, color)
    item = _item_with_title(line.text, result)
    if line.kind == "header" and line.service:
        icon = normalized_icon(service_icon_path(line.service), MENU_ICON_SIZE)
        if icon is not None:
            item._menuitem.setImage_(icon)
    return item


def _metric_item(line: MenuLine) -> rumps.MenuItem:
    text_font = NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.0)
    bar_font = NSFont.monospacedSystemFontOfSize_weight_(12, 0.5)
    text_color = NSColor.secondaryLabelColor() if line.dimmed else NSColor.labelColor()
    fill_color = NSColor.secondaryLabelColor() if line.dimmed else level_color(line.level)
    empty_color = NSColor.tertiaryLabelColor()

    bar = line.text[len(line.prefix): len(line.text) - len(line.suffix)]
    filled = bar.rstrip("▒")
    empty = bar[len(filled):]

    result = NSMutableAttributedString.alloc().init()
    _append(result, line.prefix, text_font, text_color)
    _append(result, filled, bar_font, fill_color)
    _append(result, empty, bar_font, empty_color)
    _append(result, line.suffix, text_font, text_color)
    return _item_with_title(line.text, result)


def menu_item_for_line(line: MenuLine) -> rumps.MenuItem | None:
    """separator는 None. 같은 문구가 여러 줄일 수 있으니 메뉴에는 고유 키로 넣어야 한다(set_menu_lines)."""
    if line.kind == "separator":
        return None
    if line.kind == "metric":
        return _metric_item(line)
    return _text_item(line)


def view_menu_item(view) -> rumps.MenuItem:
    """커스텀 NSView를 담은 정보 항목(클릭 동작 없음)."""
    # 뷰가 있어도 제목은 메뉴 폭 계산에 들어가므로 비워 두고, 요약은 접근성 라벨로만 준다.
    item = rumps.MenuItem("", callback=None)
    item._menuitem.setView_(view)
    item._menuitem.setAccessibilityLabel_(view.accessibilityLabel())
    return item


def _callback_registry() -> dict:
    from rumps.rumps import NSApp

    return NSApp._ns_to_py_and_callback


@contextmanager
def discard_items_on_error():
    """블록이 실패하면 그 안에서 만든 MenuItem의 전역 등록을 지운다.
    메뉴에 들어가지 못한 항목은 set_menu_items의 정리 대상이 되지 않는다."""
    registry = _callback_registry()
    before = set(registry)
    try:
        yield
    except BaseException:
        for created in [nsitem for nsitem in registry if nsitem not in before]:
            registry.pop(created, None)
        raise


def set_menu_items(menu, items: list[tuple[str, rumps.MenuItem | None]]) -> None:
    """rumps의 menu.update()는 제목을 키로 써서 같은 제목 줄을 조용히 버린다. 명시적 키로 넣는다.

    rumps는 MenuItem을 만들 때 클래스 전역 dict(NSApp._ns_to_py_and_callback)에 등록하고
    menu.clear()는 그 등록을 지우지 않는다. 렌더마다 새 줄을 만들므로, 이번에 빠지는 항목의
    등록을 지워 메모리가 계속 늘지 않게 한다(다시 넣는 항목은 그대로 둔다).
    """
    keep = {id(item) for _key, item in items if item is not None}
    registry = _callback_registry()
    for old in list(menu.values()):
        nsitem = getattr(old, "_menuitem", None)
        if nsitem is not None and id(old) not in keep:
            registry.pop(nsitem, None)
    menu.clear()
    for key, item in items:
        menu[key] = item
