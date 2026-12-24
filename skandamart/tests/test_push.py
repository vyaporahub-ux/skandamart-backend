import json
import os
import subprocess
from datetime import timedelta
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import override_settings

from accounts.models import AuthToken, User
from catalog.models import Product
from notifications import firebase, push
from notifications.models import Device, PushMessage
from orders import services
from orders.models import Order

from .helpers import ShopTest

PHONE = 'fAkE-token:' + 'x' * 140
PRODUCT = {'name': 'Puzzle Cube – Smooth | Boardoria', 'sku': 'P1', 'price': '40', 'mrp': '80', 'stock': '5', 'is_active': 'on', 'is_returnable': 'on'}


def key_text():
    pem = subprocess.run(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048'], capture_output=True, text=True, check=True).stdout
    return json.dumps({'type': 'service_account', 'project_id': 'skanda-mart', 'private_key': pem, 'client_email': 'x@skanda-mart.iam.gserviceaccount.com', 'token_uri': 'https://oauth2.googleapis.com/token'})


class FakeFirebase:
    """Stands in for Google's servers."""

    def __init__(self):
        self.sent, self.status, self.code = [], 200, ''

    def __call__(self, url, json=None, headers=None, **_):
        self.sent.append(json['message'])
        self.url, self.headers, self.only_check = url, headers, json['validate_only']
        data = {'name': 'projects/skanda-mart/messages/1'} if self.status == 200 else {'error': {'message': 'No', 'status': 'X', 'details': [{'errorCode': self.code}]}}
        status = self.status
        return type('Answer', (), {'ok': status == 200, 'status_code': status, 'json': lambda self: data})()


class PushTest(ShopTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.key = key_text()

    def setUp(self):
        super().setUp()
        self.firebase = FakeFirebase()
        self.enterContext(override_settings(FIREBASE_CREDENTIALS=self.key))
        self.enterContext(patch('notifications.firebase.requests.post', self.firebase))
        self.google = patch('google.auth.transport.requests.Request.__call__', return_value=type('Answer', (), {'status': 200, 'headers': {}, 'data': b'{"access_token": "google-token", "expires_in": 3600}'})())
        self.google_calls = self.enterContext(self.google)
        firebase._loaded.clear()

    def order(self, payment='cod', total=600, **extra):
        return super().order(payment, total, **extra)

    def titles(self):
        return [m['notification']['title'] for m in self.firebase.sent]

    def follow(self, token=PHONE):
        self.api('PUT', 'me/device/', {'token': token}, status=200)

    def step(self, action, *args, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return action(*args, **kwargs)


class OrderNotifications(PushTest):
    def test_every_stage(self):
        self.follow()
        number = self.order()['id']
        order = Order.objects.get(number=number)
        self.step(services.change_status, order.pk, 'packed', 'Owner')
        self.step(services.change_status, order.pk, 'shipped', 'Owner', courier='Delhivery', tracking='D123')
        self.step(services.change_status, order.pk, 'delivered', 'Owner')
        self.api('POST', f'orders/{number}/return/', {'reason': 'It arrived damaged'}, status=200)
        self.step(services.change_return, order.pk, 'received', 'Owner')
        self.step(services.change_return, order.pk, 'refunded', 'Owner')
        self.step(services.refund, order.pk, 'Owner')
        self.assertEqual(self.titles(), [
            'Your order is placed', 'Your order is packed', 'Your order is on its way', 'Your order is delivered',
            'We’ve got your return request', 'Your return has reached us', 'Your return is approved', 'Your refund is on its way',
        ])
        packed, shipped = self.firebase.sent[1:3]
        self.assertEqual(packed['token'], PHONE)
        self.assertEqual(packed['data'], {'path': f'/orders/{number}', 'kind': 'order_packed', 'tag': number})
        self.assertEqual(packed['android']['notification'], {'channel_id': 'orders', 'tag': number})
        self.assertIn('Delhivery, tracking number D123', shipped['notification']['body'])
        self.assertIn('/projects/skanda-mart/messages:send', self.firebase.url)
        self.assertEqual(self.firebase.headers['Authorization'], 'Bearer google-token')
        self.assertEqual(self.google_calls.call_count, 1)  # one Google login serves them all
        for message in self.firebase.sent:
            self.assertTrue(all(isinstance(v, str) for v in message['data'].values()))

    def test_cancelled_declined_and_unpaid(self):
        self.follow()
        self.api('POST', f'orders/{self.order()["id"]}/cancel/', {'reason': 'I ordered by mistake'}, status=200)
        self.assertEqual(self.titles()[-1], 'Your order is cancelled')
        self.assertNotIn('refund', self.firebase.sent[-1]['notification']['body'])
        self.order('razorpay')
        Order.objects.filter(status='awaiting_payment').update(created_at='2026-01-01T00:00:00Z')
        self.step(services.release_unpaid_orders)
        self.assertEqual(self.titles()[-1], 'Your order wasn’t paid')

    def test_only_the_shoppers_own_phones(self):
        self.follow()
        other = User.objects.create_customer('9123456780', 'Ravi')
        Device.objects.create(login=AuthToken.objects.create(user=other, digest='x' * 64, expires_at='2030-01-01T00:00:00Z'), token='other' * 10)
        self.order()
        self.assertEqual([m['token'] for m in self.firebase.sent], [PHONE])

    def test_logging_out_and_changing_account(self):
        self.follow()
        self.follow('new-' + PHONE)
        self.assertEqual(Device.objects.get().token, 'new-' + PHONE)
        self.api('POST', 'auth/logout/', {})
        self.assertFalse(Device.objects.exists())
        self.token = AuthToken.issue(self.user)
        self.order()
        self.assertEqual(self.firebase.sent, [])

    def test_needs_a_login_and_a_token(self):
        self.api('PUT', 'me/device/', {'token': PHONE}, token=False, status=401)
        self.api('PUT', 'me/device/', {'token': 'short'}, status=400)

    def test_app_removed_from_the_phone(self):
        self.follow()
        self.firebase.status, self.firebase.code = 404, 'UNREGISTERED'
        self.order()
        self.assertFalse(Device.objects.exists())

    def test_failed_messages_are_tried_again(self):
        self.follow()
        self.firebase.status, self.firebase.code = 503, 'UNAVAILABLE'
        self.order()
        message = PushMessage.objects.get()
        self.assertEqual((message.status, message.attempts), ('failed', 1))
        PushMessage.objects.update(created_at=message.created_at - timedelta(minutes=5))
        self.firebase.status = 200
        call_command('send_whatsapp_messages', verbosity=0, stdout=open(os.devnull, 'w'))
        self.assertEqual(PushMessage.objects.get().status, 'sent')

    def test_a_wrong_message_is_not_tried_again(self):
        self.follow()
        self.firebase.status, self.firebase.code = 400, 'INVALID_ARGUMENT'
        self.order()
        self.assertEqual(PushMessage.objects.get().attempts, push.MAX_ATTEMPTS)

    def test_a_bad_key_does_not_stop_orders(self):
        self.follow()
        with override_settings(FIREBASE_CREDENTIALS='missing.json'):
            self.order()
        self.assertIn('can’t be read', PushMessage.objects.get().error)
        with override_settings(FIREBASE_CREDENTIALS='{"type": "x"}'), self.assertRaisesMessage(firebase.PushError, 'isn’t a service account key'):
            firebase.credentials()

    def test_long_names(self):
        self.kurta.name = 'K' * 120
        self.kurta.save()
        self.follow()
        order = Order.objects.get(number=self.order()['id'])
        self.step(services.change_status, order.pk, 'packed', 'Owner')
        self.assertLess(len(json.dumps(self.firebase.sent[-1])), 4096)


class NewProducts(PushTest):
    def setUp(self):
        super().setUp()
        Product.objects.update(announced_at='2026-01-01T00:00:00Z')
        self.owner = User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner')
        self.client.force_login(self.owner)

    def save(self, pk=None, **values):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'/admin/products/{pk}/' if pk else '/admin/products/new/', {**PRODUCT, 'category': self.category.pk, **values})
        self.assertEqual(response.status_code, 302, response.content[-3000:] if response.status_code != 302 else '')
        return Product.objects.get(sku='P1')

    def test_everyone_is_told_once(self):
        product = self.save(announce='on')
        message, = self.firebase.sent
        self.assertEqual(message['topic'], 'new-products')
        self.assertEqual(message['notification'], {'title': 'New in Fashion', 'body': 'Puzzle Cube for ₹40, 50% off'})
        self.assertEqual(message['data']['path'], f'/product/{product.slug}')
        self.save(product.pk, slug=product.slug, announce='on')
        self.assertEqual(len(self.firebase.sent), 1)
        self.assertNotContains(self.client.get(f'/admin/products/{product.pk}/'), 'name="announce"')

    def test_hidden_products_wait_until_they_show(self):
        product = self.save(announce='on', is_active='')
        self.assertEqual(self.firebase.sent, [])
        page = self.client.get(f'/admin/products/{product.pk}/')
        self.assertTrue(page.context['form']['announce'].value())
        self.save(product.pk, slug=product.slug, announce='on')
        self.assertEqual(len(self.firebase.sent), 1)

    def test_it_can_be_turned_off(self):
        self.assertTrue(self.client.get('/admin/products/new/').context['form']['announce'].value())
        product = self.save()
        self.assertEqual(self.firebase.sent, [])
        self.assertFalse(self.client.get(f'/admin/products/{product.pk}/').context['form']['announce'].value())

    def test_picture_needs_https(self):
        message = PushMessage(kind='new_product', title='a', body='b', path='/product/a', topic='new-products', image='https://x.in/a.webp')
        self.assertEqual(push.as_firebase(message)['notification']['image'], 'https://x.in/a.webp')


class Checking(PushTest):
    def test_command(self):
        self.follow()
        with open(os.devnull, 'w') as out:
            call_command('check_firebase', stdout=out)
            self.assertTrue(self.firebase.only_check)
            call_command('check_firebase', to='9876543210', stdout=out)
            self.assertFalse(self.firebase.only_check)
            self.assertEqual(self.firebase.sent[-1]['token'], PHONE)
            self.assertRaises(CommandError, call_command, 'check_firebase', to='9999999999', stdout=out)
            with override_settings(FIREBASE_CREDENTIALS=''):
                self.assertRaises(CommandError, call_command, 'check_firebase', stdout=out)
