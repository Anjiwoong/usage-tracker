"""드롭다운 메뉴에 넣는 서비스 카드 뷰(NSMenuItem.setView_).

글자 막대(█▒) 대신 둥근 진행 막대, 오른쪽 정렬 퍼센트, 상태 배지, SF Symbols 아이콘을 쓴다.
색은 모두 동적 시스템 색이라 라이트/다크 모드를 따른다. 메인 스레드에서만 만든다.
"""

from __future__ import annotations

from AppKit import (
    NSAccessibilityGroupRole,
    NSAccessibilityStaticTextRole,
    NSBezierPath,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSImage,
    NSImageScaleProportionallyUpOrDown,
    NSImageView,
    NSLineBreakByTruncatingTail,
    NSMakeRect,
    NSAttributedString,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
)

from usage_tracker.icon_image import normalized_icon
from usage_tracker.icons import service_icon_path
from usage_tracker.models import StatusLevel, display_percent, display_remaining
from usage_tracker.popover import CardNote, CardRow, ServiceCard
from usage_tracker.state import ServiceStatus

CARD_WIDTH = 300.0
PAD_X = 14.0
ICON = 18.0
BAR_HEIGHT = 6.0


def level_color(level: StatusLevel | None) -> NSColor:
    if level == StatusLevel.RED:
        return NSColor.systemRedColor()
    if level == StatusLevel.YELLOW:
        return NSColor.systemOrangeColor()
    return NSColor.systemGreenColor()


class _FlippedView(NSView):
    def isFlipped(self):
        return True


class _BarView(NSView):
    """트랙 + 채움 막대. 100% 초과도 막대는 가득 차기까지만 그린다(값은 글자로 표시)."""

    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        bounds = self.bounds()
        height = bounds.size.height
        radius = height / 2
        NSColor.quaternaryLabelColor().setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, radius, radius).fill()
        fraction = min(max(getattr(self, "fraction", 0.0), 0.0), 1.0)
        if fraction <= 0:
            return
        width = max(bounds.size.width * fraction, height)  # 아주 작은 값도 점으로 보이게
        getattr(self, "fill_color", NSColor.systemGreenColor()).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, width, height), radius, radius
        ).fill()


class _BadgeView(NSView):
    """상태 배지: 옅은 색 둥근 배경 + 같은 계열 글자."""

    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        bounds = self.bounds()
        color = getattr(self, "tint", NSColor.secondaryLabelColor())
        color.colorWithAlphaComponent_(0.16).setFill()
        radius = bounds.size.height / 2
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, radius, radius).fill()
        text = getattr(self, "attributed", None)
        if text is not None:
            size = text.size()
            text.drawAtPoint_(((bounds.size.width - size.width) / 2, (bounds.size.height - size.height) / 2))


def _label(text: str, font: NSFont, color: NSColor, frame, *, right: bool = False) -> NSTextField:
    field = NSTextField.labelWithString_(text)
    field.setFont_(font)
    field.setTextColor_(color)
    field.setLineBreakMode_(NSLineBreakByTruncatingTail)
    if right:
        field.setAlignment_(NSTextAlignmentRight)
    field.setFrame_(frame)
    return field


def _wrapping_label(text: str, font: NSFont, color: NSColor, x: float, y: float, width: float) -> NSTextField:
    field = NSTextField.wrappingLabelWithString_(text)
    field.setFont_(font)
    field.setTextColor_(color)
    field.setPreferredMaxLayoutWidth_(width)
    height = field.cell().cellSizeForBounds_(NSMakeRect(0, 0, width, 10_000)).height
    field.setFrame_(NSMakeRect(x, y, width, height))
    return field


def _decorative(view: NSImageView) -> None:
    """장식 이미지는 접근성 트리에서 뺀다(실제 요소는 뷰가 아니라 셀)."""
    view.setAccessibilityElement_(False)
    view.cell().setAccessibilityElement_(False)


def _symbol(name: str, tint: NSColor, frame) -> NSImageView | None:
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    view = NSImageView.imageViewWithImage_(image)
    _decorative(view)
    view.setContentTintColor_(tint)
    view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
    view.setFrame_(frame)
    return view


def _mono(size: float, weight) -> NSFont:
    return NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight)


BADGE_COLORS = {
    ServiceStatus.LOADING: lambda: NSColor.secondaryLabelColor(),
    ServiceStatus.STALE: lambda: NSColor.secondaryLabelColor(),
    ServiceStatus.ERROR: lambda: NSColor.systemOrangeColor(),
    ServiceStatus.FAILED: lambda: NSColor.systemRedColor(),
}


def _add_header(root: NSView, card: ServiceCard, y: float, width: float) -> float:
    x = PAD_X
    image = normalized_icon(service_icon_path(card.service), ICON)
    if image is not None:
        icon = NSImageView.imageViewWithImage_(image)
        icon.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        icon.setFrame_(NSMakeRect(x, y - 1, ICON, ICON))  # 이름 글자의 세로 중심
        _decorative(icon)
        root.addSubview_(icon)
        x += ICON + 7

    name_font = NSFont.systemFontOfSize_weight_(13.5, NSFontWeightSemibold)
    name = _label(card.name, name_font, NSColor.labelColor(), NSMakeRect(x, y, 200, ICON))
    name_width = name.fittingSize().width  # 텍스트 필드 여백까지 포함한 실제 폭
    name.setFrame_(NSMakeRect(x, y, name_width, ICON))
    root.addSubview_(name)
    x += name_width + 4
    plan_end = width - PAD_X
    if card.badge:
        tint = BADGE_COLORS.get(card.status, lambda: NSColor.secondaryLabelColor())()
        attributed = NSAttributedString.alloc().initWithString_attributes_(
            card.badge,
            {
                NSFontAttributeName: NSFont.systemFontOfSize_weight_(10.5, NSFontWeightMedium),
                NSForegroundColorAttributeName: tint,
            },
        )
        badge_width = attributed.size().width + 14
        badge = _BadgeView.alloc().initWithFrame_(NSMakeRect(width - PAD_X - badge_width, y + 1, badge_width, 16))
        badge.tint = tint
        badge.attributed = attributed
        badge.setAccessibilityElement_(True)
        badge.setAccessibilityRole_(NSAccessibilityStaticTextRole)
        badge.setAccessibilityLabel_(card.badge)
        badge.setAccessibilityValue_(card.badge)
        root.addSubview_(badge)
        plan_end = badge.frame().origin.x - 6
    if card.plan:
        plan_font = NSFont.systemFontOfSize_weight_(12, NSFontWeightRegular)
        plan_frame = NSMakeRect(x, y + 1, max(plan_end - x, 0), ICON - 1)
        root.addSubview_(_label(card.plan, plan_font, NSColor.secondaryLabelColor(), plan_frame))
    y += ICON + 10
    if card.account:
        y -= 6
        icon = _symbol("person.crop.circle", NSColor.tertiaryLabelColor(), NSMakeRect(PAD_X + 2, y + 1, 12, 12))
        if icon is not None:
            root.addSubview_(icon)
        text_x = PAD_X + 19
        root.addSubview_(
            _label(card.account, NSFont.systemFontOfSize_(11), NSColor.secondaryLabelColor(),
                   NSMakeRect(text_x, y, width - text_x - PAD_X, 14))
        )
        y += 14 + 8
    return y


def _add_row(root: NSView, row: CardRow, y: float, width: float, dimmed: bool) -> float:
    inner = width - PAD_X * 2
    label_font = NSFont.systemFontOfSize_weight_(12, NSFontWeightMedium)
    secondary = NSColor.secondaryLabelColor()
    root.addSubview_(_label(row.label, label_font, secondary, NSMakeRect(PAD_X, y, 120, 16)))

    if row.kind != "value":
        root.addSubview_(
            _label(row.detail, NSFont.systemFontOfSize_(12), NSColor.tertiaryLabelColor(),
                   NSMakeRect(PAD_X + 60, y, inner - 60, 16), right=True)
        )
        return y + 16 + 10

    if dimmed:
        value_color = secondary
    elif row.level in (StatusLevel.YELLOW, StatusLevel.RED):
        value_color = level_color(row.level)
    else:
        value_color = NSColor.labelColor()
    root.addSubview_(
        _label(f"{display_percent(row.percent)}% 사용", _mono(13, NSFontWeightSemibold), value_color,
               NSMakeRect(PAD_X + 60, y - 1, inner - 60, 17), right=True)
    )
    y += 19

    bar = _BarView.alloc().initWithFrame_(NSMakeRect(PAD_X, y, inner, BAR_HEIGHT))
    bar.fraction = (row.percent or 0) / 100
    bar.fill_color = secondary if dimmed else level_color(row.level)
    root.addSubview_(bar)
    y += BAR_HEIGHT + 5

    small = NSFont.systemFontOfSize_(11)
    remaining = f"{display_remaining(row.percent)}% 남음" if row.percent is not None else ""
    root.addSubview_(_label(row.detail, small, secondary, NSMakeRect(PAD_X, y, inner - 64, 14)))
    root.addSubview_(_label(remaining, _mono(11, NSFontWeightRegular), secondary,
                            NSMakeRect(width - PAD_X - 64, y, 64, 14), right=True))
    return y + 14 + 12


NOTE_STYLE = {
    "alert": ("exclamationmark.triangle.fill", None),
    "error": ("exclamationmark.circle.fill", "red"),
    "info": ("clock", "secondary"),
}


def _note_tint(note: CardNote) -> NSColor:
    if note.kind == "alert":
        return level_color(note.level)
    if note.kind == "error":
        return NSColor.systemRedColor()
    return NSColor.secondaryLabelColor()


def _add_note(root: NSView, note: CardNote, y: float, width: float) -> float:
    tint = _note_tint(note)
    symbol = NOTE_STYLE.get(note.kind, NOTE_STYLE["info"])[0]
    if note.kind == "alert" and note.level == StatusLevel.RED:
        symbol = "xmark.octagon.fill"
    icon = _symbol(symbol, tint, NSMakeRect(PAD_X, y + 1, 13, 13))
    if icon is not None:
        root.addSubview_(icon)
    weight = NSFontWeightMedium if note.kind == "alert" else NSFontWeightRegular
    color = tint if note.kind == "alert" else NSColor.secondaryLabelColor()
    if note.kind == "error":
        color = NSColor.labelColor()
    text_x = PAD_X + 19
    field = _wrapping_label(note.text, NSFont.systemFontOfSize_weight_(11.5, weight), color, text_x, y, width - text_x - PAD_X)
    root.addSubview_(field)
    return y + max(field.frame().size.height, 15) + 5


def service_card_view(card: ServiceCard, width: float = CARD_WIDTH) -> NSView:
    root = _FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    y = 8.0
    y = _add_header(root, card, y, width)
    for row in card.rows:
        y = _add_row(root, row, y, width, card.dimmed)
    if card.notes:
        for note in card.notes:
            y = _add_note(root, note, y, width)
        y += 3
    if not card.rows and not card.notes:
        y += 2
    root.setFrameSize_((width, y + 2))
    root.setAccessibilityElement_(True)  # 없으면 트리에서 빠져 요약이 읽히지 않는다
    root.setAccessibilityRole_(NSAccessibilityGroupRole)
    root.setAccessibilityLabel_(_accessibility_text(card))
    return root


def footer_view(text: str, width: float = CARD_WIDTH) -> NSView:
    root = _FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 22))
    root.addSubview_(
        _label(text, NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
               NSMakeRect(PAD_X, 4, width - PAD_X * 2, 14))
    )
    root.setAccessibilityLabel_(text)
    return root


def _accessibility_text(card: ServiceCard) -> str:
    parts = [card.name + (f" {card.plan}" if card.plan else "")]
    if card.account:
        parts.append(f"계정 {card.account}")
    if card.badge:
        parts.append(card.badge)
    for row in card.rows:
        if row.kind == "value":
            used, left = display_percent(row.percent), display_remaining(row.percent)
            parts.append(f"{row.label} {used}% 사용, {left}% 남음, {row.detail}")
        else:
            parts.append(f"{row.label} {row.detail}")
    parts.extend(note.text for note in card.notes)
    return ". ".join(parts)



def note_view(note: CardNote, width: float = CARD_WIDTH) -> NSView:
    root = _FlippedView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    y = _add_note(root, note, 4.0, width)
    root.setFrameSize_((width, y + 2))
    root.setAccessibilityLabel_(note.text)
    return root


def symbol_image(name: str):
    """메뉴 항목 아이콘용 SF Symbol(템플릿 이미지라 메뉴 강조색을 따른다)."""
    return NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
