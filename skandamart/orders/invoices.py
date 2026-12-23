"""
GST invoices, following Rule 46 of the CGST Rules.

Each invoice keeps its own copy of every detail, so later changes to products,
addresses or settings never change an invoice that was already issued.
"""
from django.db import transaction
from django.utils import timezone

from accounts.states import STATES, WITHOUT_LEGISLATURE, find_state
from catalog.models import ShopSettings

from .models import Invoice, InvoiceCounter, Order
from .services import OrderError

ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
TENS = '_ _ twenty thirty forty fifty sixty seventy eighty ninety'.split()


def in_words(n):
    """1234567 becomes "twelve lakh thirty-four thousand five hundred sixty-seven"."""
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f'-{ONES[n % 10]}' if n % 10 else '')
    for size, name in ((10_000_000, 'crore'), (100_000, 'lakh'), (1000, 'thousand'), (100, 'hundred')):
        if n >= size:
            return f'{in_words(n // size)} {name}' + (f' {in_words(n % size)}' if n % size else '')


def share_out(amount, weights):
    """Splits a whole number in proportion, so that the parts always add up to it exactly."""
    total = sum(weights)
    if not total or not amount:
        return [0] * len(weights)
    parts = [amount * w // total for w in weights]
    # The few paise left over go to the parts that lost the most by rounding down.
    by_loss = sorted(range(len(weights)), key=lambda i: amount * weights[i] % total, reverse=True)
    for i in by_loss[:amount - sum(parts)]:
        parts[i] += 1
    return parts


def financial_year(day):
    first = day.year if day.month >= 4 else day.year - 1
    return f'{first % 100:02d}-{(first + 1) % 100:02d}'


def find_problems(order, shop):
    """What has to be filled in before this order can have an invoice."""
    problems = []
    names = {'legal_name': 'business name', 'business_address': 'address', 'business_city': 'city', 'business_state': 'state', 'business_pincode': 'PIN code'}
    if missing := [label for name, label in names.items() if not getattr(shop, name)]:
        problems.append(f'Add your {", ".join(missing)} in Settings.')
    if not find_state(order.state):
        problems.append(f'“{order.state}” isn’t an Indian state, so the tax can’t be worked out.')
    if shop.gstin:
        for item in order.items.all():
            hsn, rate = _tax_details(item)
            if not hsn or rate is None:
                problems.append(f'Add the HSN code and GST rate of {item.name}.')
    return problems


def _tax_details(item):
    """From the product as it is now, or as it was when ordered if it has been deleted."""
    product = item.product
    hsn = (product.hsn if product else '') or item.hsn
    rate = product.gst_rate if product and product.gst_rate is not None else item.gst_rate
    return hsn, rate


def build(order, shop):
    """Works out every figure. Amounts are in paise."""
    items = list(order.items.all())
    gross = [i.amount * 100 for i in items]
    discounts, deliveries = share_out(order.discount * 100, gross), share_out(order.delivery * 100, gross)
    buyer_state, seller_state = find_state(order.state), shop.business_state
    same_state, lines = buyer_state == seller_state, []
    for item, amount, discount, delivery in zip(items, gross, discounts, deliveries, strict=True):
        total = amount - discount + delivery
        hsn, rate = _tax_details(item) if shop.gstin else ('', None)
        points = int(rate * 100) if rate is not None else 0  # 18% is 1800
        # Prices include GST. Within one state it is two equal halves, so each half is rounded on its own.
        half = (total * points + 10_000 + points) // (2 * (10_000 + points))
        tax = 2 * half if same_state else (2 * total * points + 10_000 + points) // (2 * (10_000 + points))
        lines.append({
            'name': item.name, 'size': item.size, 'hsn': hsn, 'qty': item.qty, 'price': item.price * 100, 'gross': amount, 'discount': discount, 'delivery': delivery,
            'taxable': total - tax, 'rate': points, 'tax': tax, 'total': total,
        })
    rates = {line['rate'] > 0 for line in lines}
    title = 'Invoice' if not shop.gstin else 'Tax invoice' if rates == {True} else 'Bill of supply' if rates == {False} else 'Invoice-cum-bill of supply'
    code = STATES[buyer_state]
    return {
        'title': title, 'has_tax': bool(shop.gstin), 'same_state': same_state, 'state_tax': 'UTGST' if code in WITHOUT_LEGISLATURE else 'SGST',
        'seller': {
            'name': shop.legal_name, 'address': shop.business_address, 'city': shop.business_city, 'state': seller_state, 'code': STATES[seller_state],
            'pincode': shop.business_pincode, 'gstin': shop.gstin, 'phone': shop.business_phone, 'email': shop.business_email,
        },
        'buyer': {'name': order.name, 'phone': order.phone, 'address': order.line1 + (f', near {order.landmark}' if order.landmark else ''), 'city': order.city, 'state': buyer_state, 'code': code, 'pincode': order.pincode},
        'order': {'number': order.number, 'date': timezone.localdate(order.created_at).isoformat(), 'payment': order.get_payment_method_display()},
        'lines': lines,
        'sum': {name: sum(line[name] for line in lines) for name in ('gross', 'discount', 'delivery', 'taxable', 'tax', 'total')},
        'words': f'Rupees {in_words(order.total)} only',
    }


def issue(order_id):
    """Returns the invoice of an order, making it the first time. Numbers run in sequence with no gaps."""
    today = timezone.localdate()
    # The year's counter is made on its own first. Making it inside the transaction can deadlock on MySQL.
    InvoiceCounter.objects.get_or_create(year=financial_year(today))
    return _issue(order_id, today)


@transaction.atomic
def _issue(order_id, today):
    order = Order.objects.select_for_update().get(pk=order_id)
    if found := Invoice.objects.filter(order=order).first():
        return found
    if order.status in (Order.Status.AWAITING_PAYMENT, Order.Status.CANCELLED):
        raise OrderError('This order can’t have an invoice.')
    shop = ShopSettings.load()
    if problems := find_problems(order, shop):
        raise OrderError(' '.join(problems), 400)
    data = build(order, shop)
    if order.is_sample:  # only to look at: it takes no number and is not kept
        return Invoice(order=order, number='SAMPLE', issued_on=today, data=data)
    year = financial_year(today)
    counter = InvoiceCounter.objects.select_for_update().get(year=year)
    counter.last += 1
    counter.save()
    return Invoice.objects.create(order=order, number=f'SM/{year}/{counter.last:06d}', issued_on=today, data=data)
