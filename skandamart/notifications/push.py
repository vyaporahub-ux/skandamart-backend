"""Notifications in the mobile app, through Firebase: every order stage, and new products."""
import logging
import re
import threading

from django.conf import settings
from django.db import close_old_connections, transaction
from django.db.models import F
from django.utils import timezone

from catalog.models import Product

from . import firebase
from .models import Device, Notice, PushMessage

log = logging.getLogger('skandamart.push')
Status = PushMessage.Status
MAX_ATTEMPTS = 4
# The app has the same names in src/lib/push.android.js.
NEW_PRODUCTS = 'new-products'
ORDERS = 'orders'


def short_name(name):
    """The first part of a long name: "Puzzle Cube – Smooth | Brand" is "Puzzle Cube"."""
    return re.split(r'\s+[–—|-]\s+', name)[0]


def _items(order):
    first, *rest = [short_name(i.name) for i in order.items.all()] or ['Your order']
    if not rest:
        return first
    return f'{first} and {len(rest)} more {"item" if len(rest) == 1 else "items"}'


def _write(order, kind):
    from orders.services import refund_amount

    number, items, amount = order.number, _items(order), f'₹{refund_amount(order):,}'
    refund_due = order.payment_status == 'refund_due'
    return {
        'order_placed': ('Your order is placed', f'We’ve got order {number}: {items}. The total is ₹{order.total:,}.'),
        'order_packed': ('Your order is packed', f'{items}: packed and ready for the courier. Order {number}.'),
        'order_shipped': ('Your order is on its way', f'{items}: sent with {order.courier}, tracking number {order.tracking}.'),
        'order_delivered': ('Your order is delivered', f'{items}: delivered. Thank you for shopping with us.'),
        'order_cancelled': ('Your order is cancelled', f'Order {number} is cancelled.' + (f' We’ll refund {amount}.' if refund_due else '')),
        'order_unpaid': ('Your order wasn’t paid', f'We didn’t get the payment for order {number} in time, so it’s cancelled. You can order again.'),
        'return_requested': ('We’ve got your return request', f'We’ll contact you to collect {items}. Order {number}.'),
        'return_received': ('Your return has reached us', f'We’re checking {items}. Order {number}.'),
        'return_approved': ('Your return is approved', f'We’ll refund {amount} for order {number}.'),
        'return_declined': ('We couldn’t accept your return', f'Open order {number} to see it, or chat with us.'),
        'refund_sent': ('Your refund is on its way', f'We’ve sent {amount} for order {number}. Your bank may take a few days to show it.'),
    }[kind]


def push_order(order, kind):
    """Adds it to the shopper's notifications page, and tells every phone where they are logged in."""
    if order.is_sample:
        return
    title, body = _write(order, kind)
    body, path = body[:300], f'/orders/{order.number}'
    Notice.objects.create(user_id=order.user_id, kind=kind, title=title, body=body, path=path)
    phones = Device.objects.filter(login__user_id=order.user_id, login__expires_at__gt=timezone.now())
    for phone in phones:
        _queue(kind=kind, title=title, body=body, path=path, device=phone, order=order)


def announce_product(product):
    """Tells everyone with the app about a new product, once. Returns whether it was sent."""
    product.refresh_from_db()
    if not (product.is_active and product.category.is_active and product.stock > 0):
        return False
    with transaction.atomic():
        # Claimed first, so saving twice can never announce it twice.
        if not Product.objects.filter(pk=product.pk, announced_at=None).update(announced_at=timezone.now()):
            return False
        photo = product.images.first()
        image = photo.file.url if photo else ''
        off = round((1 - product.price / product.mrp) * 100)
        words = {
            'kind': 'new_product', 'title': f'New in {product.category.name}', 'path': f'/product/{product.slug}',
            'body': f'{short_name(product.name)} for ₹{product.price:,}{f", {off}% off" if off > 0 else ""}',
        }
        Notice.objects.create(product=product, image=image, **words)
        _queue(topic=NEW_PRODUCTS, image=image if image.startswith('https://') else '', **words)
    return True


def _queue(**values):
    message = PushMessage.objects.create(**values)
    transaction.on_commit(lambda: _start(message.pk))


def _start(pk):
    if settings.WHATSAPP_IN_BACKGROUND:
        threading.Thread(target=_deliver_and_close, args=[pk], daemon=True).start()
    else:
        deliver(pk)


def _deliver_and_close(pk):
    try:
        deliver(pk)
    except Exception:  # a notification problem must never disturb an order
        log.exception('App notification %s could not be sent', pk)
    finally:
        close_old_connections()


def as_firebase(message):
    everyone = bool(message.topic)
    # A newer notification with the same tag takes the place of the older one on the phone.
    tag = NEW_PRODUCTS if everyone else message.path.rsplit('/', 1)[-1]
    notification = {'title': message.title, 'body': message.body}
    return {
        **({'topic': message.topic} if everyone else {'token': message.device.token}),
        'notification': {**notification, **({'image': message.image} if message.image else {})},
        'data': {'path': message.path, 'kind': message.kind, 'tag': tag},
        'android': {
            'priority': 'NORMAL' if everyone else 'HIGH',
            'ttl': f'{(1 if everyone else 3) * 86400}s',
            'notification': {'channel_id': NEW_PRODUCTS if everyone else ORDERS, 'tag': tag},
        },
    }


def deliver(pk):
    # Claimed first, so two workers can never send the same message.
    claimed = PushMessage.objects.filter(pk=pk, status__in=[Status.QUEUED, Status.FAILED], attempts__lt=MAX_ATTEMPTS)
    if not claimed.update(status=Status.SENT, attempts=F('attempts') + 1, error=''):
        return
    message = PushMessage.objects.select_related('device').get(pk=pk)
    if not settings.FIREBASE_CREDENTIALS:
        log.info('[test mode] app notification: %s | %s', message.title, message.body)
        return
    try:
        firebase.send(as_firebase(message))
    except firebase.PushError as error:
        if error.gone and message.device:
            message.device.delete()  # the app was removed from this phone. Its messages go too.
            return
        message.status, message.error = Status.FAILED, str(error)[:300]
        if not error.retry:
            message.attempts = MAX_ATTEMPTS
        message.save(update_fields=['status', 'error', 'attempts'])
        log.warning('App notification %s failed: %s', pk, error)
