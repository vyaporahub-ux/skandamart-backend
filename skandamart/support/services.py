"""The rules of the chat. The sockets in consumers.py only pass messages to these functions."""
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone

from accounts.codes import clean_phone
from accounts.models import User
from notifications.email import email_chat_reply, email_chat_waiting

from .models import Chat, Message

PAGE = 30
MAX_LENGTH = 2000
PER_MINUTE = 20


class ChatError(Exception):
    """A problem that can be shown to the person writing."""


def message_data(m, for_staff):
    data = {'id': m.pk, 'ref': m.ref, 'text': m.text, 'at': m.created_at.isoformat(), 'fromShop': m.from_staff}
    if for_staff and m.from_staff:
        data['by'] = m.author.name if m.author else ''  # shoppers don't see which person replied
    return data


def thread(chat, for_staff, before=None):
    """The latest messages, or the ones before a message, oldest first."""
    rows = chat.messages.select_related('author').order_by('-pk')
    if before:
        rows = rows.filter(pk__lt=before)
    rows = list(rows[:PAGE + 1])
    return {'messages': [message_data(m, for_staff) for m in reversed(rows[:PAGE])], 'more': len(rows) > PAGE}


def post(shopper_id, author, text, ref, from_staff):
    """Saves a message. Returns it, and whether it is new."""
    text = text.replace('\x00', '').strip() if isinstance(text, str) else ''
    if not text or not isinstance(ref, str) or not 8 <= len(ref) <= 40:
        raise ChatError('Write a message first.')
    if len(text) > MAX_LENGTH:
        raise ChatError(f'Keep each message under {MAX_LENGTH:,} characters.')
    if not User.objects.filter(pk=shopper_id, phone__isnull=False).exists():
        raise ChatError('This customer no longer exists.')
    Chat.objects.get_or_create(shopper_id=shopper_id)
    try:
        with transaction.atomic():
            chat = Chat.objects.select_for_update().get(pk=shopper_id)
            old = chat.messages.select_related('author').filter(ref=ref).first()
            if old:
                return old, False
            if settings.RATE_LIMITS and not from_staff and chat.messages.filter(from_staff=False, created_at__gt=timezone.now() - timedelta(minutes=1)).count() >= PER_MINUTE:
                raise ChatError('You’re sending messages very quickly. Wait a minute, then try again.')
            message = Message.objects.create(chat=chat, author=author, from_staff=from_staff, text=text, ref=ref)
            chat.is_open, chat.last_message_at = True, message.created_at
            # Whoever writes has seen everything before it.
            setattr(chat, 'staff_seen' if from_staff else 'shopper_seen', message.pk)
            chat.save()
    except IntegrityError:
        return Message.objects.select_related('author').get(chat_id=shopper_id, ref=ref), False
    return message, True


def mark_seen(shopper_id, by_staff):
    """Returns the newest message the other side wrote, if it had not been seen before."""
    field = 'staff_seen' if by_staff else 'shopper_seen'
    newest = Message.objects.filter(chat_id=shopper_id, from_staff=not by_staff).order_by('-pk').values_list('pk', flat=True).first()
    if newest and Chat.objects.filter(pk=shopper_id, **{f'{field}__lt': newest}).update(**{field: newest}):
        return newest
    return None


# --- For the shopper --------------------------------------------------------

def shopper_view(user):
    chat = Chat.objects.filter(pk=user.pk).first()
    if not chat:
        return {'messages': [], 'more': False, 'unread': 0, 'seen': 0}
    return {**thread(chat, False), 'unread': chat.messages.filter(from_staff=True, pk__gt=chat.shopper_seen).count(), 'seen': chat.staff_seen}


def older(shopper_id, before, for_staff):
    chat = Chat.objects.filter(pk=shopper_id).first()
    return thread(chat, for_staff, before) if chat else {'messages': [], 'more': False}


def tell_away_shopper(message):
    """Emails a reply to a shopper who has left, once until they come back and read it."""
    shopper = message.chat.shopper
    if shopper.contact_email and message.chat.messages.filter(from_staff=True, pk__gt=message.chat.shopper_seen).count() == 1:
        email_chat_reply(shopper, message.text)


# --- For the shop -----------------------------------------------------------

NOT_SEEN = Q(messages__from_staff=False, messages__pk__gt=F('staff_seen'))


def waiting():
    """How many chats have something that nobody at the shop has read."""
    return Chat.objects.filter(NOT_SEEN).distinct().count()


def tell_away_staff(message):
    """Emails the owner about a new message while nobody has the admin panel open, once until it is read."""
    if message.chat.messages.filter(from_staff=False, pk__gt=message.chat.staff_seen).count() == 1:
        for owner in User.objects.filter(is_superuser=True, is_active=True, email__isnull=False):
            email_chat_waiting(owner, message.author, message.text)


def chat_list(show='open', search='', limit=50):
    latest = Message.objects.filter(chat=OuterRef('pk')).order_by('-pk')
    rows = Chat.objects.filter(last_message_at__isnull=False).select_related('shopper')
    if show in ('open', 'closed'):
        rows = rows.filter(is_open=show == 'open')
    if search := str(search).strip()[:60]:
        digits = ''.join(c for c in search if c.isdigit())
        match = Q(shopper__name__icontains=search)
        if digits:
            match |= Q(shopper__phone__contains=clean_phone(digits) or digits)
        rows = rows.filter(match)
    limit = min(max(limit, 1), 500) if type(limit) is int else 50
    rows = list(rows.annotate(
        unread=Count('messages', filter=NOT_SEEN), last_text=Subquery(latest.values('text')[:1]), last_from_staff=Subquery(latest.values('from_staff')[:1]),
    ).order_by('-last_message_at')[:limit + 1])
    return {
        'chats': [{
            'id': c.pk, 'name': c.shopper.name, 'phone': c.shopper.phone, 'unread': c.unread, 'text': c.last_text[:120],
            'fromShop': bool(c.last_from_staff), 'at': c.last_message_at.isoformat(),
        } for c in rows[:limit]],
        'more': len(rows) > limit,
    }


def staff_view(shopper_id):
    shopper = User.objects.filter(pk=shopper_id, phone__isnull=False).first()
    if not shopper:
        raise ChatError('This customer no longer exists.')
    chat = Chat.objects.filter(pk=shopper_id).first()
    return {
        'customer': {
            'id': shopper.pk, 'name': shopper.name, 'phone': shopper.phone, 'hasEmail': bool(shopper.contact_email), 'url': reverse('panel:customer', args=[shopper.pk]),
            'orders': [{'number': o.number, 'status': o.get_status_display(), 'url': reverse('panel:order', args=[o.number])} for o in shopper.orders.order_by('-pk')[:3]],
        },
        'open': chat.is_open if chat else True, 'started': bool(chat and chat.last_message_at), 'seen': chat.shopper_seen if chat else 0,
        **(thread(chat, True) if chat else {'messages': [], 'more': False}),
    }


def set_open(shopper_id, is_open):
    return bool(Chat.objects.filter(pk=shopper_id).update(is_open=is_open))
