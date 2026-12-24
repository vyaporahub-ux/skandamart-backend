from django.conf import settings
from django.contrib import messages
from django.db.models import Count, F, Max, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html

from accounts.models import AuthToken, User
from catalog.models import ShopSettings
from orders import invoices, services
from orders.codes import barcode_svg, qr_svg
from orders.models import Order, ReturnRequest

from ..access import staff_only
from .interest import viewed_by
from ..forms import CustomerForm, NoteForm, RestockForm, ReturnForm, ShipForm
from ..tables import Column, link, make_filters, make_table
from ..templatetags.panel import count, day, day_time, order_tag, phone, return_tag, rupees
from .dashboard import csv_file

Status, Paid = Order.Status, Order.PaymentStatus
MAX_LABELS = 100


def _shown_tag(order):
    back = getattr(order, 'return_request', None)
    return return_tag(back) if back else order_tag(order)


def _order_link(order):
    return reverse('panel:order', args=[order.number])


def _filtered(request):
    found = Order.objects.select_related('user', 'return_request')
    for word in request.GET.get('q', '')[:100].split():
        found = found.filter(Q(number__icontains=word) | Q(name__icontains=word) | Q(phone__contains=word) | Q(user__phone__contains=word) | Q(tracking__icontains=word) | Q(city__icontains=word))
    if request.GET.get('status') in Status.values:
        found = found.filter(status=request.GET['status'])
    if request.GET.get('payment') in Paid.values:
        found = found.filter(payment_status=request.GET['payment'])
    return found


@staff_only
def orders(request):
    services.release_unpaid_orders()
    rows = _filtered(request)
    if 'download' in request.GET:
        head = ['Order', 'Date', 'Status', 'Customer', 'Phone', 'Address', 'Landmark', 'City', 'State', 'PIN', 'Latitude', 'Longitude', 'Items', 'Subtotal', 'Discount', 'Delivery', 'Total', 'Payment', 'Payment status', 'Courier', 'Tracking', 'Sample']
        lines = lambda o: '; '.join(f'{i.name}{f" ({i.size})" if i.size else ""} x{i.qty}' for i in o.items.all())  # noqa: E731
        return csv_file('skandamart-orders', head, (
            [o.number, day(o.created_at), o.get_status_display(), o.name, o.phone, o.line1, o.landmark, o.city, o.state, o.pincode, o.latitude, o.longitude, lines(o), o.subtotal, o.discount, o.delivery, o.total, o.get_payment_method_display(), o.get_payment_status_display(), o.courier, o.tracking, 'Yes' if o.is_sample else '']
            for o in rows.prefetch_related('items')
        ))
    query = request.GET.copy()
    query.pop('page', None)
    labels_url = f'{reverse("panel:labels")}?{query.urlencode()}'
    query['download'] = 1
    return render(request, 'panel/list.html', {
        'title': 'Orders', 'download': '?' + query.urlencode() if rows.exists() else '', 'labels_url': labels_url,
        'filters': make_filters(request, count(rows.count(), 'order'), 'Order, name, phone or tracking', [('status', 'Status', Status.choices), ('payment', 'Payment', Paid.choices)]),
        'table': make_table(request, 'Orders', rows, [
            Column('Order', lambda o: o.number),
            Column('Placed', lambda o: format_html('<span class="whitespace-nowrap">{}</span>', day_time(o.created_at))),
            Column('Customer', lambda o: format_html('<span class="block">{}</span><span class="text-sm whitespace-nowrap text-grey">{}</span>', o.name, phone(o.phone))),
            Column('Payment', lambda o: format_html('<span class="block">{}</span><span class="text-sm {}">{}</span>', o.get_payment_method_display(), 'font-bold text-alert' if o.payment_status == Paid.REFUND_DUE else 'text-grey', o.get_payment_status_display())),
            Column('Total', lambda o: format_html('<b>{}</b>', rupees(o.total)), right=True),
            Column('Status', _shown_tag),
        ], _order_link, 'No orders match. Try removing a filter.'),
    })


@staff_only
def order(request, number):
    found = get_object_or_404(Order.objects.select_related('user', 'return_request', 'invoice').prefetch_related('items', 'events', 'messages', 'app_messages'), number=number)
    forms = {'ship': ShipForm(), 'return': ReturnForm(), 'restock': RestockForm(), 'note': NoteForm(initial={'note': found.note})}
    opened = ''
    if request.method == 'POST':
        action = request.POST.get('action')
        form_class = {'shipped': ('ship', ShipForm), 'requested': ('return', ReturnForm), 'refunded': ('restock', RestockForm), 'note': ('note', NoteForm)}.get(action)
        values = {}
        if form_class:
            name, kind = form_class
            forms[name] = form = kind(request.POST)
            if form.is_valid():
                values = form.cleaned_data
            else:
                opened = name
        if not opened:
            try:
                messages.success(request, _act(found, action, values, request.user.name))
            except services.OrderError as error:
                messages.error(request, error.message)
            return redirect(_order_link(found))
    return render(request, 'panel/order.html', {'order': found, 'back': getattr(found, 'return_request', None), 'forms': forms, 'opened': opened, 'payment': found.payments.filter(status='captured').first(), 'refund_amount': services.refund_amount(found), 'tiles': settings.MAP_TILES_URL, 'address': f'{found.line1}, {found.city}, {found.state} {found.pincode}, India'}, status=400 if opened else 200)


def _act(found, action, values, by):
    """Runs one button of the order page and returns the message to show."""
    if action in ('packed', 'shipped', 'delivered', 'cancelled'):
        services.change_status(found.pk, action, by, **values)
        if action == 'packed':
            try:
                invoices.issue(found.pk)
            except services.OrderError as error:
                raise services.OrderError(f'The order is packed, but it has no invoice yet. {error.message}') from error
        return f'Order {action}'
    if action in ('requested', 'received', 'declined'):
        services.change_return(found.pk, action, by, **values)
        return {'requested': 'Return recorded', 'received': 'Return received', 'declined': 'Return declined'}[action]
    if action == 'refunded':
        services.change_return(found.pk, action, by, **values)
        services.refund(found.pk, by)
        return 'Refund sent' if found.payments.filter(status='captured').exists() else 'Refund recorded'
    if action == 'refund':
        services.refund(found.pk, by)
        return 'Refund sent' if found.payments.filter(status='captured').exists() else 'Refund recorded'
    if action == 'note':
        Order.objects.filter(pk=found.pk).update(note=values['note'])
        return 'Note saved'
    raise services.OrderError('Choose what to do with this order.')


@staff_only
def invoice(request, number):
    found = get_object_or_404(Order, number=number)
    try:
        return render(request, 'panel/print/invoice.html', {'invoices': [invoices.issue(found.pk)], 'back': _order_link(found)})
    except services.OrderError as error:
        messages.error(request, error.message)
        return redirect(_order_link(found))


@staff_only
def labels(request):
    """Parcel stickers for one order, or for every order in the filtered list that still has to go out."""
    if request.GET.get('order'):
        rows = Order.objects.filter(number=request.GET['order'])
    else:
        rows = _filtered(request).filter(status__in=[Status.NEW, Status.PACKED])
    rows = list(rows.exclude(status__in=[Status.CANCELLED, Status.AWAITING_PAYMENT]).prefetch_related('items').order_by('created_at')[:MAX_LABELS])
    if not rows:
        messages.error(request, 'There are no parcels to send here, so there are no stickers.')
        return redirect('panel:orders')
    for o in rows:
        o.barcode, o.qr = barcode_svg(o.number), qr_svg(settings.SITE_URL + _order_link(o))
        o.map_qr = qr_svg(f'https://www.google.com/maps/search/?api=1&query={o.spot[0]},{o.spot[1]}') if o.spot else ''
        o.collect = o.total if o.payment_method == Order.Method.COD and o.payment_status == Paid.PENDING else 0
        o.pieces = sum(i.qty for i in o.items.all())
    query = request.GET.copy()
    query.pop('paper', None)
    a4 = request.GET.get('paper') == 'a4'
    return render(request, 'panel/print/labels.html', {
        'orders': rows, 'pages': [rows[i:i + 4] for i in range(0, len(rows), 4)] if a4 else [[o] for o in rows], 'a4': a4, 'query': query.urlencode(), 'shop': ShopSettings.load(),
        'is_local': '//localhost' in settings.SITE_URL or '//127.' in settings.SITE_URL, 'back': _order_link(rows[0]) if request.GET.get('order') else reverse('panel:orders'),
    })


@staff_only
def returns(request):
    rows = Order.objects.exclude(return_request=None).select_related('return_request').order_by('-return_request__created_at')
    if request.GET.get('status') in ReturnRequest.Status.values:
        rows = rows.filter(return_request__status=request.GET['status'])
    return render(request, 'panel/list.html', {
        'title': 'Returns',
        'filters': make_filters(request, count(rows.count(), 'return'), selects=[('status', 'Status', ReturnRequest.Status.choices)]),
        'table': make_table(request, 'Returns', rows, [
            Column('Order', lambda o: o.number), Column('Asked on', lambda o: day(o.return_request.created_at)), Column('Customer', lambda o: o.name), Column('Reason', lambda o: o.return_request.reason),
            Column('Refund', lambda o: format_html('<b>{}</b>', rupees(o.return_request.amount)), right=True), Column('Status', lambda o: return_tag(o.return_request)),
        ], _order_link, 'No returns. To add one, open a delivered order and choose “Record a return”.'),
    })


@staff_only
def customers(request):
    latest = Order.objects.filter(user=OuterRef('pk'))
    is_sale = ~Q(orders__status__in=[Status.CANCELLED, Status.AWAITING_PAYMENT]) & (Q(orders__return_request=None) | ~Q(orders__return_request__status='refunded'))
    rows = User.objects.filter(phone__isnull=False).annotate(
        order_count=Count('orders'), spent=Sum('orders__total', filter=is_sale, default=0), last=Max('orders__created_at'),
        city=Subquery(latest.values('city')[:1]), order_name=Subquery(latest.values('name')[:1]),
    ).order_by(Coalesce(F('last'), F('date_joined')).desc())
    for word in request.GET.get('q', '')[:100].split():
        rows = rows.filter(Q(name__icontains=word) | Q(phone__contains=word) | Q(city__icontains=word))
    return render(request, 'panel/list.html', {
        'title': 'Customers', 'filters': make_filters(request, count(rows.count(), 'customer'), 'Name, phone or city'),
        'table': make_table(request, 'Customers', rows, [
            Column('Name', lambda c: c.name or c.order_name or 'No name yet'), Column('Phone', lambda c: format_html('<a href="tel:+91{}" class="whitespace-nowrap text-plum underline">{}</a>', c.phone, phone(c.phone))),
            Column('City', lambda c: c.city or '–'), Column('Last order', lambda c: day(c.last) if c.last else 'None yet'),
            Column('Spent', lambda c: format_html('<b>{}</b>', rupees(c.spent)), right=True),
            Column('Orders', lambda c: link(f'{reverse("panel:orders")}?q={c.phone}', f'See {count(c.order_count, "order")}') if c.order_count else '0', right=True),
        ], lambda c: reverse('panel:customer', args=[c.pk]), 'No customers match.' if request.GET.get('q') else 'Customers show up here after they log in or order.'),
    })


@staff_only
def customer(request, pk):
    found = get_object_or_404(User, pk=pk, phone__isnull=False)
    form = CustomerForm(request.POST or None, instance=found)
    if form.is_valid():
        form.save()
        if not found.is_active:
            AuthToken.objects.filter(user=found).delete()
        messages.success(request, 'Changes saved')
        return redirect('panel:customer', pk)
    return render(request, 'panel/customer.html', {'customer': found, 'form': form, 'orders': found.orders.all()[:10], 'viewed': viewed_by(found), 'addresses': found.addresses.all()})


