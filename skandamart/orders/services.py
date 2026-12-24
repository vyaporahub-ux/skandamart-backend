"""Everything that changes an order. The API, the admin panel and webhooks all go through here."""
import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.codes import is_review_phone
from catalog.models import OldProductSlug, Product, ShopSettings
from catalog.services import forget_catalog
from notifications.email import email_order
from notifications.push import push_order
from notifications.services import notify_order as send_whatsapp

from . import razorpay
from .models import Coupon, Order, OrderEvent, OrderItem, Payment, ReturnRequest

Status, Paid = Order.Status, Order.PaymentStatus
NEXT = {
    Status.NEW: [Status.PACKED, Status.CANCELLED],
    Status.PACKED: [Status.SHIPPED, Status.CANCELLED],
    Status.SHIPPED: [Status.DELIVERED, Status.CANCELLED],
}
MAX_QTY = 10
FAULTY = ['It arrived damaged', 'It doesn’t work', 'I got the wrong item', 'Something is missing']
CHANGED_MIND = ['The size doesn’t fit', 'It isn’t what I expected', 'I changed my mind']


# These also go out on WhatsApp and by email. The app gets every stage.
MAIN_UPDATES = ('order_placed', 'order_shipped', 'order_delivered', 'order_cancelled')


def notify_order(order, kind):
    push_order(order, kind)
    if kind in MAIN_UPDATES:
        send_whatsapp(order, kind)
        email_order(order, kind)


class OrderError(Exception):
    """A problem to show to the person, with an HTTP status for the API."""

    def __init__(self, message, status=409, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


@dataclass
class Quote:
    lines: list  # (product, size, qty)
    subtotal: int
    discount: int
    coupon: Coupon | None
    delivery: int

    @property
    def total(self):
        return self.subtotal - self.discount + self.delivery

    def as_dict(self):
        return {'subtotal': self.subtotal, 'discount': self.discount, 'coupon': self.coupon.code if self.coupon else None, 'delivery': self.delivery, 'total': self.total}


def find_coupon(code, subtotal, lock=False):
    code = str(code or '').strip().upper()
    if not code:
        return None
    coupons = Coupon.objects.select_for_update() if lock else Coupon.objects
    coupon = coupons.filter(code=code, is_active=True).first()
    if not coupon or coupon.expired or coupon.used_up:
        message = 'This coupon isn’t valid or has expired.'
    elif coupon.min_order and subtotal < coupon.min_order:
        message = f'This coupon needs an order of ₹{coupon.min_order:,} or more.'
    else:
        return coupon
    raise OrderError(message, 400, fields={'coupon': message})


def price_cart(lines, coupon_code='', lock=False):
    """Prices a cart from the catalogue. Prices sent by a browser or app are never used."""
    if not lines or len(lines) > 50:
        raise OrderError('Your cart is empty.', 400)
    # A cart may have been filled before a product's web address changed.
    renamed = dict(OldProductSlug.objects.filter(slug__in=[line['id'] for line in lines]).values_list('slug', 'product__slug'))
    lines = [{**line, 'id': renamed.get(line['id'], line['id'])} for line in lines]
    slugs = {line['id'] for line in lines}
    products = Product.objects.filter(slug__in=slugs, is_active=True, category__is_active=True).order_by('pk')
    if lock:
        products = products.select_for_update(of=('self',))
    found = {p.slug: p for p in products}
    wanted, priced = {}, []
    for line in lines:
        product, qty, size = found.get(line['id']), line['qty'], line.get('size') or ''
        if not product:
            raise OrderError('Something in your cart is no longer available. Please check your cart.')
        if product.sizes and size not in product.sizes:
            raise OrderError(f'Choose a size for {product.name}.')
        wanted[product.slug] = wanted.get(product.slug, 0) + qty
        priced.append((product, size if product.sizes else '', qty))
    for slug, qty in wanted.items():
        product = found[slug]
        if product.stock < 1:
            raise OrderError(f'{product.name} is sold out. Please remove it from your cart.')
        if qty > product.stock:
            raise OrderError(f'Only {product.stock} left of {product.name}. Please change the quantity.')
    subtotal = sum(p.price * qty for p, _, qty in priced)
    coupon = find_coupon(coupon_code, subtotal, lock)
    discount = 0
    if coupon:
        discount = coupon.value if coupon.kind == Coupon.Kind.FLAT else round(subtotal * coupon.value / 100)
        if coupon.kind == Coupon.Kind.PERCENT and coupon.max_discount:
            discount = min(discount, coupon.max_discount)
        discount = min(discount, subtotal)
    shop = ShopSettings.load()
    free = shop.free_delivery_above and subtotal - discount >= shop.free_delivery_above
    return Quote(priced, subtotal, discount, coupon, 0 if free else shop.delivery_charge)


def _move_stock(order, direction):
    for item in order.items.exclude(product=None):
        Product.objects.filter(pk=item.product_id).update(stock=F('stock') + direction * item.qty)
    transaction.on_commit(forget_catalog)


def _record(order, status, by):
    OrderEvent.objects.create(order=order, status=status, by=by)


def _give_back(order):
    """Returns the stock and the coupon use of an order that will not go ahead."""
    if order.is_sample:
        return
    _move_stock(order, 1)
    if order.coupon_id:
        Coupon.objects.filter(pk=order.coupon_id, used__gt=0).update(used=F('used') - 1)


def place_order(user, address, lines, method, coupon_code='', expected_total=None, client_ref=None):
    release_unpaid_orders()
    shop = ShopSettings.load()
    if method == Order.Method.COD and not shop.cod_enabled:
        raise OrderError('Cash on delivery isn’t available right now.', 403)
    if method == Order.Method.RAZORPAY and not (shop.online_enabled and settings.RAZORPAY_KEY_ID):
        raise OrderError('Online payment isn’t available right now.', 403)
    online = method == Order.Method.RAZORPAY
    with transaction.atomic():
        # Locks this shopper, so a double tap waits here and then finds the first order.
        type(user).objects.select_for_update().get(pk=user.pk)
        if client_ref and (earlier := Order.objects.filter(user=user, client_ref=client_ref).first()):
            return earlier
        quote = price_cart(lines, coupon_code, lock=True)
        if quote.total != expected_total:
            raise OrderError('The total has changed. Please check it and order again.', quote=quote.as_dict())
        order = Order.objects.create(
            user=user, client_ref=client_ref or None, payment_method=method, is_sample=is_review_phone(user.phone),
            status=Status.AWAITING_PAYMENT if online else Status.NEW,
            **{f: getattr(address, f) for f in ('name', 'phone', 'line1', 'landmark', 'city', 'state', 'pincode', 'latitude', 'longitude')},
            subtotal=quote.subtotal, discount=quote.discount, coupon=quote.coupon,
            coupon_code=quote.coupon.code if quote.coupon else '', delivery=quote.delivery, total=quote.total,
        )
        OrderItem.objects.bulk_create(
            OrderItem(order=order, product=p, product_slug=p.slug, name=p.name, size=size, price=p.price, qty=qty, hsn=p.hsn, gst_rate=p.gst_rate) for p, size, qty in quote.lines
        )
        _move_stock(order, -1)
        if quote.coupon:
            Coupon.objects.filter(pk=quote.coupon.pk).update(used=F('used') + 1)
        _record(order, order.status, 'Customer')
        if not online:
            notify_order(order, 'order_placed')
    return order


def start_payment(order):
    """Returns the open Razorpay order for this order, creating it when needed."""
    if order.status != Status.AWAITING_PAYMENT:
        raise OrderError('This order isn’t waiting for a payment.')
    payment = order.payments.filter(status=Payment.Status.CREATED).first()
    if payment:
        return payment
    amount = order.total * 100
    try:
        created = razorpay.create_order(amount, order.number)
    except razorpay.RazorpayError as error:
        raise OrderError('We couldn’t start the payment. Please try again.', 502) from error
    return Payment.objects.create(order=order, razorpay_order_id=created['id'], amount=amount)


def finish_payment(razorpay_order_id, payment_id):
    """
    Marks an order as paid, after asking Razorpay itself about the payment.
    Both the shopper's browser and the webhook call this. Doing it twice is safe.
    """
    payment = Payment.objects.filter(razorpay_order_id=razorpay_order_id).first()
    if not payment:
        raise OrderError('We don’t know this payment.', 404)
    if payment.status == Payment.Status.CAPTURED:
        return payment.order
    try:
        details = razorpay.fetch_payment(payment_id)
        genuine = details.get('order_id') == razorpay_order_id and details.get('amount') == payment.amount and details.get('currency') == 'INR'
        if genuine and details.get('status') == 'authorized':
            details = razorpay.capture_payment(payment_id, payment.amount)
    except razorpay.RazorpayError as error:
        raise OrderError('We’re still checking your payment. It will show in your orders soon.', 502) from error
    if not genuine or details.get('status') != 'captured':
        raise OrderError('The payment didn’t go through. You can try again.', 402)
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=payment.order_id)
        payment.refresh_from_db()
        if payment.status == Payment.Status.CAPTURED:
            return order
        payment.status, payment.razorpay_payment_id, payment.method = Payment.Status.CAPTURED, payment_id, details.get('method', '')
        payment.save()
        if order.status == Status.AWAITING_PAYMENT:
            order.status, order.payment_status = Status.NEW, Paid.PAID
            _record(order, 'paid online', 'Customer')
            notify_order(order, 'order_placed')
        else:
            # Paid after the time ran out and the stock was released: send the money back.
            order.payment_status = Paid.REFUND_DUE
            _record(order, 'paid too late, refund due', 'Razorpay')
        order.save()
    return order


def _cancel_unpaid(pk, reason, by):
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=pk)
        if order.status != Status.AWAITING_PAYMENT:
            return False
        # Without its client_ref, the same cart can be ordered again.
        order.status, order.payment_status, order.client_ref = Status.CANCELLED, Paid.NOT_NEEDED, None
        order.save()
        _give_back(order)
        _record(order, reason, by)
        if by == 'System':
            notify_order(order, 'order_unpaid')
    return True


def can_cancel(order):
    """Shoppers can cancel until the parcel leaves."""
    return order.status in (Status.AWAITING_PAYMENT, Status.NEW, Status.PACKED)


@transaction.atomic
def cancel_by_customer(order, reason=''):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if not can_cancel(order):
        raise OrderError('This order has already been sent, so it can’t be cancelled here. Please contact us.')
    if order.status == Status.AWAITING_PAYMENT:
        _cancel_unpaid(order.pk, 'cancelled before payment', 'Customer')
    else:
        change_status(order.pk, Status.CANCELLED, 'Customer')
    Order.objects.filter(pk=order.pk).update(cancel_reason=reason)


def return_choices(order):
    """The last day to ask for a return and the reasons to choose from, or None when it isn't possible."""
    days = ShopSettings.load().return_days
    if order.status != Status.DELIVERED or not days or getattr(order, 'return_request', None):
        return None
    delivered = next((e.at for e in order.events.all() if e.status == 'delivered'), order.created_at)
    last_day = timezone.localdate(delivered) + timedelta(days=days)
    if timezone.localdate() > last_day:
        return None
    # Soap and other hygiene items can come back only when something is wrong with them.
    limited = any(i.product and not i.product.is_returnable for i in order.items.all())
    return {'until': last_day.isoformat(), 'limited': limited, 'reasons': FAULTY if limited else FAULTY + CHANGED_MIND}


def return_by_customer(order, reason, note=''):
    choices = return_choices(order)
    if not choices:
        raise OrderError('This order can’t be returned online. Please contact us.')
    if reason not in choices['reasons']:
        raise OrderError('Choose a reason from the list.', 400, fields={'reason': 'Choose a reason from the list.'})
    change_return(order.pk, ReturnRequest.Status.REQUESTED, 'Customer', reason=f'{reason}. {note}'.strip()[:300] if note else reason)


def release_unpaid_orders():
    """Cancels online orders that were never paid, and puts their stock back."""
    cutoff = timezone.now() - timedelta(minutes=settings.PAYMENT_WINDOW_MINUTES)
    stale = Order.objects.filter(status=Status.AWAITING_PAYMENT, created_at__lt=cutoff).values_list('pk', flat=True)
    return sum(_cancel_unpaid(pk, 'cancelled, not paid in time', 'System') for pk in list(stale[:100]))


@transaction.atomic
def change_status(order_id, status, by, courier='', tracking=''):
    order = Order.objects.select_for_update().get(pk=order_id)
    if status not in NEXT.get(order.status, []):
        raise OrderError('This order has already moved on. Load the page again.')
    if status == Status.SHIPPED:
        order.courier, order.tracking = courier, tracking
    order.status = status
    if status == Status.CANCELLED:
        order.payment_status = Paid.REFUND_DUE if order.payment_status == Paid.PAID else Paid.NOT_NEEDED
        _give_back(order)
    if status == Status.DELIVERED and order.payment_method == Order.Method.COD:
        order.payment_status = Paid.PAID
    order.save()
    _record(order, Status(status).label.lower(), by)
    notify_order(order, f'order_{status}')
    return order


@transaction.atomic
def change_return(order_id, status, by, reason='', restock=False):
    order = Order.objects.select_for_update().get(pk=order_id)
    current = getattr(order, 'return_request', None)
    R = ReturnRequest.Status
    allowed = {None: [R.REQUESTED], R.REQUESTED: [R.RECEIVED, R.DECLINED], R.RECEIVED: [R.REFUNDED, R.DECLINED]}
    if order.status != Status.DELIVERED or status not in allowed.get(current.status if current else None, []):
        raise OrderError('This return has already moved on. Load the page again.')
    if not current:
        current = ReturnRequest(order=order, reason=reason, amount=order.subtotal - order.discount)
    current.status = status
    current.save()
    if status == R.REFUNDED:
        order.payment_status = Paid.REFUND_DUE
        order.save()
        if restock and not order.is_sample:
            _move_stock(order, 1)
    _record(order, 'return approved' if status == R.REFUNDED else current.get_status_display().lower(), by)
    notify_order(order, 'return_approved' if status == R.REFUNDED else f'return_{status}')
    return order


def refund_amount(order):
    back = getattr(order, 'return_request', None)
    return back.amount if back else order.total


def refund(order_id, by):
    """Sends the money back through Razorpay, or records that it was paid by hand for cash orders."""
    order = Order.objects.get(pk=order_id)
    if order.payment_status != Paid.REFUND_DUE:
        raise OrderError('No refund is due on this order.')
    payment = order.payments.filter(status=Payment.Status.CAPTURED).first()
    amount = refund_amount(order)
    result = {'status': 'processed'}
    if payment:
        try:
            result = razorpay.refund_payment(payment.razorpay_payment_id, amount * 100, order.number)
        except razorpay.RazorpayError as error:
            raise OrderError(f'Razorpay didn’t accept the refund: {error}', 502) from error
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_id)
        if order.payment_status != Paid.REFUND_DUE:
            return order
        if payment:
            payment.razorpay_refund_id, payment.refunded = result.get('id', ''), amount * 100
            payment.save()
        order.payment_status = Paid.REFUNDED if result.get('status') == 'processed' else Paid.REFUNDING
        order.save()
        _record(order, f'refund of ₹{amount:,} {"sent" if payment else "paid"}', by)
        notify_order(order, 'refund_sent')
    return order


@transaction.atomic
def refund_updated(refund_id, processed):
    """Razorpay tells us later whether a refund reached the bank."""
    payment = Payment.objects.filter(razorpay_refund_id=refund_id).first() if refund_id else None
    if not payment:
        return
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    if processed and order.payment_status == Paid.REFUNDING:
        order.payment_status = Paid.REFUNDED
        order.save()
        _record(order, 'refund completed', 'Razorpay')
    elif not processed and order.payment_status in (Paid.REFUNDING, Paid.REFUNDED):
        order.payment_status = Paid.REFUND_DUE
        order.save()
        _record(order, 'refund failed, try again', 'Razorpay')


def clean_client_ref(value):
    return value if value and re.fullmatch(r'[\w-]{8,64}', value) else None
