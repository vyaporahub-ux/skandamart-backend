"""Order updates and chat replies by email, for shoppers who added an address to their profile."""
import logging
import threading

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

log = logging.getLogger('skandamart.email')


def _write(order, kind):
    link = f'{settings.SITE_URL}/account/orders/{order.number}'
    items = '\n'.join(f'- {i.name}{f", size {i.size}" if i.size else ""} × {i.qty}: ₹{i.amount:,}' for i in order.items.all())
    subject, text = {
        'order_placed': (f'Your order {order.number} is placed', f'Thank you. We’ve got your order.\n\n{items}\n\nTotal: ₹{order.total:,}\nPayment: {order.get_payment_method_display()}\nDelivering to: {order.name}, {order.city} {order.pincode}'),
        'order_shipped': (f'Your order {order.number} is on its way', f'Sent with {order.courier}. The tracking number is {order.tracking}.'),
        'order_delivered': (f'Your order {order.number} is delivered', 'Your order has been delivered. Thank you for shopping with us.'),
        'order_cancelled': (f'Your order {order.number} is cancelled', 'Your order has been cancelled. Any payment you made will be refunded.'),
    }[kind]
    return subject, f'Hi {order.name.split()[0]},\n\n{text}\n\nSee your order: {link}\n\nSkandaMart'


def _send(subject, text, to):
    try:
        send_mail(subject, text, None, [to])
    except Exception:  # an email problem must never disturb an order or a chat
        log.exception('Email not sent')


def email_order(order, kind):
    if order.is_sample or not order.user.contact_email:
        return
    _send_later(*_write(order, kind), order.user.contact_email)


def email_chat_reply(shopper, text):
    name = shopper.name.split()[0] if shopper.name else 'there'
    _send_later('SkandaMart replied to your message', f'Hi {name},\n\nWe’ve replied to you:\n\n{text}\n\nRead and answer: {settings.SITE_URL}/help?chat=open\n\nPlease don’t answer this email. We’d miss it.\n\nSkandaMart', shopper.contact_email)


def email_chat_waiting(owner, shopper, text):
    _send_later('A customer is waiting in chat', f'{shopper.name or "A customer"} (+91 {shopper.phone}) wrote:\n\n{text}\n\nReply: {settings.SITE_URL}/admin/chats/?customer={shopper.pk}', owner.email)


def _send_later(*message):
    def start():
        if settings.WHATSAPP_IN_BACKGROUND:
            threading.Thread(target=_send, args=message, daemon=True).start()
        else:
            _send(*message)
    transaction.on_commit(start)
