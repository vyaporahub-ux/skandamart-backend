import json
from datetime import timedelta
from unittest.mock import patch

from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.core import mail
from django.core.cache import cache
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from accounts.models import AuthToken, User
from skandamart.asgi import application
from support import services
from support.models import Chat, Message

from .helpers import FAST


class Socket:
    """A browser window."""

    def __init__(self, path, **headers):
        headers = {'host': 'shop.test', 'origin': 'https://shop.test', **headers}
        self.link = WebsocketCommunicator(application, path, headers=[(k.encode(), v.encode()) for k, v in headers.items() if v])

    async def open(self):
        connected, code = await self.link.connect()
        return connected or code

    async def send(self, kind, **data):
        await self.link.send_json_to({'type': kind, **data})

    async def get(self, kind):
        """The next event of this kind. Others that arrive before it are skipped."""
        while True:
            event = await self.link.receive_json_from(timeout=3)
            if event['type'] == kind:
                return event

    async def closed_with(self):
        while True:
            event = await self.link.receive_output(timeout=3)
            if event['type'] == 'websocket.close':
                return event['code']


class ChatTest(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(FAST)
        self.asha = User.objects.create_customer('9876543210', 'Asha Rao')
        self.ravi = User.objects.create_customer('9876543211', 'Ravi')
        self.owner = User.objects.create_superuser('owner@example.in', 'plum-arch-saree-9', name='Satya')

    async def shopper(self, user=None, **headers):
        self.token = await sync_to_async(AuthToken.issue)(user or self.asha)
        socket = Socket('/api/v1/chat/ws/', **{'cookie': f'sm_session={self.token}', **headers})
        self.assertIs(await socket.open(), True)
        return socket, await socket.get('ready')

    async def staff(self, user=None):
        client = Client()
        await sync_to_async(client.force_login)(user or self.owner)
        self.session = client.cookies['sm_admin'].value
        socket = Socket('/admin/chats/ws/', cookie=f'sm_admin={self.session}')
        self.assertIs(await socket.open(), True)
        return socket, await socket.get('ready')

    async def test_conversation(self):
        shop, ready = await self.staff()
        self.assertEqual(ready['waiting'], 0)
        await shop.send('ping', active=True)
        await shop.get('pong')
        asha, ready = await self.shopper()
        self.assertEqual((ready['messages'], ready['online']), ([], True))
        ravi, _ = await self.shopper(self.ravi)

        await asha.send('send', ref='ref-00001', text='  Is the kurta in stock? <b>  ')
        mine = (await asha.get('message'))['message']
        self.assertEqual((mine['text'], mine['fromShop'], mine['ref']), ('Is the kurta in stock? <b>', False, 'ref-00001'))
        seen = await shop.get('message')
        self.assertEqual((seen['chat'], seen['name'], seen['waiting']), (self.asha.pk, 'Asha Rao', 1))
        await shop.send('list', show='open', search='98765 43210')
        row = (await shop.get('list'))['chats'][0]
        self.assertEqual((row['name'], row['unread']), ('Asha Rao', 1))

        await shop.send('open', chat=self.asha.pk)
        thread = await shop.get('thread')
        self.assertEqual((thread['here'], len(thread['messages'])), (True, 1))
        await shop.send('read', chat=self.asha.pk)
        self.assertEqual((await asha.get('seen'))['upTo'], mine['id'])
        self.assertEqual((await shop.get('changed'))['waiting'], 0)
        await shop.send('typing', chat=self.asha.pk)
        await asha.get('typing')
        await asha.send('typing')
        self.assertEqual((await shop.get('typing'))['chat'], self.asha.pk)
        await shop.send('send', chat=self.asha.pk, ref='ref-00002', text='Yes')
        answer = (await asha.get('message'))['message']
        self.assertEqual((answer['text'], answer['fromShop']), ('Yes', True))
        self.assertNotIn('by', answer)
        self.assertEqual((await shop.get('message'))['message']['by'], 'Satya')
        await asha.send('read')
        self.assertEqual((await shop.get('seen'))['upTo'], answer['id'])
        # Nobody else hears any of it
        self.assertTrue(await ravi.link.receive_nothing())
        self.assertEqual(mail.outbox, [])

        await shop.send('close', chat=self.asha.pk)
        self.assertIs((await shop.get('changed'))['open'], False)
        await asha.send('send', ref='ref-00003', text='One more thing')
        await asha.get('message')
        self.assertTrue((await Chat.objects.aget(pk=self.asha.pk)).is_open)

    async def test_lost_connection(self):
        asha, _ = await self.shopper()
        for _ in range(2):
            await asha.send('send', ref='same-ref-1', text='Hello')
            self.assertEqual((await asha.get('message'))['message']['text'], 'Hello')
        self.assertEqual(await Message.objects.acount(), 1)
        await asha.link.disconnect()
        shop, ready = await self.staff()
        self.assertEqual(ready['waiting'], 1)
        await shop.send('send', chat=self.asha.pk, ref='reply-001', text='Hi')
        await shop.get('message')
        _, ready = await self.shopper()
        self.assertEqual(([m['text'] for m in ready['messages']], ready['unread']), (['Hello', 'Hi'], 1))

    @override_settings(RATE_LIMITS=False)
    async def test_older_messages(self):
        for n in range(35):
            await sync_to_async(services.post)(self.asha.pk, self.asha, f'Message {n}', f'number-{n}', False)
        asha, ready = await self.shopper()
        self.assertEqual((ready['messages'][0]['text'], ready['more']), ('Message 5', True))
        await asha.send('older', before=ready['messages'][0]['id'])
        older = await asha.get('older')
        self.assertEqual(([m['text'] for m in older['messages']][::4], older['more']), (['Message 0', 'Message 4'], False))

    async def test_who_may_connect(self):
        await self.shopper()
        cookie = f'sm_session={self.token}'
        self.assertEqual(await Socket('/api/v1/chat/ws/', cookie=cookie, origin='https://evil.test').open(), 4403)
        self.assertEqual(await Socket('/api/v1/chat/ws/', cookie=cookie, origin='').open(), 4403)
        app = Socket('/api/v1/chat/ws/', authorization=f'Bearer {self.token}', origin='')
        self.assertIs(await app.open(), True)
        await app.get('ready')
        for path, sent in (('/api/v1/chat/ws/', ''), ('/api/v1/chat/ws/', 'sm_session=wrong'), ('/admin/chats/ws/', cookie), ('/admin/chats/ws/', 'sm_admin=wrong')):
            socket = Socket(path, cookie=sent)
            await socket.open()
            self.assertEqual(await socket.closed_with(), 4401)
        client = Client()
        await sync_to_async(client.force_login)(self.asha)  # a real session, but not staff
        socket = Socket('/admin/chats/ws/', cookie=f'sm_admin={client.cookies["sm_admin"].value}')
        await socket.open()
        self.assertEqual(await socket.closed_with(), 4401)

    async def test_access_ends(self):
        asha, _ = await self.shopper()
        shop, _ = await self.staff()
        await AuthToken.objects.all().adelete()
        await User.objects.filter(pk=self.owner.pk).aupdate(is_active=False)
        with patch('support.consumers.monotonic', return_value=10 ** 9):
            await asha.send('send', ref='ref-00001', text='Still here?')
            self.assertEqual(await asha.closed_with(), 4401)
            await shop.send('list')
            self.assertEqual(await shop.closed_with(), 4401)
        self.assertEqual(await Message.objects.acount(), 0)

    async def test_bad_input(self):
        asha, _ = await self.shopper()
        for text in ('', '   ', 'x' * 2001, None, 5, ['a']):
            await asha.send('send', ref='ref-00001', text=text)
            self.assertEqual((await asha.get('problem'))['ref'], 'ref-00001')
        for ref in (None, 'short', 'x' * 41, 7):
            await asha.send('send', ref=ref, text='Hi')
            await asha.get('problem')
        for frame in ('no', '[]', '5', 'null', '{"type": 1}', '{"type": "close"}', '{"type": "connect"}', '{"type": "older", "before": "x"}', '[' * 5000):
            await asha.link.send_to(text_data=frame)
        await asha.send('ping')
        await asha.get('pong')  # still working
        shop, _ = await self.staff()
        for chat in (None, 'x', 0, True, 2 ** 70):
            await shop.send('open', chat=chat)
        await shop.send('open', chat=10 ** 6)
        await shop.get('problem')
        await shop.send('send', chat=self.owner.pk, ref='ref-00009', text='To myself')
        await shop.get('problem')
        self.assertEqual(await Message.objects.acount(), 0)
        await asha.link.send_to(text_data=json.dumps({'type': 'send', 'text': 'x' * 30_000}))
        self.assertEqual(await asha.closed_with(), 4408)

    async def test_flooding(self):
        def write(n):
            return services.post(self.asha.pk, self.asha, 'Hi', f'flood-{n:03}', False)
        for n in range(services.PER_MINUTE):
            await sync_to_async(write)(n)
        with self.assertRaises(services.ChatError):
            await sync_to_async(write)(99)
        await Message.objects.all().aupdate(created_at=timezone.now() - timedelta(minutes=2))
        await sync_to_async(write)(100)

    @override_settings(SITE_URL='https://shop.test')
    async def test_emails_when_away(self):
        await User.objects.filter(pk=self.asha.pk).aupdate(contact_email='asha@example.in')
        asha, _ = await self.shopper()
        for n in range(2):  # nobody has the admin panel open: one email, not two
            await asha.send('send', ref=f'ref-0000{n}', text=f'Question {n}')
            await asha.get('message')
        await asha.send('ping')
        await asha.get('pong')
        self.assertEqual([m.to for m in mail.outbox], [['owner@example.in']])
        self.assertIn(f'https://shop.test/admin/chats/?customer={self.asha.pk}', mail.outbox[0].body)
        await asha.link.disconnect()
        shop, _ = await self.staff()
        for n in range(2):
            await shop.send('send', chat=self.asha.pk, ref=f'ans-0000{n}', text=f'Answer {n}')
            await shop.get('message')
        await shop.send('ping')
        await shop.get('pong')
        self.assertEqual([m.to for m in mail.outbox][1:], [['asha@example.in']])
        self.assertIn('Answer 0', mail.outbox[1].body)
