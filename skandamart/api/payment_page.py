"""
A small web page that opens Razorpay Checkout for the mobile app.
The app opens it in the phone's browser, so it needs no extra native code,
and the page sends the shopper back to the app when they finish.
"""
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from orders import razorpay, services
from orders.models import Order

SALT = 'app-payment'


def payment_link(request, order):
    path = reverse('payment-page', args=[signing.dumps(order.number, salt=SALT)])
    return request.build_absolute_uri(path)


def _order(token):
    try:
        number = signing.loads(token, salt=SALT, max_age=settings.PAYMENT_WINDOW_MINUTES * 60)
    except signing.BadSignature:
        return None
    return get_object_or_404(Order.objects.select_related('user'), number=number)


def _back_to_app(order, status):
    return f'{settings.APP_SCHEME}://payment?' + urlencode({'order': order.number, 'status': status})


@never_cache
def payment_page(request, token):
    from .views import _payment_data
    order = _order(token)
    if not order:
        return render(request, 'api/payment.html', {'problem': 'This payment link has expired. Go back to the app and try again.'}, status=410)
    context = {'order': order, 'cancelled': _back_to_app(order, 'cancelled'), 'paid': _back_to_app(order, 'paid')}
    if order.status == Order.Status.AWAITING_PAYMENT:
        try:
            context['options'] = _payment_data(order)
        except services.OrderError as error:
            context['problem'] = error.message
    elif order.payment_status == Order.PaymentStatus.PAID:
        context['done'] = True
    else:
        context['problem'] = 'This order is no longer waiting for a payment.'
    return render(request, 'api/payment.html', context)


@never_cache
@require_POST
def payment_page_done(request, token):
    order = _order(token)
    if not order:
        return HttpResponse(status=410)
    ids = [request.POST.get(f'razorpay_{n}', '') for n in ('order_id', 'payment_id', 'signature')]
    if not order.payments.filter(razorpay_order_id=ids[0]).exists() or not razorpay.is_payment_signed(*ids):
        return JsonResponse({'error': 'We couldn’t confirm this payment.'}, status=400)
    try:
        services.finish_payment(ids[0], ids[1])
    except services.OrderError as error:
        return JsonResponse({'error': error.message}, status=error.status)
    return JsonResponse({'ok': True})
