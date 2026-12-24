import hashlib
import hmac
import json
import re

from django.conf import settings
from django.core.cache import cache

from orders.models import Order

from .helpers import ShopTest


class PayInApp(ShopTest):
    def setUp(self):
        super().setUp()
        made = self.order('razorpay', 600)
        self.number = made['id']
        self.razorpay_order = made['razorpay']['order_id']
        self.page = self.api('POST', f'orders/{self.number}/pay/', status=200)['page'].replace('http://testserver', '')

    def options(self, extra=''):
        html = self.client.get(self.page + extra).content.decode()
        return json.loads(re.search(r'<script id="options"[^>]*>(.*?)</script>', html, re.S)[1]), html

    def back(self, signature=None):
        good = hmac.new(settings.RAZORPAY_KEY_SECRET.encode(), f'{self.razorpay_order}|pay_1'.encode(), hashlib.sha256).hexdigest()
        return self.client.post(f'{self.page}back/', {'razorpay_order_id': self.razorpay_order, 'razorpay_payment_id': 'pay_1', 'razorpay_signature': signature or good})

    def test_page_opens_inside_the_app(self):
        options, _ = self.options('?in=app&method=netbanking')
        self.assertTrue(options['redirect'] and options['webview_intent'])
        self.assertEqual(options['callback_url'], f'http://testserver{self.page}back/')
        self.assertEqual((options['prefill']['method'], options['config']['display']['sequence'][:2]), ('netbanking', ['netbanking', 'card']))
        self.assertEqual(options['config']['display']['hide'], [{'method': 'upi'}])  # paid in the browser
        options, _ = self.options('?method=upi')
        self.assertEqual((options['config']['display']['sequence'][0], options.get('redirect'), 'hide' in options['config']['display']), ('upi', None, False))
        self.assertNotIn('config', self.options('?in=app&method=<script>')[0])
        self.assertNotIn('redirect', self.options()[0])  # older versions of the app

    def test_paid(self):
        self.razorpay.pay(self.razorpay_order, 60000)
        from django.test import Client
        self.client = Client(enforce_csrf_checks=True)
        with self.captureOnCommitCallbacks(execute=True):
            answer = self.back()
        self.assertContains(answer, f'data-return="skandamartapp://payment?order={self.number}&amp;status=paid"')
        self.assertEqual(Order.objects.get(number=self.number).payment_status, 'paid')

    def test_not_paid(self):
        self.assertEqual(self.back('made-up').status_code, 400)
        answer = self.client.post(f'{self.page}back/', {'error[description]': 'No'})
        self.assertIn('failed', answer['Location'])
        options, html = self.options('?in=app&failed=')
        self.assertTrue('data-failed' in html and 'didn’t go through' in html and options['redirect'])
        self.assertEqual(Order.objects.get(number=self.number).status, 'awaiting_payment')
        self.assertEqual(self.client.post('/pay/made-up/back/').status_code, 410)


class Methods(ShopTest):
    def test_list_follows_the_account(self):
        class Answer:
            ok, status_code = True, 200
            data = {}
            def json(self):
                return self.data
        from unittest.mock import patch
        with patch('orders.razorpay.requests.request', return_value=Answer()) as ask:
            self.assertEqual(self.api('GET', 'payments/methods/', token=None)['methods'], ['upi', 'card', 'netbanking'])
            cache.clear()
            Answer.data = {'card': True, 'upi': True, 'netbanking': {'HDFC': 'HDFC Bank', 'SBIN': 'SBI'}, 'wallet': {'phonepe': True, 'mobikwik': False, 'new': True}, 'emi': False, 'paylater': []}
            for _ in range(2):
                self.assertEqual(self.api('GET', 'payments/methods/', token=None), {'methods': ['upi', 'card', 'netbanking', 'wallet'], 'wallets': ['PhonePe'], 'banks': 2})
            self.assertEqual(ask.call_count, 2)
            self.assertEqual(ask.call_args.kwargs['auth'][1], '')  # the secret isn't needed, so it isn't sent
