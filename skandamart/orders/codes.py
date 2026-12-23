"""QR codes and barcodes for parcel stickers, drawn as SVG so they print sharply at any size."""
from barcode.codex import Code128
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe
from segno import make


def qr_svg(text):
    return mark_safe(make(text, error='m', micro=False).svg_inline(border=2, omitsize=True))  # noqa: S308 - drawn here


def barcode_svg(text):
    """A Code 128 barcode, which any courier's scanner can read."""
    bars = Code128(text).build()[0]
    runs, start = [], 0
    for i in range(1, len(bars) + 1):
        if i == len(bars) or bars[i] != bars[start]:
            if bars[start] == '1':
                runs.append((start + 10, i - start))
            start = i
    drawn = format_html_join('', '<rect x="{}" width="{}" height="40"/>', runs)
    return mark_safe(f'<svg viewBox="0 0 {len(bars) + 20} 40" preserveAspectRatio="none" shape-rendering="crispEdges">{drawn}</svg>')  # noqa: S308
