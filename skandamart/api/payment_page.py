"""
A small web page that opens Razorpay Checkout for the mobile app.
The app opens it in the phone's browser for UPI, where Razorpay shows every UPI app. For everything else it
shows it inside its own payment screen, with ?in=app. Banks' pages then open in the same screen, and Razorpay
comes back to payment_page_back when the shopper is done. Either way the page's last step is a link that the
app listens for.
"""
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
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


METHODS = ('upi', 'card', 'netbanking', 'wallet', 'emi', 'paylater')


def _for_the_app(options, request, token, in_app):
    if in_app:
        options = {
            **options, 'redirect': True, 'callback_url': request.build_absolute_uri(reverse('payment-page-back', args=[token])),
            'webview_intent': True,  # lets Razorpay open UPI apps from inside the app
        }
    if (method := request.GET.get('method')) in METHODS:
        # The way to pay that was chosen in the app comes first. The others stay available, except UPI inside
        # the app: the app opens that in the browser.
        hidden = ['upi'] if in_app and method != 'upi' else []
        display = {'sequence': [method, *(m for m in METHODS if m != method and m not in hidden)], 'preferences': {'show_default_blocks': True}}
        if hidden:
            display['hide'] = [{'method': name} for name in hidden]
        options = {**options, 'prefill': {**options['prefill'], 'method': method}, 'config': {'display': display}}
    return options


def _back_to_app(order, status):
    return f'{settings.APP_SCHEME}://payment?' + urlencode({'order': order.number, 'status': status})


@never_cache
def payment_page(request, token):
    from .views import _payment_data
    order = _order(token)
    if not order:
        return render(request, 'api/payment.html', {'problem': 'This payment link has expired. Go back to the app and try again.'}, status=410)
    context = {'in_app': request.GET.get('in') == 'app', 'order': order, 'cancelled': _back_to_app(order, 'cancelled'), 'paid': _back_to_app(order, 'paid')}
    if order.status == Order.Status.AWAITING_PAYMENT:
        try:
            context['options'] = _for_the_app(_payment_data(order), request, token, context['in_app'])
            context['failed'] = 'failed' in request.GET
        except services.OrderError as error:
            context['problem'] = error.message
    elif order.payment_status == Order.PaymentStatus.PAID:
        context['done'] = True
    else:
        context['problem'] = 'This order is no longer waiting for a payment.'
    return render(request, 'api/payment.html', context)


def _finish(order, data):
    """Records a payment that Razorpay has signed. Says what is wrong, or None."""
    ids = [data.get(f'razorpay_{n}', '') for n in ('order_id', 'payment_id', 'signature')]
    if not order.payments.filter(razorpay_order_id=ids[0]).exists() or not razorpay.is_payment_signed(*ids):
        return services.OrderError('We couldn’t confirm this payment.', 400)
    try:
        services.finish_payment(ids[0], ids[1])
    except services.OrderError as error:
        return error


@never_cache
@csrf_exempt  # Razorpay's page sends this. The signature proves where it comes from.
@require_POST
def payment_page_back(request, token):
    order = _order(token)
    if not order:
        return HttpResponse(status=410)
    again = reverse('payment-page', args=[token]) + '?in=app&failed='
    if not request.POST.get('razorpay_payment_id'):
        return HttpResponseRedirect(again)  # refused, or the shopper went back
    if error := _finish(order, request.POST):
        return render(request, 'api/payment.html', {'in_app': True, 'order': order, 'cancelled': _back_to_app(order, 'cancelled'), 'problem': f'{error.message} If money has left your account, your order will show it soon.'}, status=error.status)
    return render(request, 'api/payment.html', {'in_app': True, 'order': order, 'done': True, 'cancelled': _back_to_app(order, 'cancelled'), 'paid': _back_to_app(order, 'paid')})


@never_cache
@require_POST
def payment_page_done(request, token):
    order = _order(token)
    if not order:
        return HttpResponse(status=410)
    if error := _finish(order, request.POST):
        return JsonResponse({'error': error.message}, status=error.status)
    return JsonResponse({'ok': True})
