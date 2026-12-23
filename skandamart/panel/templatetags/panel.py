import json
from datetime import date
from pathlib import Path

from django import template
from django.forms import CheckboxInput, Textarea
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from orders.models import Order, ReturnRequest

register = template.Library()
DRAWINGS = json.loads((Path(__file__).resolve().parent.parent / 'assets' / 'drawings.json').read_text())

GOOD, BAD, WAIT, SOFT = 'bg-success-soft text-success', 'bg-alert-soft text-alert', 'bg-marigold text-plum', 'bg-lilac text-plum'
STATUS_LOOK = {
    'awaiting_payment': 'bg-mist text-grey', 'new': WAIT, 'packed': SOFT, 'shipped': 'bg-violet text-white', 'delivered': GOOD, 'cancelled': BAD,
    'requested': WAIT, 'received': SOFT, 'refunded': GOOD, 'declined': BAD,
}


def rupees(value):
    """12345678 becomes ₹1,23,45,678."""
    digits = str(abs(int(value)))
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return f'{"−" if value < 0 else ""}₹{",".join([*parts, tail])}'


def phone(digits):
    return f'+91 {digits[:5]} {digits[5:]}' if digits else ''


def count(n, one, many=None):
    return f'{n:,} {one if n == 1 else many or one + "s"}'


def day(value):
    if hasattr(value, 'hour'):
        value = timezone.localtime(value)
    return date_format(value, 'j M Y')


def day_time(value):
    return date_format(timezone.localtime(value), 'j M, g:i a')


def tag(name, look):
    return format_html('<span class="inline-block rounded-md px-2.5 py-1 text-sm leading-tight font-bold whitespace-nowrap {}">{}</span>', look, name)


def visible_tag(on):
    return tag('Showing', GOOD) if on else tag('Hidden', 'bg-mist text-grey')


def order_tag(order):
    return tag(order.get_status_display(), STATUS_LOOK[order.status])


def return_tag(back):
    if back.status == ReturnRequest.Status.REFUNDED and back.order.payment_status == Order.PaymentStatus.REFUND_DUE:
        return tag('Refund due', BAD)
    return tag(back.get_status_display(), STATUS_LOOK[back.status])


for name, function in {'rupees': rupees, 'phone': phone, 'day': day, 'day_time': day_time, 'visible_tag': visible_tag, 'order_tag': order_tag, 'return_tag': return_tag}.items():
    register.filter(name, function)


@register.filter
def paise(value):
    """123456 becomes 1,234.56."""
    return f'{rupees(value // 100)[1:]}.{value % 100:02d}'


@register.filter
def percent(points):
    """1800 becomes 18%, and 25 becomes 0.25%."""
    return f'{points / 100:g}%'


@register.filter
def half(value):
    return value // 2


@register.filter
def as_day(text):
    return day(date.fromisoformat(text))


@register.simple_tag(name='count')
def count_tag(n, one, many=None):
    return count(n, one, many)


@register.simple_tag
def icon(name, look='size-5'):
    drawing = mark_safe(DRAWINGS['icons'][name])  # noqa: S308 - our own file
    return format_html(
        '<svg aria-hidden="true" class="{} shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{}</svg>', look, drawing,
    )


@register.simple_tag
def picture(item, look='size-9', fill=True):
    """The photo of a product or category, or its drawing when it has none."""
    if hasattr(item, 'images'):
        photo = next(iter(item.images.all()), None)
        file = photo.file if photo else None
    else:
        file = item.image
    if file:
        return format_html('<img src="{}" alt="" loading="lazy" class="object-contain {}">', file.url, 'size-full rounded-[inherit]' if fill else look)
    color = getattr(item, 'color', None) or '#7A3FC0'
    drawing = DRAWINGS['art'].get(getattr(item, 'art', ''), DRAWINGS['art']['parcel']).replace('COLOR', color)
    return format_html('<svg viewBox="0 0 200 200" aria-hidden="true" class="{}">{}</svg>', look, mark_safe(drawing))  # noqa: S308


@register.inclusion_tag('panel/parts/field.html')
def field(bound, wide=False, label=None, hint=None, autofocus=False):
    widget, error = bound.field.widget, ' '.join(bound.errors)
    is_switch = isinstance(widget, CheckboxInput)
    attrs = {'aria-describedby': f'{bound.id_for_label}_help'}
    if is_switch:
        attrs |= {'class': 'peer sr-only', 'role': 'switch'}
    else:
        attrs['class'] = f'field {"border-alert" if error else ""} {"py-3" if isinstance(widget, Textarea) else ""}'
    if error:
        attrs['aria-invalid'] = 'true'
    if autofocus:
        attrs['autofocus'] = True
    return {'field': bound, 'input': bound.as_widget(attrs=attrs), 'is_switch': is_switch, 'wide': wide, 'label': label or bound.label, 'hint': hint or bound.help_text, 'error': error, 'is_password': getattr(widget, 'input_type', '') == 'password'}


@register.simple_tag(takes_context=True)
def current(context, *names):
    """Marks the menu link of the page that is open."""
    match = context['request'].resolver_match
    return mark_safe('aria-current="page"') if match and match.url_name in names else ''


@register.simple_tag(takes_context=True)
def page_link(context, number):
    query = context['request'].GET.copy()
    query['page'] = number
    return '?' + query.urlencode()
