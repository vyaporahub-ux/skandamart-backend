"""Sales figures for the dashboard and the reports page."""
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, time, timedelta

from django.db.models import Count, DateTimeField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from catalog.models import Product, ShopSettings
from orders.models import Order, OrderItem

from .templatetags.panel import count, rupees

RANGES = [7, 30, 90]
# India is always 5:30 ahead. Adding that ourselves avoids MySQL's time zone tables, which are empty on a new install.
INDIA = timedelta(hours=5, minutes=30)


def sales():
    """Orders that count as a sale."""
    return Order.objects.exclude(status__in=[Order.Status.CANCELLED, Order.Status.AWAITING_PAYMENT]).exclude(return_request__status='refunded')


def _totals(orders):
    found = orders.aggregate(sales=Sum('total', default=0), orders=Count('id'), customers=Count('user', distinct=True))
    found['average'] = round(found['sales'] / found['orders']) if found['orders'] else 0
    return found


def _change(now, before, days):
    if not before:
        return 'No earlier sales to compare'
    percent = round((now - before) / before * 100)
    return f'Same as the {days} days before' if percent == 0 else f'{abs(percent)}% {"more" if percent > 0 else "less"} than the {days} days before'


def _short(n):
    return f'₹{n / 100_000:.1f}L'.replace('.0L', 'L') if n >= 100_000 else f'₹{n / 1000:.1f}k'.replace('.0k', 'k') if n >= 1000 else f'₹{n:g}'


def _chart(by_day):
    day_name = '{0.day} {0:%b}'.format
    if len(by_day) > 31:  # by week, so the bars stay wide enough to read
        first = len(by_day) % 7
        groups = [g for g in [by_day[:first], *(by_day[i:i + 7] for i in range(first, len(by_day), 7))] if g]
        bars = [{'day': g[0]['day'], 'label': f'{day_name(g[0]["day"])} to {day_name(g[-1]["day"])}', 'sales': sum(d['sales'] for d in g), 'orders': sum(d['orders'] for d in g)} for g in groups]
    else:
        bars = [{**d, 'label': day_name(d['day'])} for d in by_day]
    most = max(b['sales'] for b in bars)
    unit = 10 ** math.floor(math.log10(most)) if most else 1000
    top = next(m * unit for m in (1, 2, 3, 4, 5, 6, 8, 10) if m * unit >= most)
    for i, bar in enumerate(bars):
        bar.update(height=f'{bar["sales"] / top * 100:.2f}', left=i < len(bars) / 2, tip=count(bar['orders'], 'order'))
    return {
        'bars': bars, 'rows': bars[::-1], 'by_week': len(by_day) > 31,
        'ticks': [{'name': _short(top * part / 100), 'at': part} for part in (100, 50, 0)],
        'names': [day_name(bars[i]['day']) for i in (0, (len(bars) - 1) // 2, -1)],
    }


def _bars(rows):
    top = max((r['sales'] for r in rows), default=1) or 1
    return [{**r, 'width': f'{max(1, r["sales"] / top * 100):.1f}'} for r in rows]


def summary(days):
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    midnight = timezone.make_aware(datetime.combine(start, time.min))
    current = sales().filter(created_at__gte=midnight)
    earlier = sales().filter(created_at__gte=midnight - timedelta(days=days), created_at__lt=midnight)
    now, before = _totals(current), _totals(earlier)
    found = {r['day']: r for r in current.annotate(day=TruncDate(ExpressionWrapper(F('created_at') + INDIA, output_field=DateTimeField()), tzinfo=UTC)).values('day').annotate(sales=Sum('total'), orders=Count('id')).order_by('day')}
    by_day = [found.get(d, {'day': d, 'sales': 0, 'orders': 0}) for d in (start + timedelta(days=i) for i in range(days))]
    items = OrderItem.objects.filter(order__in=current)
    products = items.values('product_slug', category=F('product__category__name')).annotate(sales=Sum(F('price') * F('qty')), sold=Sum('qty')).order_by('-sales')
    names, by_category = dict(items.values_list('product_slug', 'name')), defaultdict(int)
    for row in products:
        by_category[row['category'] or 'Deleted products'] += row['sales']
    best = [{'name': names[r['product_slug']], 'qty': r['sold'], 'sales': r['sales']} for r in products[:10]]
    figures = [('Sales', 'sales', rupees), ('Orders', 'orders', str), ('Average order', 'average', rupees), ('Customers', 'customers', str)]
    return {
        'days': days, 'ranges': RANGES, 'start': start, 'today': today, 'by_day': by_day, 'chart': _chart(by_day),
        'figures': [(label, show(now[key]), _change(now[key], before[key], days)) for label, key, show in figures],
        'best_sellers': _bars(best), 'by_category': _bars([{'name': n, 'sales': s} for n, s in Counter(by_category).most_common()]),
    }


def to_do():
    counts = Order.objects.aggregate(
        pack=Count('id', filter=Q(status='new')), ship=Count('id', filter=Q(status='packed')),
        returns=Count('id', filter=Q(return_request__status__in=['requested', 'received'])), refunds=Count('id', filter=Q(payment_status='refund_due')),
    )
    showing = Product.objects.filter(is_active=True)
    rows = [
        (counts['pack'], 'order', 'to pack', 'orders', 'status=new'), (counts['ship'], 'order', 'to ship', 'orders', 'status=packed'),
        (counts['returns'], 'return', 'to handle', 'returns', ''), (counts['refunds'], 'refund', 'to pay', 'orders', 'payment=refund_due'),
        (showing.filter(stock__lte=ShopSettings.load().low_stock_at).count(), 'product', 'low or out of stock', 'stock', 'show=low'),
        (showing.filter(origin='').count(), 'product', 'without a country of origin', 'products', 'missing=origin'),
    ]
    if ShopSettings.load().gstin:
        rows.append((showing.filter(Q(hsn='') | Q(gst_rate=None)).count(), 'product', 'without an HSN code or GST rate', 'products', 'missing=tax'))
    return [r for r in rows if r[0]]
