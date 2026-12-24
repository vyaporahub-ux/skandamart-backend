import logging
import threading

from django.conf import settings
from django.db import close_old_connections, transaction
from django.db.models import F

from .fast2sms import WhatsAppError, send_template
from .models import WhatsAppMessage

log = logging.getLogger('skandamart.whatsapp')
Status = WhatsAppMessage.Status
MAX_ATTEMPTS = 4


def _values(order, kind):
    """The blanks in each template, in order. The README has the matching wording."""
    name = order.name.split()[0]
    if kind == 'order_placed':
        return [name, order.number, f'₹{order.total:,}']
    if kind == 'order_shipped':
        return [name, order.number, order.courier, order.tracking]
    return [name, order.number]


def notify_order(order, kind):
    """Queues an update. It goes out only after the order itself is safely saved."""
    if order.is_sample or not order.user.phone:
        return
    if settings.WHATSAPP_LIVE and not settings.WHATSAPP['TEMPLATES'][kind]:
        return  # this update has no template yet, so it is turned off
    message = WhatsAppMessage.objects.create(phone=order.user.phone, kind=kind, values=_values(order, kind), order=order)
    transaction.on_commit(lambda: _start(message.pk))


def _start(pk):
    if settings.WHATSAPP_IN_BACKGROUND:
        threading.Thread(target=_deliver_and_close, args=[pk], daemon=True).start()
    else:
        deliver(pk)


def _deliver_and_close(pk):
    try:
        deliver(pk)
    except Exception:
        log.exception('Message %s could not be sent', pk)
    finally:
        close_old_connections()


def deliver(pk):
    # Claimed first, so two workers can never send the same message.
    claimed = WhatsAppMessage.objects.filter(pk=pk, status__in=[Status.QUEUED, Status.FAILED], attempts__lt=MAX_ATTEMPTS)
    if not claimed.update(status=Status.SENT, attempts=F('attempts') + 1, error=''):
        return
    message = WhatsAppMessage.objects.get(pk=pk)
    if not settings.WHATSAPP_LIVE:
        log.info('[test mode] %s to +91 %s: %s', message.kind, message.phone, message.values)
        return
    try:
        message.provider_id = send_template(message.phone, message.kind, message.values)
    except WhatsAppError as error:
        message.status, message.error = Status.FAILED, str(error)[:300]
        log.warning('Message %s failed: %s', pk, error)
    message.save(update_fields=['status', 'error', 'provider_id'])


def record_update(report):
    """Fast2SMS reports when a message is sent, delivered, read or failed."""
    ids = [str(report[name]) for name in ('request_id', 'message_id') if report.get(name)]
    status = str(report.get('status', '')).lower()
    if report.get('webhook_type') == 'incoming_message' or not ids or status not in Status.values:
        return
    found = WhatsAppMessage.objects.filter(provider_id__in=ids).first()
    if not found:
        return  # login codes are not kept, so their reports have no match
    order = [Status.QUEUED, Status.SENT, Status.DELIVERED, Status.READ]
    if status == Status.FAILED:
        found.status, found.error = Status.FAILED, str(report.get('status_description') or 'Failed')[:300]
    elif found.status in order and order.index(status) > order.index(found.status):
        found.status = status  # reports can arrive out of order
    found.save(update_fields=['status', 'error'])
