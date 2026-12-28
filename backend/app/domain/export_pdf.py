"""NMR-354 SIMPLE-cf signed snapshot PDF. One letter page. Presentation only."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import Color, HexColor
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.pdfgen.pathobject import PDFPathObject

from app.domain.export_layout import (
    SAFETY_FLOOR,
    ZERO,
    ExportPresentation,
    axis_date,
    money,
    presentation,
)

PAPER = HexColor("#F7F3EA")
INK = HexColor("#00092B")
YELLOW = HexColor("#FCEA07")
TEAL = HexColor("#0AA8A8")
CORAL = HexColor("#E04A32")
MUTED = HexColor("#6B7385")
CARD = HexColor("#EDE8DC")
HAIRLINE = Color(0, 9 / 255, 43 / 255, alpha=0.08)
TEAL_WASH = Color(10 / 255, 168 / 255, 168 / 255, alpha=0.38)
PINK_WASH = Color(253 / 255, 47 / 255, 128 / 255, alpha=0.22)

SYSTEM_FONTS = Path("/usr/share/fonts/truetype/macos")
ASSET_FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _font_path(*names: str) -> Path:
    for name in names:
        for folder in (ASSET_FONTS, SYSTEM_FONTS):
            candidate = folder / name
            if candidate.is_file():
                return candidate
    return ASSET_FONTS / names[0]


INTER_REGULAR = _font_path("Inter-Regular.ttf")
INTER_MEDIUM = _font_path("Inter-Medium.ttf")
INTER_BOLD = _font_path("Inter-Bold.ttf")
NEWSREADER = _font_path("Newsreader-SemiBold.ttf")

_FONTS_READY = False
FONT_UI = "Helvetica"
FONT_UI_MED = "Helvetica"
FONT_UI_BOLD = "Helvetica-Bold"
FONT_DISPLAY = "Times-Bold"


def _register_fonts() -> None:
    global _FONTS_READY, FONT_UI, FONT_UI_MED, FONT_UI_BOLD, FONT_DISPLAY
    if _FONTS_READY:
        return
    if INTER_REGULAR.is_file() and INTER_BOLD.is_file():
        pdfmetrics.registerFont(TTFont("Inter", str(INTER_REGULAR)))
        pdfmetrics.registerFont(TTFont("Inter-Bold", str(INTER_BOLD)))
        FONT_UI = "Inter"
        FONT_UI_BOLD = "Inter-Bold"
        if INTER_MEDIUM.is_file():
            pdfmetrics.registerFont(TTFont("Inter-Medium", str(INTER_MEDIUM)))
            FONT_UI_MED = "Inter-Medium"
        else:
            FONT_UI_MED = "Inter"
    if NEWSREADER.is_file():
        pdfmetrics.registerFont(TTFont("Newsreader", str(NEWSREADER)))
        FONT_DISPLAY = "Newsreader"
    _FONTS_READY = True


def _round_rect(page: canvas.Canvas, x: float, y: float, w: float, h: float, radius: float, fill: HexColor) -> None:
    page.setFillColor(fill)
    page.roundRect(x, y, w, h, radius, fill=1, stroke=0)


def _accent_bar(page: canvas.Canvas, x: float, y: float, h: float, color: HexColor) -> None:
    page.setFillColor(color)
    page.rect(x, y, 4, h, fill=1, stroke=0)


def _text(page: canvas.Canvas, text: str, x: float, y: float, *, font: str, size: float, color: HexColor, align: str = "left") -> None:
    page.setFont(font, size)
    page.setFillColor(color)
    if align == "right":
        page.drawRightString(x, y, text)
    elif align == "center":
        page.drawCentredString(x, y, text)
    else:
        page.drawString(x, y, text)


def _clip_text(page: canvas.Canvas, text: str, font: str, size: float, max_width: float) -> str:
    if page.stringWidth(text, font, size) <= max_width:
        return text
    ellipsis = "…"
    while text and page.stringWidth(text + ellipsis, font, size) > max_width:
        text = text[:-1]
    return text + ellipsis if text else ellipsis


def _trace_curve(path: PDFPathObject, xs: list[float], ys: list[float], tension: float = 0.5) -> None:
    count = len(xs)
    if count == 0:
        return
    path.moveTo(xs[0], ys[0])
    if count == 1:
        return
    if count == 2:
        path.lineTo(xs[1], ys[1])
        return
    for index in range(count - 1):
        previous = index if index == 0 else index - 1
        nxt = index + 1
        after = nxt if nxt + 1 >= count else nxt + 1
        x0, y0 = xs[previous], ys[previous]
        x1, y1 = xs[index], ys[index]
        x2, y2 = xs[nxt], ys[nxt]
        x3, y3 = xs[after], ys[after]
        lo, hi = min(y1, y2), max(y1, y2)
        cp1x = x1 + ((x2 - x0) / 6.0) * tension
        cp1y = min(hi, max(lo, y1 + ((y2 - y0) / 6.0) * tension))
        cp2x = x2 - ((x3 - x1) / 6.0) * tension
        cp2y = min(hi, max(lo, y2 - ((y3 - y1) / 6.0) * tension))
        path.curveTo(cp1x, cp1y, cp2x, cp2y, x2, y2)


def _smooth_curve(xs: list[float], ys: list[float], tension: float = 0.5) -> PDFPathObject:
    path = PDFPathObject()
    _trace_curve(path, xs, ys, tension)
    return path


def _smooth_area(xs: list[float], ys: list[float], bottom: float, tension: float = 0.5) -> PDFPathObject:
    path = PDFPathObject()
    _trace_curve(path, xs, ys, tension)
    if xs:
        path.lineTo(xs[-1], bottom)
        path.lineTo(xs[0], bottom)
        path.close()
    return path


def _draw_header(page: canvas.Canvas, view: ExportPresentation, width: float, top: float, margin: float) -> float:
    title = "No More Regret"
    _text(page, title, margin, top - 22, font=FONT_DISPLAY, size=26, color=INK)
    signed = "Signed"
    rest = " snapshot"
    _text(page, signed + rest, margin, top - 42, font=FONT_UI_MED, size=11, color=INK)
    underline = page.stringWidth(signed, FONT_UI_MED, 11)
    page.setFillColor(YELLOW)
    page.rect(margin, top - 46, underline, 3.2, fill=1, stroke=0)

    right = width - margin
    meta_top = top - 14
    _text(
        page,
        "A file the owner sends. Not a live share link.",
        right,
        meta_top,
        font=FONT_UI,
        size=8,
        color=MUTED,
        align="right",
    )
    _text(
        page,
        f"Generated {view.generated_at} by {view.generated_by}",
        right,
        meta_top - 12,
        font=FONT_UI,
        size=8,
        color=MUTED,
        align="right",
    )
    account_bit = ""
    if view.account_count == 1 and view.hero_account_name:
        kind = f" ({view.hero_account_type})" if view.hero_account_type else ""
        account_bit = f" · {view.hero_account_name}{kind}"
    elif view.account_names:
        account_bit = f" · {', '.join(view.account_names)}"
    _text(
        page,
        f"Accounts {view.account_count} as of {view.as_of}{account_bit}",
        right,
        meta_top - 24,
        font=FONT_UI,
        size=8,
        color=MUTED,
        align="right",
    )
    return top - 62


def _draw_heroes(page: canvas.Canvas, view: ExportPresentation, width: float, y: float, margin: float) -> float:
    gap = 12
    card_h = 86
    card_w = (width - margin * 2 - gap) / 2
    left_x = margin
    right_x = margin + card_w + gap
    card_y = y - card_h
    _round_rect(page, left_x, card_y, card_w, card_h, 8, CARD)
    _round_rect(page, right_x, card_y, card_w, card_h, 8, CARD)
    _accent_bar(page, left_x, card_y, card_h, YELLOW)
    _accent_bar(page, right_x, card_y, card_h, CORAL)
    _text(page, "CURRENT BALANCE", left_x + 16, card_y + 64, font=FONT_UI_MED, size=8, color=MUTED)
    hero_label = view.hero_account_name
    if view.account_count > 1 and view.account_names:
        hero_label = f"{view.account_count} accounts"
    if hero_label:
        _text(
            page,
            _clip_text(page, hero_label, FONT_UI, 8, card_w - 28),
            left_x + card_w - 12,
            card_y + 64,
            font=FONT_UI,
            size=8,
            color=MUTED,
            align="right",
        )
    _text(page, money(view.current_balance), left_x + 16, card_y + 34, font=FONT_DISPLAY, size=26, color=INK)
    _text(page, "as of today", left_x + 16, card_y + 16, font=FONT_UI, size=8, color=MUTED)

    _text(page, "SAFE TO SPEND", right_x + 16, card_y + 64, font=FONT_UI_MED, size=8, color=MUTED)
    spend_color = CORAL if view.dips_below_floor else INK
    _text(page, money(view.safe_to_spend), right_x + 16, card_y + 34, font=FONT_DISPLAY, size=26, color=spend_color)
    caption = "planned path dips below floor." if view.dips_below_floor else "lowest planned point minus $50 floor"
    _text(page, caption, right_x + 16, card_y + 16, font=FONT_UI, size=8, color=CORAL if view.dips_below_floor else MUTED)
    return card_y - 16


def _draw_nav_chips(page: canvas.Canvas, view: ExportPresentation, right: float, y: float) -> None:
    items = [view.direction, view.range_chip, view.window_label]
    x = right
    for index, label in enumerate(reversed(items)):
        active = index == 0
        font = FONT_UI_BOLD if active else FONT_UI
        color = INK if active else MUTED
        width = page.stringWidth(label, font, 9)
        _text(page, label, x, y, font=font, size=9, color=color, align="right")
        if active:
            page.setFillColor(YELLOW)
            page.rect(x - width, y - 4, width, 2.6, fill=1, stroke=0)
        x -= width + 14


def _stepped_floors(view: ExportPresentation, points: list[dict]) -> tuple[list[Decimal], list[bool]] | None:
    line = view.floor_line or {}
    by_date = {str(row.get("date")): row for row in (line.get("points") or []) if row.get("date")}
    if not points or any(point["date"] not in by_date for point in points):
        return None
    floors = [Decimal(str(by_date[point["date"]]["floor"])) for point in points]
    if all(value == SAFETY_FLOOR for value in floors):
        return None
    solid = [bool(by_date[point["date"]].get("solid")) for point in points]
    return floors, solid


def _chart_points(view: ExportPresentation, left: float, right: float, bottom: float, top: float) -> tuple[list[float], list[float], list[Decimal]]:
    points = view.points or [view.start_point or {"date": view.as_of, "projected": money(view.current_balance)}]
    values = [Decimal(str(point["projected"])) for point in points]
    stepped = _stepped_floors(view, points)
    floor_values = stepped[0] if stepped else [SAFETY_FLOOR]
    min_value = min(*floor_values, *values)
    max_value = max(*floor_values, *values)
    span = max_value - min_value or Decimal("1")
    inner_w = right - left
    count = len(points)

    def x_at(index: int) -> float:
        if count == 1:
            return left + inner_w / 2
        return left + (index / (count - 1)) * inner_w

    def y_at(value: Decimal) -> float:
        ratio = float((value - min_value) / span)
        return bottom + ratio * (top - bottom)

    xs = [x_at(index) for index in range(count)]
    ys = [y_at(value) for value in values]
    return xs, ys, values


def _peak_index(values: list[Decimal], low_index: int) -> int:
    best = -1
    best_value: Decimal | None = None
    for index, value in enumerate(values):
        if index in (0, low_index):
            continue
        if best_value is None or value > best_value:
            best_value = value
            best = index
    return best


def _draw_chart(page: canvas.Canvas, view: ExportPresentation, left: float, right: float, bottom: float, top: float) -> None:
    points = view.points or []
    if not points:
        points = [view.start_point or {"date": view.as_of, "projected": money(view.current_balance)}]
    xs, ys, values = _chart_points(view, left, right, bottom, top)
    stepped = _stepped_floors(view, points)
    floor_values = stepped[0] if stepped else [SAFETY_FLOOR]
    min_value = min(*floor_values, *values)
    max_value = max(*floor_values, *values)
    span = max_value - min_value or Decimal("1")

    def y_at(value: Decimal) -> float:
        ratio = float((value - min_value) / span)
        return bottom + ratio * (top - bottom)

    line = _smooth_curve(xs, ys)
    area = _smooth_area(xs, ys, bottom)
    page.saveState()
    page.clipPath(area, stroke=0, fill=0)
    page.linearGradient(left, top, left, bottom, [TEAL_WASH, PINK_WASH])
    page.restoreState()
    page.setStrokeColor(INK)
    page.setLineWidth(1.8)
    page.setLineCap(1)
    page.setLineJoin(1)
    page.drawPath(line, stroke=1, fill=0)

    page.setStrokeColor(TEAL)
    page.setLineWidth(0.9)
    if stepped is None:
        floor_y = y_at(SAFETY_FLOOR)
        page.setDash(3, 3)
        page.line(left, floor_y, right, floor_y)
        page.setDash()
        _text(page, "50 Floor (NMR Home)", right, floor_y + 5, font=FONT_UI_MED, size=7, color=TEAL, align="right")
        _text(page, "50", left - 4, floor_y - 2, font=FONT_UI, size=7, color=MUTED, align="right")
    else:
        floors, solid_flags = stepped
        index = 0
        while index < len(floors):
            end_index = index + 1
            while (
                end_index < len(floors)
                and floors[end_index] == floors[index]
                and solid_flags[end_index] == solid_flags[index]
            ):
                end_index += 1
            if solid_flags[index]:
                page.setDash()
            else:
                page.setDash(3, 3)
            y = y_at(floors[index])
            if index > 0:
                page.line(xs[index], y_at(floors[index - 1]), xs[index], y)
            page.line(xs[index], y, xs[end_index - 1], y)
            page.setDash()
            index = end_index
        _text(
            page,
            f"{money(floors[-1])} Floor (NMR Home)",
            right,
            y_at(floors[-1]) + 5,
            font=FONT_UI_MED,
            size=7,
            color=TEAL,
            align="right",
        )
        _text(page, money(min(floors)), left - 4, y_at(min(floors)) - 2, font=FONT_UI, size=7, color=MUTED, align="right")
    if min_value <= ZERO <= max_value:
        zero_y = y_at(ZERO)
        page.setStrokeColor(MUTED)
        page.setDash(2, 3)
        page.line(left, zero_y, right, zero_y)
        page.setDash()
        _text(page, "0", left - 4, zero_y - 2, font=FONT_UI, size=7, color=MUTED, align="right")
    if min_value < ZERO:
        _text(page, money(min_value), left - 4, bottom - 2, font=FONT_UI, size=7, color=MUTED, align="right")

    page.setFillColor(INK)
    page.circle(xs[0], ys[0], 2.4, fill=1, stroke=0)
    low_index = -1
    if view.low_point:
        low_index = next(
            (index for index, point in enumerate(points) if point["date"] == view.low_point["date"]),
            -1,
        )
    high_index = _peak_index(values, low_index)
    if high_index >= 0:
        page.setFillColor(TEAL)
        page.circle(xs[high_index], ys[high_index], 2.6, fill=1, stroke=0)
    if low_index >= 0:
        page.setFillColor(Color(252 / 255, 234 / 255, 7 / 255, alpha=0.28))
        page.circle(xs[low_index], ys[low_index], 8, fill=1, stroke=0)
        page.setFillColor(YELLOW)
        page.setStrokeColor(CORAL)
        page.setLineWidth(1.2)
        page.circle(xs[low_index], ys[low_index], 3.6, fill=1, stroke=1)

    _text(page, axis_date(points[0]["date"]), left, bottom - 14, font=FONT_UI, size=8, color=MUTED)
    _text(page, axis_date(points[-1]["date"]), right, bottom - 14, font=FONT_UI, size=8, color=MUTED, align="right")
    if low_index >= 0:
        _text(
            page,
            axis_date(points[low_index]["date"]),
            xs[low_index],
            bottom - 14,
            font=FONT_UI_BOLD,
            size=8,
            color=CORAL,
            align="center",
        )


def _draw_chips(page: canvas.Canvas, view: ExportPresentation, width: float, y: float, margin: float) -> float:
    gap = 10
    count = len(view.chips) or 1
    card_w = (width - margin * 2 - gap * (count - 1)) / count
    card_h = 48
    card_y = y - card_h
    accents = {"yellow": YELLOW, "coral": CORAL, "teal": TEAL, "ink": INK}
    values = {"yellow": INK, "coral": CORAL, "teal": TEAL, "ink": INK}
    for index, chip in enumerate(view.chips):
        x = margin + index * (card_w + gap)
        _round_rect(page, x, card_y, card_w, card_h, 6, CARD)
        _accent_bar(page, x, card_y, card_h, accents.get(chip.accent, INK))
        _text(page, chip.label, x + 12, card_y + 34, font=FONT_UI_MED, size=7, color=MUTED)
        _text(page, chip.value, x + 12, card_y + 18, font=FONT_UI_BOLD, size=12, color=values.get(chip.accent, INK))
        _text(
            page,
            _clip_text(page, chip.detail, FONT_UI, 7, card_w - 20),
            x + 12,
            card_y + 7,
            font=FONT_UI,
            size=7,
            color=MUTED,
        )
    return card_y - 14


def _draw_table(page: canvas.Canvas, view: ExportPresentation, width: float, y: float, margin: float, floor: float) -> float:
    if not view.envelopes:
        return y
    left = margin
    right = width - margin
    cols = {
        "category": left,
        "assigned": right - 220,
        "spent": right - 130,
        "remaining": right,
    }
    _text(page, "CATEGORY", cols["category"], y, font=FONT_UI_MED, size=8, color=MUTED)
    _text(page, "ASSIGNED", cols["assigned"], y, font=FONT_UI_MED, size=8, color=MUTED, align="right")
    _text(page, "SPENT", cols["spent"], y, font=FONT_UI_MED, size=8, color=MUTED, align="right")
    _text(page, "REMAINING", cols["remaining"], y, font=FONT_UI_MED, size=8, color=MUTED, align="right")
    y -= 16
    row_h = 16
    for envelope in view.envelopes:
        if y < floor + 8:
            break
        _text(
            page,
            _clip_text(page, str(envelope["category"]), FONT_UI, 10, 200),
            cols["category"],
            y,
            font=FONT_UI,
            size=10,
            color=INK,
        )
        _text(page, money(envelope["assigned"]), cols["assigned"], y, font=FONT_UI, size=8, color=MUTED, align="right")
        _text(page, money(envelope["spent"]), cols["spent"], y, font=FONT_UI, size=8, color=MUTED, align="right")
        _text(
            page,
            money(envelope["remaining"]),
            cols["remaining"],
            y,
            font=FONT_UI_BOLD,
            size=12,
            color=TEAL,
            align="right",
        )
        y -= row_h
    return y


def _draw_lock(page: canvas.Canvas, x: float, y: float) -> None:
    page.setStrokeColor(MUTED)
    page.setFillColor(MUTED)
    page.setLineWidth(0.8)
    page.roundRect(x, y, 7, 6, 1, fill=1, stroke=0)
    page.arc(x + 1.2, y + 4.2, x + 5.8, y + 9.2, 0, 180)
    page.setLineWidth(1.0)
    page.arc(x + 1.2, y + 4.2, x + 5.8, y + 9.2, 0, 180)


def _draw_footer(page: canvas.Canvas, view: ExportPresentation, width: float, margin: float) -> None:
    y = 40
    page.setStrokeColor(HAIRLINE)
    page.setLineWidth(0.6)
    page.line(margin, y + 16, width - margin, y + 16)
    _draw_lock(page, margin, y + 2)
    _text(page, view.checksum, margin + 14, y + 3, font=FONT_UI, size=7, color=MUTED)
    _text(
        page,
        "HMAC-signed · read-only snapshot · verify against the file the owner sent",
        margin + 14,
        y - 9,
        font=FONT_UI,
        size=7,
        color=MUTED,
    )


def render_pdf(payload: dict) -> bytes:
    _register_fonts()
    view = presentation(payload)
    buffer = BytesIO()
    page = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    margin = 40
    page.setFillColor(PAPER)
    page.rect(0, 0, width, height, fill=1, stroke=0)
    y = _draw_header(page, view, width, height - 28, margin)
    y = _draw_heroes(page, view, width, y, margin)
    _text(page, "Projected cash flow", margin, y, font=FONT_UI_BOLD, size=13, color=INK)
    _draw_nav_chips(page, view, width - margin, y + 1)
    y -= 22
    _text(page, "NEXT DIP", margin, y, font=FONT_UI_MED, size=8, color=MUTED)
    y -= 16
    _text(page, view.next_dip_callout, margin, y, font=FONT_UI_BOLD, size=14, color=CORAL)
    y -= 12
    chart_top = y
    chart_bottom = y - 148
    _draw_chart(page, view, margin + 28, width - margin, chart_bottom + 18, chart_top)
    y = _draw_chips(page, view, width, chart_bottom - 6, margin)
    _draw_table(page, view, width, y, margin, floor=58)
    _draw_footer(page, view, width, margin)
    page.save()
    return buffer.getvalue()
