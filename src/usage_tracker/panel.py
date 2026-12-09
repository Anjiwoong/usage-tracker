"""메뉴바 아이콘을 누르면 뜨는 팝오버 패널.

기본 메뉴 대신 떠 있는 패널에 서비스 카드를 그린다.
- 머리줄: 마지막 확인 시각, 새로고침(조회 중엔 스피너), 더보기(알림 테스트·설정 안내·종료)
- 카드: 5시간·주간을 나란히 큰 숫자로, 로그인 계정 줄, 메뉴바 표시 핀 버튼
- 효과: 팝오버의 흐린 배경, 열 때 막대가 차오르는 애니메이션, 마우스를 올리면 강조
문구·판단은 popover.build_service_card와 같은 규칙을 쓴다. 메인 스레드에서만 만든다.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from typing import Callable

import objc
from AppKit import (
    NSAccessibilityGroupRole,
    NSApp,
    NSAttributedString,
    NSBezierPath,
    NSButton,
    NSColor,
    NSControlSizeSmall,
    NSFont,
    NSFontWeightBold,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSImage,
    NSImageScaleNone,
    NSImageScaleProportionallyUpOrDown,
    NSImageSymbolConfiguration,
    NSImageView,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSMinYEdge,
    NSPopover,
    NSPopoverBehaviorTransient,
    NSProgressIndicator,
    NSProgressIndicatorStyleSpinning,
    NSTimer,
    NSTrackingActiveAlways,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
    NSView,
    NSViewController,
)
from Foundation import NSObject

from usage_tracker.icon_image import normalized_icon
from usage_tracker.icons import service_icon_path
from usage_tracker.menu_views import (
    BADGE_COLORS,
    _accessibility_text,
    _add_note,
    _BadgeView,
    _decorative,
    _label,
    _mono,
    level_color,
)
from usage_tracker.models import StatusLevel, display_percent
from usage_tracker.panel_payload import split_reset_detail
from usage_tracker.popover import CardNote, CardRow, ServiceCard

PANEL_WIDTH = 340.0
OUTER = 10.0  # 패널 가장자리 ↔ 카드
INNER = 12.0  # 카드 안쪽 여백
CARD_GAP = 8.0
BAR_HEIGHT = 5.0
BAR_ANIMATION_SECONDS = 0.55


@dataclass(frozen=True)
class PanelCard:
    card: ServiceCard
    menubar_on: bool
    can_toggle: bool  # 마지막 하나는 끌 수 없다


@dataclass(frozen=True)
class PanelData:
    subtitle: str
    refreshing: bool
    cards: tuple[PanelCard, ...]
    notes: tuple[CardNote, ...] = ()
    broken: tuple[str, ...] = ()  # 카드를 그리지 못한 서비스 이름


@dataclass
class PanelActions:
    refresh: Callable[[], None]
    toggle_menubar: Callable[[str], None]
    more_items: Callable[[], list[tuple[str, Callable[[], None] | None, str]]]  # (제목, 동작, 단축키)
    targets: list = field(default_factory=list)  # ObjC 타깃은 약한 참조라 여기서 붙잡아 둔다


# ---------------------------------------------------------------- 공통 부품


class _Target(NSObject):
    """버튼·메뉴 항목의 action → 파이썬 함수."""

    def initWithCallback_(self, callback):
        self = objc.super(_Target, self).init()
        if self is None:
            return None
        self.callback = callback
        return self

    def perform_(self, _sender):
        try:
            self.callback()
        except Exception as exc:  # noqa: BLE001 — 버튼 하나의 실패가 앱을 멈추지 않게
            print(f"[usage-tracker] 패널 동작 실패: {exc!r}", file=sys.stderr)


def _target(actions: PanelActions, callback: Callable[[], None]) -> _Target:
    target = _Target.alloc().initWithCallback_(callback)
    actions.targets.append(target)
    return target


class _Flipped(NSView):
    def isFlipped(self):
        return True


def _symbol(name: str, size: float, weight=NSFontWeightRegular) -> NSImage | None:
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, weight)
    return image.imageWithSymbolConfiguration_(config) or image


class _HoverButton(NSButton):
    """테두리 없는 버튼. 마우스를 올리면 둥근 배경이 옅게 깔린다."""

    def isFlipped(self):
        return True

    def updateTrackingAreas(self):
        objc.super(_HoverButton, self).updateTrackingAreas()
        if not getattr(self, "_tracking", None):
            options = NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect
            self._tracking = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(), options, self, None
            )
            self.addTrackingArea_(self._tracking)

    def mouseEntered_(self, _event):
        self.hovering = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, _event):
        self.hovering = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        if getattr(self, "hovering", False) and self.isEnabled():
            color = getattr(self, "hover_color", None) or NSColor.labelColor().colorWithAlphaComponent_(0.09)
            color.setFill()
            radius = getattr(self, "radius", 6.0)
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), radius, radius).fill()
        objc.super(_HoverButton, self).drawRect_(rect)


def _icon_button(
    actions: PanelActions, symbol: str, frame, callback, *, tip: str, tint: NSColor | None = None, size: float = 13
) -> _HoverButton:
    button = _HoverButton.alloc().initWithFrame_(frame)
    button.setBordered_(False)
    button.setTitle_("")
    image = _symbol(symbol, size, NSFontWeightMedium)
    if image is not None:
        button.setImage_(image)
    button.setImageScaling_(NSImageScaleNone)  # 심볼은 지정한 크기 그대로(버튼 크기로 늘리지 않음)
    button.setContentTintColor_(tint or NSColor.secondaryLabelColor())
    button.setToolTip_(tip)
    button.setAccessibilityLabel_(tip)
    button.setTarget_(_target(actions, callback))
    button.setAction_("perform:")
    return button


def _text_button(actions: PanelActions, title: str, frame, callback, *, tip: str) -> _HoverButton:
    button = _HoverButton.alloc().initWithFrame_(frame)
    button.setBordered_(False)
    button.setTitle_(title)
    button.setFont_(NSFont.systemFontOfSize_weight_(11, NSFontWeightMedium))
    button.setContentTintColor_(NSColor.controlAccentColor())
    button.hover_color = NSColor.controlAccentColor().colorWithAlphaComponent_(0.14)
    button.radius = 10.0
    button.setToolTip_(tip)
    button.setAccessibilityLabel_(tip)
    button.setTarget_(_target(actions, callback))
    button.setAction_("perform:")
    return button


# ---------------------------------------------------------------- 막대(열 때 차오름)


class _AnimatedBar(NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        bounds = self.bounds()
        height = bounds.size.height
        radius = height / 2
        NSColor.quaternaryLabelColor().setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(bounds, radius, radius).fill()
        fraction = min(max(getattr(self, "shown", 0.0), 0.0), 1.0)
        if fraction <= 0:
            return
        width = max(bounds.size.width * fraction, height)
        getattr(self, "fill_color", NSColor.systemGreenColor()).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(0, 0, width, height), radius, radius).fill()


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def animate_bars(bars: list[_AnimatedBar], duration: float = BAR_ANIMATION_SECONDS) -> None:
    """0에서 목표 비율까지 차오르게 한다. 타이머를 못 만들면 바로 최종 값으로 그린다."""
    if not bars:
        return
    for bar in bars:
        bar.shown = 0.0
    start = time.monotonic()

    def tick(timer) -> None:
        t = min((time.monotonic() - start) / duration, 1.0)
        eased = _ease_out(t)
        for bar in bars:
            bar.shown = bar.fraction * eased
            bar.setNeedsDisplay_(True)
        if t >= 1.0:
            timer.invalidate()

    try:
        NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1 / 60, True, tick)
    except Exception:  # noqa: BLE001
        for bar in bars:
            bar.shown = bar.fraction
            bar.setNeedsDisplay_(True)


# ---------------------------------------------------------------- 카드


class _CardBackground(_Flipped):
    """카드 배경: 옅은 면 + 마우스를 올리면 조금 진해진다. 위험 수준이면 테두리에 색을 넣는다."""

    def updateTrackingAreas(self):
        objc.super(_CardBackground, self).updateTrackingAreas()
        if not getattr(self, "_tracking", None):
            options = NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect
            self._tracking = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(), options, self, None
            )
            self.addTrackingArea_(self._tracking)

    def mouseEntered_(self, _event):
        self.hovering = True
        self.setNeedsDisplay_(True)

    def mouseExited_(self, _event):
        self.hovering = False
        self.setNeedsDisplay_(True)

    def drawRect_(self, _rect):
        alpha = 0.085 if getattr(self, "hovering", False) else 0.055
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 10, 10)
        NSColor.labelColor().colorWithAlphaComponent_(alpha).setFill()
        path.fill()
        accent = getattr(self, "accent", None)
        if accent is not None:
            inset = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0.5, 0.5, self.bounds().size.width - 1, self.bounds().size.height - 1), 9.5, 9.5
            )
            accent.colorWithAlphaComponent_(0.55).setStroke()
            inset.setLineWidth_(1.0)
            inset.stroke()


def _worst_level(card: ServiceCard) -> StatusLevel | None:
    levels = [row.level for row in card.rows if row.kind == "value" and row.level is not None]
    for level in (StatusLevel.RED, StatusLevel.YELLOW):
        if level in levels:
            return level
    return None


def _add_card_header(root: NSView, item: PanelCard, actions: PanelActions, y: float, width: float) -> float:
    card = item.card
    x = INNER
    icon_size = 20.0
    image = normalized_icon(service_icon_path(card.service), icon_size)
    if image is not None:
        icon = NSImageView.imageViewWithImage_(image)
        icon.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        icon.setFrame_(NSMakeRect(x, y, icon_size, icon_size))
        _decorative(icon)
        root.addSubview_(icon)
        x += icon_size + 8

    name = _label(card.name, NSFont.systemFontOfSize_weight_(14, NSFontWeightSemibold), NSColor.labelColor(),
                  NSMakeRect(x, y + 1, 200, 18))
    name_width = name.fittingSize().width
    name.setFrame_(NSMakeRect(x, y + 1, name_width, 18))
    root.addSubview_(name)
    x += name_width + 6

    right = width - INNER
    pin_size = 22.0
    if item.can_toggle or item.menubar_on:
        on = item.menubar_on
        tip = "메뉴바에서 숨기기" if on else "메뉴바에 표시"
        if on and not item.can_toggle:
            tip = "메뉴바에 하나는 남아 있어야 해요"
        pin = _icon_button(
            actions,
            "pin.fill" if on else "pin",
            NSMakeRect(right - pin_size + 4, y - 1, pin_size, pin_size),
            lambda service=card.service: actions.toggle_menubar(service),
            tip=tip,
            tint=NSColor.controlAccentColor() if on else NSColor.tertiaryLabelColor(),
            size=11.5,
        )
        pin.setEnabled_(item.can_toggle)
        root.addSubview_(pin)
        right -= pin_size + 2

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
        badge = _BadgeView.alloc().initWithFrame_(NSMakeRect(right - badge_width, y + 2, badge_width, 16))
        badge.tint = tint
        badge.attributed = attributed
        badge.setAccessibilityLabel_(card.badge)
        root.addSubview_(badge)
        right -= badge_width + 6

    if card.plan:
        plan_font = NSFont.systemFontOfSize_weight_(10.5, NSFontWeightMedium)
        plan = _label(card.plan, plan_font, NSColor.secondaryLabelColor(), NSMakeRect(0, 0, 100, 14))
        plan_width = min(plan.fittingSize().width + 12, max(right - x, 0))
        if plan_width > 20:
            pill = _BadgeView.alloc().initWithFrame_(NSMakeRect(x, y + 2, plan_width, 16))
            pill.tint = NSColor.secondaryLabelColor()
            pill.attributed = NSAttributedString.alloc().initWithString_attributes_(
                card.plan, {NSFontAttributeName: plan_font, NSForegroundColorAttributeName: NSColor.labelColor()}
            )
            root.addSubview_(pill)
    return y + 22 + 6


def _add_account_row(root: NSView, item: PanelCard, actions: PanelActions, y: float, width: float) -> float:
    card = item.card
    if not card.account:
        return y
    icon = NSImageView.imageViewWithImage_(_symbol("person.crop.circle", 11) or NSImage.alloc().init())
    _decorative(icon)
    icon.setContentTintColor_(NSColor.tertiaryLabelColor())
    icon.setFrame_(NSMakeRect(INNER + 1, y + 1, 14, 14))
    root.addSubview_(icon)
    root.addSubview_(
        _label(card.account, NSFont.systemFontOfSize_(11.5), NSColor.secondaryLabelColor(),
               NSMakeRect(INNER + 19, y, width - INNER * 2 - 19, 16))
    )
    return y + 16 + 10


def _add_window_column(root: NSView, row: CardRow, x: float, y: float, column: float, dimmed: bool,
                       bars: list[_AnimatedBar]) -> float:
    secondary = NSColor.secondaryLabelColor()
    root.addSubview_(_label(row.label, NSFont.systemFontOfSize_weight_(11, NSFontWeightMedium), secondary,
                            NSMakeRect(x, y, column, 14)))
    relative, absolute = split_reset_detail(row.detail) if row.kind == "value" else (row.detail, "")
    if absolute:
        corner = _label(absolute, _mono(10.5, NSFontWeightRegular), NSColor.tertiaryLabelColor(),
                        NSMakeRect(x + 34, y, column - 34, 14), right=True)
        corner.setToolTip_(f"리셋 시각 {absolute}")
        root.addSubview_(corner)
    y += 15
    if row.kind == "value":
        if dimmed:
            color = secondary
        elif row.level in (StatusLevel.YELLOW, StatusLevel.RED):
            color = level_color(row.level)
        else:
            color = NSColor.labelColor()
        big = _label(f"{display_percent(row.percent)}%", _mono(24, NSFontWeightBold), color,
                     NSMakeRect(x - 1, y, column, 30))
        root.addSubview_(big)
        y += 32
        bar = _AnimatedBar.alloc().initWithFrame_(NSMakeRect(x, y, column, BAR_HEIGHT))
        bar.fraction = min(max((row.percent or 0) / 100, 0.0), 1.0)
        bar.shown = bar.fraction
        bar.fill_color = secondary if dimmed else level_color(row.level)
        root.addSubview_(bar)
        bars.append(bar)
        y += BAR_HEIGHT + 6
    else:
        root.addSubview_(_label("—", _mono(24, NSFontWeightBold), NSColor.tertiaryLabelColor(),
                                NSMakeRect(x - 1, y, column, 30)))
        y += 32 + BAR_HEIGHT + 6
    color = secondary if row.kind == "value" else NSColor.tertiaryLabelColor()
    root.addSubview_(_label(relative or "", NSFont.systemFontOfSize_(10.5), color, NSMakeRect(x, y, column, 14)))
    return y + 14


def card_view(item: PanelCard, actions: PanelActions, bars: list[_AnimatedBar], width: float) -> NSView:
    card = item.card
    root = _CardBackground.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    level = _worst_level(card)
    root.accent = level_color(level) if level == StatusLevel.RED and not card.dimmed else None
    y = INNER
    y = _add_card_header(root, item, actions, y, width)
    y = _add_account_row(root, item, actions, y, width)
    if card.rows:
        gap = 18.0
        column = (width - INNER * 2 - gap) / 2
        bottom = y
        for index, row in enumerate(card.rows[:2]):
            x = INNER + index * (column + gap)
            bottom = max(bottom, _add_window_column(root, row, x, y, column, card.dimmed, bars))
        y = bottom + 10
    for note in card.notes:
        y = _note(root, note, y, width)
    root.setFrameSize_((width, y + INNER - 6))
    root.setAccessibilityElement_(True)
    root.setAccessibilityRole_(NSAccessibilityGroupRole)
    root.setAccessibilityLabel_(_accessibility_text(card))
    return root


def _note(root: NSView, note: CardNote, y: float, width: float, left: float = INNER) -> float:
    """menu_views의 알림 줄을 left(아이콘 시작 위치)에 맞춰 그린다."""
    x = left - 14  # _add_note는 14pt 안쪽에서 시작한다
    holder = _Flipped.alloc().initWithFrame_(NSMakeRect(x, y, width - x * 2, 10))
    end = _add_note(holder, note, 0, width - x * 2)
    holder.setFrameSize_((width - x * 2, end))
    root.addSubview_(holder)
    return y + end + 2


# ---------------------------------------------------------------- 패널 전체


class _PanelRoot(_Flipped):
    """⌘R 새로고침 · ⌘Q 종료 · ⌘, 설정 안내 단축키를 받는다."""

    def performKeyEquivalent_(self, event):
        keys = getattr(self, "shortcuts", {})
        chars = (event.charactersIgnoringModifiers() or "").lower()
        callback = keys.get(chars)
        if callback is not None:
            callback()
            return True
        return objc.super(_PanelRoot, self).performKeyEquivalent_(event)


def _show_more_menu(actions: PanelActions, button: NSButton) -> None:
    menu = NSMenu.alloc().init()
    menu.setAutoenablesItems_(False)
    for title, callback, key in actions.more_items():
        if title == "-":
            menu.addItem_(NSMenuItem.separatorItem())
            continue
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "perform:" if callback else None, key)
        if callback is not None:
            item.setTarget_(_target(actions, callback))
        item.setEnabled_(callback is not None)
        menu.addItem_(item)
    menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, button.bounds().size.height + 4), button)


def _add_header(root: NSView, data: PanelData, actions: PanelActions, width: float) -> float:
    y = 12.0
    root.addSubview_(_label("사용량", NSFont.systemFontOfSize_weight_(15, NSFontWeightBold), NSColor.labelColor(),
                            NSMakeRect(OUTER + 4, y, 160, 20)))
    root.addSubview_(_label(data.subtitle, NSFont.systemFontOfSize_(10.5), NSColor.secondaryLabelColor(),
                            NSMakeRect(OUTER + 4, y + 20, width - 120, 14)))
    size = 26.0
    x = width - OUTER - size
    more = _icon_button(actions, "ellipsis.circle", NSMakeRect(x, y + 3, size, size), lambda: None, tip="더보기")
    more.target().callback = lambda: _show_more_menu(actions, more)
    root.addSubview_(more)
    x -= size + 2
    if data.refreshing:
        spinner = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(x + 5, y + 8, 16, 16))
        spinner.setStyle_(NSProgressIndicatorStyleSpinning)
        spinner.setControlSize_(NSControlSizeSmall)
        spinner.startAnimation_(None)
        spinner.setToolTip_("새로고침 중…")
        root.addSubview_(spinner)
    else:
        root.addSubview_(
            _icon_button(actions, "arrow.clockwise", NSMakeRect(x, y + 3, size, size), actions.refresh,
                         tip="지금 새로고침 (⌘R)")
        )
    return y + 20 + 14 + 12


def build_panel_view(data: PanelData, actions: PanelActions, *, width: float = PANEL_WIDTH):
    """(패널 뷰, 막대 목록). 막대는 열 때 animate_bars로 차오르게 한다."""
    root = _PanelRoot.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
    root.shortcuts = {"r": actions.refresh}
    for title, callback, key in actions.more_items():
        if callback is not None and key:
            root.shortcuts[key] = callback
    bars: list[_AnimatedBar] = []
    y = _add_header(root, data, actions, width)
    inner_width = width - OUTER * 2
    for item in data.cards:
        view = card_view(item, actions, bars, inner_width)
        view.setFrameOrigin_((OUTER, y))
        root.addSubview_(view)
        y += view.frame().size.height + CARD_GAP
    for name in data.broken:
        y = _note(root, CardNote("error", f"{name}: 표시 오류"), y, width, OUTER + INNER)
    for note in data.notes:
        y = _note(root, note, y + 2, width, OUTER + INNER)
    root.setFrameSize_((width, y + OUTER - CARD_GAP + 4))
    root.setAccessibilityRole_(NSAccessibilityGroupRole)
    root.setAccessibilityLabel_("사용량 패널")
    return root, bars


# ---------------------------------------------------------------- 팝오버


class _PopoverDelegate(NSObject):
    def initWithController_(self, controller):
        self = objc.super(_PopoverDelegate, self).init()
        if self is None:
            return None
        self.controller = controller
        return self

    def popoverDidClose_(self, _notification):
        self.controller._did_close()


class PanelController:
    """상태바 버튼 왼쪽 클릭 → 패널, 오른쪽 클릭(또는 ⌃클릭) → 기존 메뉴.

    native(SwiftUI 패널)가 있으면 그것을 쓰고, 없거나 실패하면 PyObjC로 그린 패널을 쓴다.
    """

    def __init__(
        self,
        build: Callable[[], tuple[PanelData, PanelActions]],
        fallback_menu: Callable[[], NSMenu],
        *,
        native=None,
        native_payload: Callable[[], dict] | None = None,
    ):
        self._build = build
        self._fallback_menu = fallback_menu
        self._native = native if native_payload is not None else None
        self._native_payload = native_payload
        self._popover = NSPopover.alloc().init()
        self._popover.setBehavior_(NSPopoverBehaviorTransient)
        self._popover.setAnimates_(True)
        self._controller = NSViewController.alloc().init()
        if self._native is not None:
            # SwiftUI가 내용 크기(preferredContentSize)를 알려 주면 팝오버가 따라 커진다.
            self._popover.setContentViewController_(self._native.view_controller())
        else:
            self._popover.setContentViewController_(self._controller)
        self._delegate = _PopoverDelegate.alloc().initWithController_(self)
        self._popover.setDelegate_(self._delegate)
        self._actions: PanelActions | None = None
        self._button = None
        self._click = _Target.alloc().initWithCallback_(self.clicked)
        self._outside_monitor = None

    @property
    def native_active(self) -> bool:
        return self._native is not None

    @property
    def shown(self) -> bool:
        return bool(self._popover.isShown())

    def attach(self, status_item) -> None:
        from AppKit import NSEventMaskLeftMouseUp, NSEventMaskRightMouseUp

        button = status_item.button()
        status_item.setMenu_(None)
        button.setTarget_(self._click)
        button.setAction_("perform:")
        button.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)
        self._button = button

    def clicked(self) -> None:
        from AppKit import NSEventModifierFlagControl, NSEventTypeRightMouseUp

        event = NSApp().currentEvent() if NSApp() is not None else None
        secondary = event is not None and (
            event.type() == NSEventTypeRightMouseUp or event.modifierFlags() & NSEventModifierFlagControl
        )
        if secondary:
            self.close()
            menu = self._fallback_menu()
            menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, self._button.bounds().size.height + 5),
                                                            self._button)
            return
        self.toggle()

    def toggle(self) -> None:
        if self.shown:
            self.close()
        else:
            self.show()

    def show(self) -> None:
        if self._button is None:
            return
        bars = self._update_content()
        if self._native is not None:
            self._native.will_show()
        NSApp().activateIgnoringOtherApps_(True)
        self._popover.showRelativeToRect_ofView_preferredEdge_(self._button.bounds(), self._button, NSMinYEdge)
        self._button.highlight_(True)
        self._watch_outside_clicks()
        animate_bars(bars)

    def _watch_outside_clicks(self) -> None:
        """다른 앱·다른 메뉴바 아이콘을 누르면 닫는다.

        메뉴바 전용(accessory) 앱은 다른 메뉴바 아이콘을 눌러도 비활성화되지 않아서
        Transient 팝오버가 그대로 남는 경우가 있다. 전역 마우스 모니터는 우리 앱 밖에서
        일어난 클릭만 받으므로 패널 안·자기 아이콘 클릭에는 반응하지 않는다.
        """
        if self._outside_monitor is not None:
            return
        from AppKit import NSEvent, NSEventMaskLeftMouseDown, NSEventMaskOtherMouseDown, NSEventMaskRightMouseDown

        mask = NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown | NSEventMaskOtherMouseDown
        self._outside_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            mask, lambda _event: self.close()
        )

    def _stop_watching_outside_clicks(self) -> None:
        if self._outside_monitor is None:
            return
        from AppKit import NSEvent

        NSEvent.removeMonitor_(self._outside_monitor)
        self._outside_monitor = None

    def close(self) -> None:
        if self.shown:
            self._popover.performClose_(None)

    def refresh(self) -> None:
        """패널이 열려 있으면 내용만 바꾼다(막대 애니메이션은 열 때만)."""
        if self.shown:
            self._update_content()

    def _update_content(self) -> list[_AnimatedBar]:
        if self._native is not None:
            try:
                if self._native.update(self._native_payload()):
                    return []
            except Exception as exc:  # noqa: BLE001
                print(f"[usage-tracker] SwiftUI 패널 갱신 실패: {exc!r}", file=sys.stderr)
            print("[usage-tracker] SwiftUI 패널을 끄고 기본 패널로 전환", file=sys.stderr)
            self._native = None
            self._popover.setContentViewController_(self._controller)
        data, actions = self._build()
        view, bars = build_panel_view(data, actions)
        self._actions = actions  # 이전 타깃은 새 뷰가 붙은 뒤 놓는다
        self._controller.setView_(view)
        self._popover.setContentSize_(view.frame().size)
        return bars

    def _did_close(self) -> None:
        self._stop_watching_outside_clicks()
        if self._button is not None:
            self._button.highlight_(False)
        if self._native is not None:
            try:
                self._native.did_close()
            except Exception:  # noqa: BLE001
                pass
