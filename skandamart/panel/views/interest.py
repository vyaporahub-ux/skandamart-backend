"""Which products people look at, and which customers. Customers can turn this off in their profile."""
from datetime import datetime, time

from django.db.models import Count, Max, Q, Sum
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from accounts.models import User
from catalog.models import Product, ProductView
from catalog.views_log import first_day
from orders.models import Order, OrderItem

from ..access import staff_only
from ..tables import Column, make_filters, make_table
from ..templatetags.panel import GOOD, count, day_time, phone, tag

PERIODS = [('1', 'Today'), ('7', 'Last 7 days'), ('30', 'Last 30 days')]


def _bought(user_id, start):
    """The products a customer ordered since a day, without cancelled and unpaid orders."""
    gone = [Order.Status.CANCELLED, Order.Status.AWAITING_PAYMENT]
    midnight = timezone.make_aware(datetime.combine(start, time.min))  # comparing days instead needs MySQL's time zone tables, which are often empty
    return set(OrderItem.objects.filter(order__user=user_id, order__created_at__gte=midnight).exclude(order__status__in=gone).values_list('product_id', flat=True))


def viewed_by(user, most=10):
    start = first_day()
    rows = user.product_views.filter(day__gte=start).values('product', 'product__name').annotate(views=Sum('times'), last=Max('last_at')).order_by('-last')[:most]
    bought = _bought(user.pk, start)
    return [{**row, 'bought': row['product'] in bought} for row in rows]


@staff_only
def interest(request):
    asked = request.GET.get('period', '')
    start = first_day(int(asked)) if asked in dict(PERIODS) else first_day()
    seen = ProductView.objects.filter(day__gte=start)
    wanted = request.GET.get('product', '')
    chosen = Product.objects.filter(pk=wanted).first() if wanted.isdecimal() and len(wanted) < 12 else None
    top = seen.values('product', 'product__name').annotate(views=Sum('times'), people=Count('user', distinct=True)).order_by('-views', 'product__name')
    names = [(str(r['product']), r['product__name']) for r in top]
    if chosen:
        seen = seen.filter(product=chosen)
    totals = seen.aggregate(views=Sum('times', default=0), named=Sum('times', filter=Q(user__isnull=False), default=0), app=Sum('times', filter=Q(in_app=True), default=0), people=Count('user', distinct=True))

    people = seen.exclude(user=None).values('user', 'user__name', 'user__phone')
    for word in request.GET.get('q', '')[:100].split():
        people = people.filter(Q(user__name__icontains=word) | Q(user__phone__contains=word))
    people = people.annotate(views=Sum('times'), last=Max('last_at'), products=Count('product', distinct=True)).order_by('-last')

    def looked_at(row):
        mine = seen.filter(user=row['user']).values('product', 'product__name').annotate(views=Sum('times'), last=Max('last_at')).order_by('-last')
        row['ids'] = {m['product'] for m in mine}
        shown = ', '.join(m['product__name'] for m in mine[:3])
        more = f' and {row["products"] - 3} more' if row['products'] > 3 else ''
        return format_html('<span class="line-clamp-3">{}{}</span>', shown, more)

    def bought(row):
        got = len(row['ids'] & _bought(row['user'], start))
        return tag(f'{got} of {row["products"]}', GOOD) if got else 'Not yet'

    most = max((r['views'] for r in top), default=1)
    return render(request, 'panel/interest.html', {
        'chosen': chosen, 'off': User.objects.filter(phone__isnull=False, keep_views=False).count(),
        'figures': [
            ('Product views', totals['views'], f'{totals["app"]} in the app'), ('Customers', totals['people'], 'Logged in while looking'),
            ('Views by customers', totals['named'], 'Listed below by name'), ('Views by guests', totals['views'] - totals['named'], 'Not logged in, so no name'),
        ],
        'top': [{**r, 'width': f'{max(1, r["views"] / most * 100):.1f}'} for r in top[:10]],
        'filters': make_filters(request, count(people.count(), 'customer'), 'Name or phone', [('period', 'Period', PERIODS), ('product', 'Product', names)]),
        'table': make_table(request, 'Customers who looked at products', people, [
            Column('Customer', lambda r: format_html('{}<span class="block text-sm font-medium whitespace-nowrap text-grey">{}</span>', r['user__name'] or 'No name yet', phone(r['user__phone']))),
            Column('Looked at', looked_at), Column('Views', lambda r: r['views'], right=True), Column('Last time', lambda r: day_time(r['last'])), Column('Bought', bought),
        ], lambda r: reverse('panel:customer', args=[r['user']]), 'No customer has looked at products here yet. Only people who are logged in show by name.'),
    })
