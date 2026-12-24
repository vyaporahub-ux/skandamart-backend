import csv

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts.models import User
from orders.models import Order

from ..access import owner_only, staff_only
from ..reports import RANGES, summary, to_do
from ..tables import safe_csv


def _days(request):
    asked = request.GET.get('days', '')
    return int(asked) if asked in map(str, RANGES) else 30


@staff_only
def dashboard(request):
    return render(request, 'panel/dashboard.html', {
        **summary(_days(request)), 'tasks': to_do(),
        'recent': Order.objects.exclude(status=Order.Status.AWAITING_PAYMENT)[:6], 'has_sample': Order.objects.filter(is_sample=True).exists(),
    })


@staff_only
def reports(request):
    return render(request, 'panel/reports.html', summary(_days(request)))


def csv_file(name, head, rows):
    response = HttpResponse('\ufeff', content_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="{name}.csv"'})
    writer = csv.writer(response)
    writer.writerow(head)
    writer.writerows([safe_csv(cell) for cell in row] for row in rows)
    return response


@staff_only
def report_file(request, name):
    data = summary(_days(request))
    head, rows = {
        'sales-by-day': (['Day', 'Orders', 'Sales'], [(d['day'], d['orders'], d['sales']) for d in data['by_day']]),
        'best-sellers': (['Product', 'Sold', 'Sales'], [(p['name'], p['qty'], p['sales']) for p in data['best_sellers']]),
        'sales-by-category': (['Category', 'Sales'], [(c['name'], c['sales']) for c in data['by_category']]),
    }[name]
    return csv_file(f'skandamart-{name}', head, rows)


@owner_only
@require_POST
def clear_sample(request):
    # A reviewer's order can hold a real payment. It stays until the money is back.
    held = [Order.PaymentStatus.PAID, Order.PaymentStatus.REFUND_DUE, Order.PaymentStatus.REFUNDING]
    kept = Order.objects.filter(is_sample=True, payments__status='captured', payment_status__in=held).distinct()
    numbers = list(kept.values_list('number', flat=True))
    Order.objects.filter(is_sample=True).exclude(number__in=numbers).delete()
    User.objects.filter(is_sample=True, orders=None).delete()
    if numbers:
        messages.error(request, f'These sample orders were really paid. Refund them first: {", ".join(numbers)}')
    else:
        messages.success(request, 'Sample orders removed')
    return redirect('panel:settings')
