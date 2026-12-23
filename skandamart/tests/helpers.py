import hashlib
import hmac
import json
from io import BytesIO
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from accounts.models import Address, AuthToken, User
from catalog.models import Category, Product, ShopSettings, SubCategory

FAST = override_settings(
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'], SECURE_SSL_REDIRECT=False, RATE_LIMITS=True, WHATSAPP_IN_BACKGROUND=False, WHATSAPP_LIVE=False,
    RAZORPAY_KEY_ID='rzp_test_x', RAZORPAY_KEY_SECRET='key-secret', RAZORPAY_WEBHOOK_SECRET='hook-secret', EMAIL_HOST_NAME='test',
    STORAGES={'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'}, 'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}},
)


def picture(name='a.png', size=(2000, 1000)):
    out = BytesIO()
    Image.new('RGB', size, '#3B1466').save(out, 'PNG')
    return SimpleUploadedFile(name, out.getvalue(), 'image/png')


def sign(secret, message):
    return hmac.new(secret.encode(), message if isinstance(message, bytes) else message.encode(), hashlib.sha256).hexdigest()


class FakeRazorpay:
    """Stands in for Razorpay's servers."""

    def __init__(self):
        self.payments, self.calls, self.refund_status = {}, [], 'processed'

    def __call__(self, method, url, json=None, headers=None, **_):
        path = url.split('/v1/')[1]
        self.calls.append((method, path, json, headers))
        if path == 'orders':
            data = {'id': f'order_{len(self.calls)}', 'amount': json['amount']}
        elif path.endswith('/refund'):
            data = {'id': 'rfnd_1', 'status': self.refund_status}
        elif path.endswith('/capture'):
            data = {**self.payments[path.split('/')[1]], 'status': 'captured'}
        else:
            data = self.payments[path.split('/')[1]]
        return type('Answer', (), {'ok': True, 'status_code': 200, 'json': lambda self: data})()

    def pay(self, order_id, amount, payment_id='pay_1', status='captured'):
        self.payments[payment_id] = {'id': payment_id, 'order_id': order_id, 'amount': amount, 'currency': 'INR', 'status': status, 'method': 'upi'}


class ShopTest(TestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(FAST)
        self.category = Category.objects.create(name='Fashion')
        self.sub = SubCategory.objects.create(name='Kurtas', category=self.category)
        self.kurta = Product.objects.create(name='Blue kurta', sku='K1', category=self.category, subcategory=self.sub, price=300, mrp=500, stock=5, sizes=['M', 'L'])
        self.soap = Product.objects.create(name='Soap', sku='S1', category=self.category, price=100, mrp=100, stock=3)
        shop = ShopSettings.load()
        shop.cod_enabled = shop.online_enabled = True
        shop.save()
        self.user = User.objects.create_customer('9876543210', 'Asha Rao')
        self.address = Address.objects.create(user=self.user, name='Asha Rao', phone='9876543210', line1='12 MG Road', city='Bengaluru', state='Karnataka', pincode='560001', latitude='12.976700', longitude='77.601000')
        self.token = AuthToken.issue(self.user)
        self.razorpay = FakeRazorpay()
        self.enterContext(patch('orders.razorpay.requests.request', self.razorpay))

    def api(self, method, path, body=None, token=True, status=None, **extra):
        headers = {'Authorization': f'Bearer {self.token if token is True else token}'} if token else {}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.generic(method, f'/api/v1/{path}', json.dumps(body) if body is not None else '', 'application/json', headers=headers, **extra)
        if status:
            self.assertEqual(response.status_code, status, response.content)
        return response.json() if response.content else None

    def order(self, payment='cod', total=649, qty=2, status=201, **extra):
        return self.api('POST', 'orders/', {'lines': [{'id': 'blue-kurta', 'size': 'M', 'qty': qty}], 'address': self.address.pk, 'payment': payment, 'total': total, **extra}, status=status)
