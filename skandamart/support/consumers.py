"""
Live chat over WebSockets. One socket for a shopper and one for staff.

Every frame is JSON with a `type`. A message is saved before anyone is told about
it, so a lost connection never loses one: the browser fetches what it missed when
it connects again.
"""
import json
import logging
from collections import deque
from time import monotonic
from urllib.parse import urlsplit

from channels.db import database_sync_to_async as in_db
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.http import HttpRequest, parse_cookie
from django.utils import timezone

from accounts.models import AuthToken

from . import services

log = logging.getLogger('skandamart.chat')

LOGGED_OUT, REFUSED, TOO_MUCH = 4401, 4403, 4408
STAFF = 'chat.staff'
HERE = 70  # seconds. Browsers say they are still here every 25 seconds.


def shopper_group(user_id):
    return f'chat.shopper.{user_id}'


def is_id(value):
    return type(value) is int and 0 < value < 2 ** 63


class ChatSocket(AsyncWebsocketConsumer):
    actions = ()
    group = ''

    async def connect(self):
        self.headers = {name.decode('latin1').lower(): value.decode('latin1') for name, value in self.scope['headers']}
        self.cookies = parse_cookie(self.headers.get('cookie', ''))
        self.frames, self.typed_at = deque(maxlen=60), 0
        if not self.from_our_page():
            await self.close(REFUSED)
            return
        self.person = await in_db(self.find_person)()
        self.checked_at = monotonic()
        await self.accept()
        if not self.person:
            await self.close(LOGGED_OUT)  # after accepting, so that the browser can read the reason
            return
        self.group = self.group_name()
        # Join before reading the messages, so that none can slip in between.
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.start()

    def from_our_page(self):
        """Browsers send cookies from any website, so the page must be one of ours."""
        origin = self.headers.get('origin')
        return bool(origin) and urlsplit(origin).netloc.lower() == self.headers.get('host', '').lower()

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def still_allowed(self):
        """Logging out, blocking a customer or removing a team member also ends their open sockets."""
        if monotonic() - self.checked_at > 30:
            self.checked_at = monotonic()
            self.person = await in_db(self.find_person)()
        if not self.person:
            await self.close(LOGGED_OUT)
        return bool(self.person)

    async def receive(self, text_data=None, bytes_data=None):
        now = monotonic()
        if len(self.frames) == 60 and now - self.frames[0] < 10 or len(text_data or '') > 20_000:
            await self.close(TOO_MUCH)
            return
        self.frames.append(now)
        try:
            data = json.loads(text_data or '')
            action = data['type']
        except (ValueError, TypeError, KeyError, RecursionError):
            return
        if not isinstance(action, str) or action not in self.actions or not await self.still_allowed():
            return
        try:
            await getattr(self, f'on_{action}')(data)
        except services.ChatError as error:
            await self.reply('problem', ref=data.get('ref'), text=str(error))
        except Exception:
            log.exception('Chat %s failed', action)
            await self.reply('problem', ref=data.get('ref'), text='Something went wrong. Please try again.')

    async def reply(self, kind, **data):
        await self.send(text_data=json.dumps({'type': kind, **data}, ensure_ascii=False))

    async def tell(self, group, kind, **data):
        await self.channel_layer.group_send(group, {'type': 'push', 'data': {'type': kind, **data}})

    async def push(self, event):
        if await self.still_allowed():
            await self.send(text_data=json.dumps(event['data'], ensure_ascii=False))

    async def tell_message(self, message):
        """Shows a new message to both sides, in every window they have open."""
        shopper = message.chat_id
        self.typed_at = 0  # the next message can show “is typing” straight away
        await self.tell(shopper_group(shopper), 'message', message=services.message_data(message, False))
        await self.tell(STAFF, 'message', chat=shopper, name=self.person.name if not message.from_staff else '', message=services.message_data(message, True), waiting=await in_db(services.waiting)())

    def may_show_typing(self):
        now = monotonic()
        if now - self.typed_at < 1:
            return False
        self.typed_at = now
        return True


class ShopperSocket(ChatSocket):
    """/api/v1/chat/ws/, for the website (cookie) and the app (Authorization header)."""

    actions = ('send', 'read', 'typing', 'older', 'ping')

    def bearer(self):
        header = self.headers.get('authorization', '')
        return header[7:] if header.startswith('Bearer ') else ''

    def from_our_page(self):
        return bool(self.bearer()) or super().from_our_page()

    def find_person(self):
        token = self.bearer() or self.cookies.get(settings.CUSTOMER_COOKIE)
        found = token and AuthToken.objects.select_related('user').filter(digest=AuthToken.hash(token), expires_at__gt=timezone.now(), user__is_active=True).first()
        return found.user if found else None

    def group_name(self):
        return shopper_group(self.person.pk)

    async def start(self):
        await self.here()
        await self.reply('ready', online=await self.shop_online(), **await in_db(services.shopper_view)(self.person))

    async def here(self):
        await cache.aset(f'chat-here-{self.person.pk}', True, HERE)

    async def shop_online(self):
        return bool(await cache.aget('chat-shop-here'))

    async def disconnect(self, code):
        await super().disconnect(code)
        if self.group:
            await cache.adelete(f'chat-here-{self.group.rsplit(".", 1)[1]}')  # another open tab says so again within 25 seconds

    async def on_ping(self, data):
        await self.here()
        await self.reply('pong', online=await self.shop_online())

    async def on_send(self, data):
        message, is_new = await in_db(services.post)(self.person.pk, self.person, data.get('text'), data.get('ref'), from_staff=False)
        if not is_new:
            await self.reply('message', message=services.message_data(message, False))
            return
        await self.tell_message(message)
        if not await self.shop_online():
            await in_db(services.tell_away_staff)(message)

    async def on_read(self, data):
        if seen := await in_db(services.mark_seen)(self.person.pk, by_staff=False):
            await self.tell(self.group, 'read')
            await self.tell(STAFF, 'seen', chat=self.person.pk, upTo=seen)

    async def on_typing(self, data):
        if self.may_show_typing():
            await self.tell(STAFF, 'typing', chat=self.person.pk)

    async def on_older(self, data):
        if is_id(data.get('before')):
            await self.reply('older', **await in_db(services.older)(self.person.pk, data['before'], False))


class StaffSocket(ChatSocket):
    """/admin/chats/ws/, for everyone who can use the admin panel."""

    actions = ('list', 'open', 'older', 'send', 'read', 'typing', 'close', 'reopen', 'ping')

    def find_person(self):
        key = self.cookies.get(settings.SESSION_COOKIE_NAME)
        if not key:
            return None
        request = HttpRequest()
        request.session = SessionStore(key)
        user = get_user(request)  # also checks that the password has not changed since
        return user if user.is_authenticated and user.is_active and user.is_staff else None

    def group_name(self):
        return STAFF

    async def start(self):
        await self.reply('ready', waiting=await in_db(services.waiting)())

    async def on_ping(self, data):
        if data.get('active') is True:
            await cache.aset('chat-shop-here', True, HERE)
        here = is_id(data.get('chat')) and bool(await cache.aget(f'chat-here-{data["chat"]}'))
        await self.reply('pong', chat=data.get('chat'), here=here)

    async def on_list(self, data):
        await self.reply('list', **await in_db(services.chat_list)(data.get('show'), data.get('search') or '', data.get('limit')))

    async def on_open(self, data):
        if is_id(data.get('chat')):
            view = await in_db(services.staff_view)(data['chat'])
            await self.reply('thread', chat=data['chat'], here=bool(await cache.aget(f'chat-here-{data["chat"]}')), **view)

    async def on_older(self, data):
        if is_id(data.get('chat')) and is_id(data.get('before')):
            await self.reply('older', chat=data['chat'], **await in_db(services.older)(data['chat'], data['before'], True))

    async def on_send(self, data):
        if not is_id(data.get('chat')):
            return
        message, is_new = await in_db(services.post)(data['chat'], self.person, data.get('text'), data.get('ref'), from_staff=True)
        if not is_new:
            await self.reply('message', chat=data['chat'], message=services.message_data(message, True))
            return
        await self.tell_message(message)
        if not await cache.aget(f'chat-here-{data["chat"]}'):
            await in_db(services.tell_away_shopper)(message)

    async def on_read(self, data):
        if is_id(data.get('chat')) and (seen := await in_db(services.mark_seen)(data['chat'], by_staff=True)):
            await self.tell(shopper_group(data['chat']), 'seen', upTo=seen)
            await self.tell(STAFF, 'changed', chat=data['chat'], waiting=await in_db(services.waiting)())

    async def on_typing(self, data):
        if is_id(data.get('chat')) and self.may_show_typing():
            await self.tell(shopper_group(data['chat']), 'typing')

    async def on_close(self, data):
        await self.change(data, False)

    async def on_reopen(self, data):
        await self.change(data, True)

    async def change(self, data, is_open):
        if is_id(data.get('chat')) and await in_db(services.set_open)(data['chat'], is_open):
            await self.tell(STAFF, 'changed', chat=data['chat'], open=is_open, waiting=await in_db(services.waiting)())
