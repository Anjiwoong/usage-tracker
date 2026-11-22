"""서비스 아이콘의 '보이는' 크기를 맞춘다. 메인 스레드에서만 쓴다.

원본마다 여백이 다르다(번들 Claude는 여백 없는 정사각형, Codex는 약 10% 여백과 그림자).
그대로 같은 프레임에 넣으면 Codex가 20% 작아 보이므로, 반투명 그림자를 뺀 영역을 잘라
프레임에 채우고 같은 둥근 사각형으로 다듬는다.
"""

from __future__ import annotations

from AppKit import (
    NSBezierPath,
    NSBitmapImageRep,
    NSColorSpace,
    NSCompositingOperationCopy,
    NSDeviceRGBColorSpace,
    NSGraphicsContext,
    NSImage,
    NSImageInterpolationHigh,
    NSMakeRect,
    NSZeroRect,
)

WORK_PIXELS = 512  # 여백을 재고 축소의 원본으로 쓰는 크기
SOLID_ALPHA = 128  # 이보다 옅은 픽셀(그림자)은 보이는 크기에 넣지 않는다
CORNER_RATIO = 0.275  # macOS 앱 아이콘의 둥근 사각형과 면적이 같아지는 반지름
BACKING_SCALES = (1, 2, 3)

_cache: dict[tuple[str, float], NSImage] = {}


def _canvas(pixels: int, draw) -> NSBitmapImageRep:
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
        None, pixels, pixels, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 32
    ).bitmapImageRepByRetaggingWithColorSpace_(NSColorSpace.sRGBColorSpace())
    context = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    try:
        NSGraphicsContext.setCurrentContext_(context)
        context.setImageInterpolation_(NSImageInterpolationHigh)
        draw()
        context.flushGraphics()
    finally:
        NSGraphicsContext.restoreGraphicsState()
    return rep


def solid_bounds(rep: NSBitmapImageRep) -> tuple[int, int, int, int] | None:
    """불투명한 영역 (left, top, right, bottom). 좌표 원점은 왼쪽 위."""
    width, height = rep.pixelsWide(), rep.pixelsHigh()
    data, stride = bytes(rep.bitmapData()), rep.bytesPerRow()
    solid = bytes(1 if alpha >= SOLID_ALPHA else 0 for alpha in range(256))
    left, right, top, bottom = width, 0, None, 0
    for y in range(height):
        start = y * stride
        row = data[start + 3 : start + width * 4 : 4].translate(solid)
        first = row.find(1)
        if first < 0:
            continue
        left, right = min(left, first), max(right, row.rfind(1) + 1)
        top = y if top is None else top
        bottom = y + 1
    return None if top is None else (left, top, right, bottom)


def _render(path: str, points: float) -> NSImage | None:
    source = NSImage.alloc().initWithContentsOfFile_(path)
    if source is None:
        return None
    width, height = source.size()
    if width <= 0 or height <= 0:
        return None

    fit = WORK_PIXELS / max(width, height)
    fitted = NSMakeRect(
        (WORK_PIXELS - width * fit) / 2, (WORK_PIXELS - height * fit) / 2, width * fit, height * fit
    )
    work = _canvas(
        WORK_PIXELS,
        lambda: source.drawInRect_fromRect_operation_fraction_(fitted, NSZeroRect, NSCompositingOperationCopy, 1.0),
    )
    bounds = solid_bounds(work)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    side = max(right - left, bottom - top)
    origin_x = (left + right - side) // 2
    origin_y = WORK_PIXELS - side - (top + bottom - side) // 2  # AppKit 좌표는 왼쪽 아래 원점
    flattened = NSImage.alloc().initWithSize_((WORK_PIXELS, WORK_PIXELS))
    flattened.addRepresentation_(work)
    # 여백을 먼저 잘라야 축소할 때 투명 픽셀이 가장자리에 섞여 번지지 않는다.
    cropped = _canvas(
        side,
        lambda: flattened.drawInRect_fromRect_operation_fraction_(
            NSMakeRect(-origin_x, -origin_y, WORK_PIXELS, WORK_PIXELS), NSZeroRect, NSCompositingOperationCopy, 1.0
        ),
    )
    visible = NSImage.alloc().initWithSize_((side, side))
    visible.addRepresentation_(cropped)

    image = NSImage.alloc().initWithSize_((points, points))
    for scale in BACKING_SCALES:
        pixels = round(points * scale)

        def draw() -> None:
            radius = pixels * CORNER_RATIO
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0, 0, pixels, pixels), radius, radius
            ).addClip()
            target = NSMakeRect(0, 0, pixels, pixels)
            visible.drawInRect_fromRect_operation_fraction_(target, NSZeroRect, NSCompositingOperationCopy, 1.0)

        rep = _canvas(pixels, draw)
        rep.setSize_((points, points))  # 배율별 픽셀을 그대로 써서 레티나에서 흐려지지 않는다
        image.addRepresentation_(rep)
    return image


def normalized_icon(path: str | None, points: float) -> NSImage | None:
    """읽을 수 없거나 빈 이미지면 None."""
    if not path:
        return None
    key = (path, points)
    image = _cache.get(key)
    if image is None:
        image = _render(path, points)
        if image is not None:
            _cache[key] = image
    return image
