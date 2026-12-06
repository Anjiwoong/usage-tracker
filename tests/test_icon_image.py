"""원본 여백과 관계없이 아이콘의 보이는 크기가 같은지 픽셀로 확인한다."""

import struct

import pytest

pytest.importorskip("AppKit")

from AppKit import (  # noqa: E402
    NSAttachmentAttributeName,
    NSBezierPath,
    NSBitmapImageFileTypePNG,
    NSColor,
    NSMakeRect,
    NSRectFill,
)

from tests.helpers import NOW, claude, codex  # noqa: E402
from usage_tracker import icon_image  # noqa: E402
from usage_tracker.icon_image import normalized_icon, solid_bounds  # noqa: E402
from usage_tracker.icons import BUNDLED_CLAUDE_ICON, BUNDLED_CODEX_ICON  # noqa: E402

SHAPES = {  # 512px 원본에서 불투명한 사각형 (x, y, 변), 그림자 여부
    "full_bleed": ((0, 0, 512), False),
    "padded": ((50, 50, 412), False),
    "off_center": ((20, 70, 400), False),
    "shadow": ((60, 70, 380), True),
}


def make_icon(tmp_path, shape, suffix="png"):
    (x, y, side), shadow = SHAPES[shape]

    def draw():
        if shadow:
            NSColor.colorWithSRGBRed_green_blue_alpha_(0, 0, 0, 0.2).setFill()
            NSBezierPath.fillRect_(NSMakeRect(x - 30, y - 50, side + 60, side + 80))
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.8, 0.4, 0.2, 1).setFill()
        NSRectFill(NSMakeRect(x, y, side, side))

    png = bytes(icon_image._canvas(512, draw).representationUsingType_properties_(NSBitmapImageFileTypePNG, {}))
    if suffix == "icns":
        chunk = b"ic09" + struct.pack(">I", len(png) + 8) + png
        png = b"icns" + struct.pack(">I", len(chunk) + 8) + chunk
    path = tmp_path / f"{shape}.{suffix}"
    path.write_bytes(png)
    return str(path)


def assert_fills_every_scale(image, points):
    assert tuple(image.size()) == (points, points)
    reps = sorted(image.representations(), key=lambda rep: rep.pixelsWide())
    assert [rep.pixelsWide() for rep in reps] == [points, points * 2, points * 3]
    for rep in reps:
        pixels = rep.pixelsWide()
        assert tuple(rep.size()) == (points, points)
        assert solid_bounds(rep) == (0, 0, pixels, pixels)


@pytest.mark.parametrize("points", [13, 16, 18])
@pytest.mark.parametrize("suffix", ["png", "icns"])
@pytest.mark.parametrize("shape", SHAPES)
def test_any_padding_fills_the_same_box(tmp_path, shape, suffix, points):
    assert_fills_every_scale(normalized_icon(make_icon(tmp_path, shape, suffix), points), points)


@pytest.mark.parametrize("points", [13, 16, 18])
@pytest.mark.parametrize("path", [BUNDLED_CLAUDE_ICON, BUNDLED_CODEX_ICON], ids=["claude", "codex"])
def test_bundled_icons_fill_the_same_box(path, points):
    assert_fills_every_scale(normalized_icon(str(path), points), points)


def test_corners_are_rounded_and_color_is_kept(tmp_path):
    image = normalized_icon(make_icon(tmp_path, "full_bleed"), 18)
    rep = max(image.representations(), key=lambda r: r.pixelsWide())
    data = bytes(rep.bitmapData())
    assert data[3] == 0  # 왼쪽 위 모서리는 투명
    middle = 27 * rep.bytesPerRow() + 27 * 4
    for got, expected in zip(data[middle : middle + 4], (204, 102, 51, 255)):
        assert abs(got - expected) <= 2


def test_unusable_icons_return_none(tmp_path):
    broken = tmp_path / "broken.png"
    broken.write_text("not an image")
    blank = tmp_path / "blank.png"
    rep = icon_image._canvas(16, lambda: None)
    blank.write_bytes(bytes(rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})))
    for path in (None, str(tmp_path / "missing.png"), str(broken), str(blank)):
        assert normalized_icon(path, 13) is None


def test_menubar_uses_normalized_icons_on_pixel_boundaries(monkeypatch, tmp_path):
    from usage_tracker import menubar_display
    from usage_tracker.popover import MenubarEntry

    paths = {"claude": make_icon(tmp_path, "full_bleed"), "codex": make_icon(tmp_path, "shadow")}
    monkeypatch.setattr(menubar_display, "service_icon_path", paths.get)
    size = menubar_display.ICON_SIZE
    for text in ("7%", "41%", "100%", "…", "⚠", "—", "⛔1:20", "⛔2d3h"):
        title = menubar_display.build_menubar_attributed_title(
            [MenubarEntry(service, text, None, False) for service in paths]
        )
        starts = []
        for index, char in enumerate(str(title.string())):
            if char != "￼":
                continue
            attachment, _ = title.attribute_atIndex_effectiveRange_(NSAttachmentAttributeName, index, None)
            assert tuple(attachment.bounds().size) == (size, size)
            assert_fills_every_scale(attachment.image(), int(size))
            starts.append(title.attributedSubstringFromRange_((0, index)).size().width if index else 0.0)
        assert len(starts) == 2
        assert starts[1] == pytest.approx(round(starts[1]), abs=0.01)


def test_broken_icon_falls_back_to_glyph(monkeypatch, tmp_path):
    from usage_tracker import menubar_display

    broken = tmp_path / "broken.png"
    broken.write_text("x")
    monkeypatch.setattr(menubar_display, "service_icon_path", lambda _service: str(broken))
    assert str(menubar_display._icon_attachment("claude").string()) == "◇"


def test_card_and_text_menu_use_normalized_icons(monkeypatch, tmp_path):
    from AppKit import NSImageView

    from usage_tracker import menu_style, menu_views
    from usage_tracker.models import Thresholds
    from usage_tracker.popover import MenuLine, build_service_card
    from usage_tracker.state import StateStore

    paths = {"claude": make_icon(tmp_path, "full_bleed"), "codex": make_icon(tmp_path, "padded")}
    for module in (menu_views, menu_style):
        monkeypatch.setattr(module, "service_icon_path", paths.get)
    store = StateStore()
    store.update("claude", claude())
    store.update("codex", codex())
    frames = []
    for state in (store.get("claude"), store.get("codex")):
        view = menu_views.service_card_view(build_service_card(state, NOW, Thresholds(), store.stale_after))
        icon = next(sub for sub in view.subviews() if sub.isKindOfClass_(NSImageView))
        assert_fills_every_scale(icon.image(), int(menu_views.ICON))
        frames.append(icon.frame())
        item = menu_style.menu_item_for_line(MenuLine("header", state.service, service=state.service))
        assert_fills_every_scale(item._menuitem.image(), menu_style.MENU_ICON_SIZE)
    assert frames[0] == frames[1]
