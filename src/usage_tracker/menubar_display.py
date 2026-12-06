from __future__ import annotations

import math

from AppKit import (
    NSAttributedString,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSKernAttributeName,
    NSMutableAttributedString,
    NSTextAttachment,
)

from usage_tracker.icon_image import normalized_icon
from usage_tracker.icons import service_icon_path
from usage_tracker.menu_style import level_color
from usage_tracker.models import StatusLevel
from usage_tracker.popover import MenubarEntry, menubar_fallback_title

ICON_SIZE = 13.0
ICON_BASELINE_OFFSET = -2.0  # 13pt와 함께 숫자의 세로 중심·정수 픽셀에 맞는다

FALLBACK_GLYPHS = {"claude": "◇", "codex": "◈", "antigravity_gemini": "△", "antigravity_3p": "△"}
EMPTY_TITLE = "Usage"  # 메뉴바에 고른 서비스가 없을 때(메뉴를 열 자리는 남긴다)


def _icon_attachment(service: str) -> NSAttributedString:
    image = normalized_icon(service_icon_path(service), ICON_SIZE)
    if image is not None:
        attachment = NSTextAttachment.alloc().init()
        attachment.setImage_(image)
        attachment.setBounds_(((0, ICON_BASELINE_OFFSET), (ICON_SIZE, ICON_SIZE)))
        return NSAttributedString.attributedStringWithAttachment_(attachment)
    return NSAttributedString.alloc().initWithString_(FALLBACK_GLYPHS.get(service, "•"))


def _entry_color(entry: MenubarEntry) -> NSColor | None:
    if entry.dimmed:
        return NSColor.secondaryLabelColor()
    if entry.level in (StatusLevel.YELLOW, StatusLevel.RED):
        return level_color(entry.level)
    # 평상시엔 labelColor — 초록 표시를 반복하지 않는다. attributedTitle은 색을 지정하지 않으면
    # 기본 검정으로 그려져 다크 메뉴바에서 안 보이므로, 외형에 따라 바뀌는 동적 색을 명시한다.
    return NSColor.labelColor()


def build_menubar_attributed_title(entries: list[MenubarEntry]) -> NSMutableAttributedString:
    font = NSFont.monospacedDigitSystemFontOfSize_weight_(NSFont.systemFontSize() - 0.5, 0.0)
    result = NSMutableAttributedString.alloc().init()

    def append_text(text: str, color: NSColor | None = None) -> None:
        attributes = {NSFontAttributeName: font}
        if color is not None:
            attributes[NSForegroundColorAttributeName] = color
        run = NSMutableAttributedString.alloc().initWithString_attributes_(text, attributes)
        # 글자 폭의 소수점을 마지막 글자 뒤에서 올림해, 다음 아이콘이 픽셀 경계에 놓이게 한다.
        width = run.size().width
        run.addAttribute_value_range_(NSKernAttributeName, math.ceil(width) - width, (run.length() - 1, 1))
        result.appendAttributedString_(run)

    for index, entry in enumerate(entries):
        if index > 0:
            append_text("  ")
        result.appendAttributedString_(_icon_attachment(entry.service))
        if entry.tag:
            append_text(f" {entry.tag}", NSColor.secondaryLabelColor())
        append_text(f" {entry.text}", _entry_color(entry))
    if not entries:
        append_text(EMPTY_TITLE, NSColor.labelColor())
    return result


def apply_menubar_display(app, entries: list[MenubarEntry], tooltip: str) -> None:
    """메인 스레드에서만 호출한다."""
    try:
        nsitem = app._nsapp.nsstatusitem
        button = nsitem.button()
    except AttributeError:
        button = None  # 아직 앱 루프 시작 전
    if button is None:
        app.title = menubar_fallback_title(entries)
        return
    try:
        nsitem.setImage_(None)
        nsitem.setTitle_("")
        button.setAttributedTitle_(build_menubar_attributed_title(entries))
        button.setToolTip_(tooltip)
        button.setAccessibilityLabel_(tooltip.replace("\n", ". "))
    except Exception:  # noqa: BLE001
        app.title = menubar_fallback_title(entries)
