"""Deleting a customer's account. What the law makes the shop keep, its past orders and invoices, stays with the orders."""
from django.db import transaction
from django.db.models import Q

from .codes import CodeError
from .models import OneTimeCode, User


def unfinished_order(user):
    """An order that still needs this customer, or None."""
    waiting = Q(status__in=['awaiting_payment', 'new', 'packed', 'shipped']) | Q(payment_status__in=['refund_due', 'refunding']) | Q(return_request__status__in=['requested', 'received'])
    return user.orders.filter(waiting).first()


def check_can_leave(user):
    if user.is_staff:
        raise CodeError('This account also opens the admin panel. Ask the owner to remove it from the team first.', 409)
    if order := unfinished_order(user):
        raise CodeError(f'Order {order.number} isn’t finished yet. You can delete your account once it’s delivered, cancelled or refunded.', 409)


@transaction.atomic
def delete_account(user):
    user = User.objects.select_for_update().get(pk=user.pk)
    check_can_leave(user)
    from notifications.models import WhatsAppMessage

    OneTimeCode.objects.filter(target=user.phone).delete()
    WhatsAppMessage.objects.filter(Q(order__user=user) | Q(phone=user.phone)).update(phone='', values=[])
    if not user.orders.exists():
        user.delete()  # addresses, chat, notifications, phones and logins go with it
        return
    user.tokens.all().delete()
    user.addresses.all().delete()
    user.notices.all().delete()
    user.product_views.all().delete()
    if chat := getattr(user, 'chat', None):
        chat.delete()
    # The row stays so that the shop's orders have an owner, but nothing in it says who that was.
    user.phone, user.email, user.name, user.contact_email = None, f'deleted-{user.pk}@deleted.invalid', 'Deleted customer', ''
    user.is_active = user.keep_views = False
    user.set_unusable_password()
    user.save()
