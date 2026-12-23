import json
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from accounts.models import Address, OneTimeCode, User
from catalog.models import Product, ShopSettings
from notifications.models import WhatsAppMessage
from orders.models import Coupon, Order

from .helpers import ShopTest, sign


class LoginTest(ShopTest):
    def code_for(self, phone):
        with patch('api.views.send_login_code') as send:
            self.api('POST', 'auth/otp/send/', {'phone': phone}, token=None, status=200)
        return send.call_args.args[1]

    def test_new_shopper_is_asked_for_a_name(self):
        code = self.code_for('+91 91234 56789')
        body = self.api('POST', 'auth/otp/verify/', {'phone': '9123456789', 'code': code, 'client': 'app'}, token=None, status=200)
        self.assertTrue(body['isNew'])
        self.api('PATCH', 'me/', {'name': ' '}, token=body['token'], status=400)
        self.api('PATCH', 'me/', {'name': 'Ravi', 'phone': '9000000000', 'is_staff': True}, token=body['token'], status=200)
        user = User.objects.get(name='Ravi')
        self.assertEqual((user.phone, user.is_staff), ('9123456789', False))
        self.assertNotIn(code, str(OneTimeCode.objects.values()))

    def test_website_gets_a_cookie_that_scripts_cannot_read(self):
        code = self.code_for('9876543210')
        body = self.api('POST', 'auth/otp/verify/', {'phone': '9876543210', 'code': code}, token=None, status=200)
        self.assertNotIn('token', body)
        self.assertFalse(body['isNew'])
        self.assertTrue(self.client.cookies[settings.CUSTOMER_COOKIE]['httponly'])
        self.assertEqual(self.api('GET', 'me/', token=None, status=200)['name'], 'Asha Rao')
        self.api('POST', 'auth/logout/', token=None, status=200)
        self.api('GET', 'me/', token=None, status=401)

    def test_code_works_once_and_guesses_are_limited(self):
        code = self.code_for('9123456789')
        self.api('POST', 'auth/otp/send/', {'phone': '9123456789'}, token=None, status=429)
        wrong = '000000' if code != '000000' else '111111'
        for expected in (400, 400, 400, 400, 400, 429):
            self.api('POST', 'auth/otp/verify/', {'phone': '9123456789', 'code': wrong}, token=None, status=expected)
        self.api('POST', 'auth/otp/verify/', {'phone': '9123456789', 'code': code}, token=None, status=429)
        OneTimeCode.objects.update(sent_at=timezone.now() - timedelta(minutes=1))
        code = self.code_for('9123456789')
        self.api('POST', 'auth/otp/verify/', {'phone': '9123456789', 'code': code}, token=None, status=200)
        self.api('POST', 'auth/otp/verify/', {'phone': '9123456789', 'code': code}, token=None, status=400)

    def test_blocked_shopper_is_logged_out(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.api('GET', 'me/', status=401)

    def test_bad_input_is_not_a_crash(self):
        for body in ({}, {'phone': None}, {'phone': ['x']}, {'phone': '12'}):
            self.api('POST', 'auth/otp/send/', body, token=None, status=400)
        self.api('POST', 'auth/otp/verify/', {'phone': 'x', 'code': '1'}, token=None, status=400)


class CatalogTest(ShopTest):
    def test_catalog_and_filters(self):
        self.assertEqual(len(self.api('GET', 'catalog/', status=200)['products']), 2)
        with self.captureOnCommitCallbacks(execute=True):
            self.soap.is_active = False
            self.soap.save()
        self.assertEqual([p['id'] for p in self.api('GET', 'catalog/')['products']], ['blue-kurta'])
        self.assertEqual(self.api('GET', 'products/?search=kurta&category=fashion&subcategory=kurtas&max_price=400&sort=price')['count'], 1)
        self.assertEqual(self.api('GET', 'products/?max_price=99999999999999999999&page_size=1')['count'], 1)
        self.api('GET', 'products/soap/', status=404)

    def test_unchanged_catalog_is_not_sent_again(self):
        tag = self.client.get('/api/v1/catalog/').headers['ETag']
        self.assertEqual(self.client.get('/api/v1/catalog/', headers={'If-None-Match': tag}).status_code, 304)


class AddressTest(ShopTest):
    new = {'name': 'Asha', 'phone': '9876543210', 'line1': '4 Lake View', 'city': 'Mysuru', 'state': 'Karnataka', 'pincode': '570001'}

    def test_location_is_saved(self):
        made = self.api('POST', 'addresses/', {**self.new, 'latitude': 12.29581234567, 'longitude': 76.6393805, 'isDefault': True}, status=201)
        self.assertEqual((made['latitude'], made['isDefault']), (12.295812, True))
        self.assertEqual(Address.objects.filter(is_default=True).count(), 1)
        self.api('POST', 'addresses/', {**self.new, 'latitude': 12.2}, status=400)
        self.api('POST', 'addresses/', {**self.new, 'latitude': 120, 'longitude': 76}, status=400)
        self.api('POST', 'addresses/', {**self.new, 'pincode': '12'}, status=400)
        self.api('DELETE', f'addresses/{made["id"]}/', status=204)
        self.address.refresh_from_db()
        self.assertTrue(self.address.is_default)

    def test_other_people_cannot_see_or_use_it(self):
        self.user = User.objects.create_customer('9000000001')
        from accounts.models import AuthToken
        self.token = AuthToken.issue(self.user)
        self.assertEqual(self.api('GET', 'addresses/'), [])
        self.api('PATCH', f'addresses/{self.address.pk}/', {'city': 'X city'}, status=404)
        self.order(status=400)


class OrderTest(ShopTest):
    def test_cash_on_delivery(self):
        number = self.order(total=600, qty=2, clientRef='abcdefgh-1')['id']
        self.assertEqual(self.order(total=600, qty=2, clientRef='abcdefgh-1')['id'], number)
        order = Order.objects.get()
        self.kurta.refresh_from_db()
        self.assertEqual((order.status, order.payment_status, order.total, self.kurta.stock), ('new', 'pending', 600, 3))
        self.assertEqual(str(order.latitude), '12.976700')
        self.assertEqual(WhatsAppMessage.objects.get().values, ['Asha', number, '₹600'])
        self.assertEqual(self.api('GET', 'orders/')['results'][0]['id'], number)

    def test_finding_orders(self):
        number = self.order(total=600)['id']
        found = lambda query: [o['id'] for o in self.api('GET', f'orders/?{query}', status=200)['results']]  # noqa: E731
        for query in ('', 'show=&search=', 'show=open', 'search=blue+kurta', f'search={number.lower()}', 'show=nonsense'):
            self.assertEqual(found(query), [number], query)
        for query in ('show=delivered', 'show=cancelled', 'show=returned', 'search=lamp'):
            self.assertEqual(found(query), [], query)

    def test_price_comes_from_the_shop(self):
        body = self.order(total=1, status=409)
        self.assertEqual(body['quote']['total'], 600)
        self.assertEqual(Order.objects.count(), 0)

    def test_stock_size_and_coupon(self):
        self.order(qty=6, total=1800, status=409)
        self.api('POST', 'cart/quote/', {'lines': [{'id': 'blue-kurta', 'size': 'XXL', 'qty': 1}]}, status=409)
        self.api('POST', 'cart/quote/', {'lines': [{'id': 'blue-kurta', 'size': 'M', 'qty': -1}]}, status=400)
        Coupon.objects.create(code='TEN', value=10, limit=1)
        quote = self.api('POST', 'cart/quote/', {'lines': [{'id': 'blue-kurta', 'size': 'M', 'qty': 1}, {'id': 'soap', 'qty': 1}], 'coupon': 'ten'}, status=200)
        self.assertEqual(quote, {'subtotal': 400, 'discount': 40, 'coupon': 'TEN', 'delivery': 49, 'total': 409})
        self.order(total=540, coupon='ten')
        self.order(total=270, qty=1, coupon='ten', status=400)

    def test_payment_choices_can_be_off(self):
        ShopSettings.objects.update(cod_enabled=False, online_enabled=False)
        from django.core.cache import cache
        cache.clear()
        self.order('cod', 600, status=403)
        self.order('razorpay', 600, status=403)

    def test_needs_login_and_own_order(self):
        number = self.order(total=600)['id']
        self.api('GET', f'orders/{number}/', token=None, status=401)
        from accounts.models import AuthToken
        other = AuthToken.issue(User.objects.create_customer('9000000001'))
        self.api('GET', f'orders/{number}/', token=other, status=404)
        self.api('POST', f'orders/{number}/pay/', token=other, status=404)


class RazorpayTest(ShopTest):
    def start(self):
        body = self.order('razorpay', 600)
        self.assertEqual((body['status'], body['razorpay']['amount']), ('awaiting_payment', 60000))
        self.assertNotIn('key-secret', json.dumps(body))
        return body['id'], body['razorpay']['order_id']

    def done(self, razorpay_order, status, signature=None, token=True):
        return self.api('POST', 'payments/razorpay/done/', {'razorpay_order_id': razorpay_order, 'razorpay_payment_id': 'pay_1', 'razorpay_signature': signature or sign('key-secret', f'{razorpay_order}|pay_1')}, token=token, status=status)

    def hook(self, event, payload, event_id='evt_1', secret='hook-secret'):
        body = json.dumps({'event': event, 'payload': payload})
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post('/api/v1/webhooks/razorpay/', body, 'application/json', headers={'X-Razorpay-Signature': sign(secret, body), 'X-Razorpay-Event-Id': event_id}).status_code

    def test_paid_order(self):
        number, rp = self.start()
        self.assertEqual(WhatsAppMessage.objects.count(), 0)
        self.done(rp, 400, 'wrong')
        self.razorpay.pay(rp, 60000, status='authorized')
        self.assertEqual(self.done(rp, 200)['payment'], 'paid')
        self.assertTrue(any(c[1] == 'payments/pay_1/capture' for c in self.razorpay.calls))
        self.done(rp, 200)
        self.assertEqual(self.hook('payment.captured', {'payment': {'entity': {'id': 'pay_1', 'order_id': rp}}}), 200)
        order = Order.objects.get()
        self.assertEqual((order.status, order.payment_status, order.events.count(), WhatsAppMessage.objects.count()), ('new', 'paid', 2, 1))

    def test_amount_must_match(self):
        _, rp = self.start()
        self.razorpay.pay(rp, 100)
        self.done(rp, 402)
        self.assertEqual(Order.objects.get().status, 'awaiting_payment')

    def test_webhook_alone_is_enough_and_must_be_signed(self):
        _, rp = self.start()
        self.razorpay.pay(rp, 60000)
        payload = {'payment': {'entity': {'id': 'pay_1', 'order_id': rp}}}
        self.assertEqual(self.hook('payment.captured', payload, secret='bad'), 400)
        self.assertEqual(self.hook('payment.captured', payload), 200)
        self.assertEqual(Order.objects.get().payment_status, 'paid')

    def test_unpaid_order_releases_stock_and_late_payment_is_refunded(self):
        Coupon.objects.create(code='TEN', value=10)
        rp = self.order('razorpay', 540, coupon='TEN')['razorpay']['order_id']
        Order.objects.update(created_at=timezone.now() - timedelta(hours=1))
        call_command('release_unpaid_orders', stdout=StringIO())
        self.kurta.refresh_from_db()
        self.assertEqual((self.kurta.stock, Coupon.objects.get().used, Order.objects.get().status), (5, 0, 'cancelled'))
        self.razorpay.pay(rp, 54000)
        self.done(rp, 200)
        order = Order.objects.get()
        self.assertEqual((order.status, order.payment_status), ('cancelled', 'refund_due'))
        from orders.services import refund
        self.razorpay.refund_status = 'pending'
        refund(order.pk, 'Owner')
        call = self.razorpay.calls[-1]
        self.assertEqual((call[1], call[2]['amount'], 'X-Refund-Idempotency' in call[3]), ('payments/pay_1/refund', 54000, True))
        self.assertEqual(Order.objects.get().payment_status, 'refunding')
        self.assertEqual(self.hook('refund.processed', {'refund': {'entity': {'id': 'rfnd_1'}}}), 200)
        self.assertEqual(Order.objects.get().payment_status, 'refunded')

    def test_shopper_can_switch_to_cash(self):
        first = self.order('razorpay', 600, clientRef='same-cart-1')['id']
        self.api('POST', f'orders/{first}/cancel/', status=200)
        self.api('POST', f'orders/{first}/cancel/', status=409)
        second = self.order('cod', 600, clientRef='same-cart-1')['id']
        self.kurta.refresh_from_db()
        self.assertNotEqual(first, second)
        self.assertEqual(self.kurta.stock, 3)

    def test_app_payment_page(self):
        number, rp = self.start()
        page = self.api('POST', f'orders/{number}/pay/', status=200)['page']
        path = page.split('testserver')[1]
        html = self.client.get(path).content.decode()
        self.assertIn(rp, html)
        self.assertIn('checkout.razorpay.com', html)
        self.razorpay.pay(rp, 60000)
        good = {'razorpay_order_id': rp, 'razorpay_payment_id': 'pay_1', 'razorpay_signature': sign('key-secret', f'{rp}|pay_1')}
        self.assertEqual(self.client.post(f'{path}done/', {**good, 'razorpay_signature': 'x'}).status_code, 400)
        self.assertEqual(self.client.post(f'{path}done/', good).status_code, 200)
        self.assertIn('skandamartapp://payment', self.client.get(path).content.decode())
        self.assertEqual(self.client.get('/pay/made-up/').status_code, 410)


TEMPLATES = {'login_code': 'login', 'order_placed': 'placed', 'order_shipped': 'shipped', 'order_delivered': 'delivered', 'order_cancelled': 'cancelled'}


class WhatsAppTest(ShopTest):
    url = '/api/v1/webhooks/whatsapp/'

    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(
            WHATSAPP_LIVE=True, FAST2SMS_API_KEY='f2s-key', FAST2SMS_WEBHOOK_SECRET='report-secret-report-secret',
            WHATSAPP={'PHONE_NUMBER_ID': '99', 'API_VERSION': 'v26.0', 'LANGUAGE': 'en_US', 'TEMPLATES': TEMPLATES},
        ))

    def answer(self, data=None, status=200):
        # Shape from docs.fast2sms.com, "Send Authentication Template"
        data = data or {'messaging_product': 'whatsapp', 'messages': [{'id': 'wamid.1', 'message_status': 'accepted'}], 'request_id': 'W1'}
        return patch('notifications.fast2sms.requests.request', return_value=type('A', (), {'ok': status < 400, 'status_code': status, 'json': lambda s: data})())

    def report(self, secret='report-secret-report-secret', **data):
        return self.client.post(self.url, json.dumps(data), 'application/json', headers={'Authorization': secret}).status_code

    def test_login_code_message(self):
        with self.answer() as send:
            self.api('POST', 'auth/otp/send/', {'phone': '9123456789'}, token=None, status=200)
        (method, url), options = send.call_args
        body = options['json']
        code = body['template']['components'][0]['parameters'][0]['text']
        self.assertEqual((method, url), ('POST', 'https://www.fast2sms.com/dev/whatsapp/v26.0/99/messages'))
        self.assertEqual(options['headers'], {'Authorization': 'f2s-key'})
        self.assertEqual((body['to'], body['template']['name']), ('+919123456789', 'login'))
        self.assertEqual(body['template']['components'][1], {'type': 'button', 'sub_type': 'url', 'index': '0', 'parameters': [{'type': 'text', 'text': code}]})

    def test_errors_that_look_like_success_are_caught(self):
        empty_wallet = {'return': False, 'status_code': 416, 'message': 'Insufficient wallet balance'}
        for i, (data, status) in enumerate([(empty_wallet, 200), ({'return': False, 'status_code': 412, 'message': ['Invalid Authentication']}, 401), ({'messages': []}, 200)]):
            with self.answer(data, status), self.assertLogs('skandamart.api', 'ERROR') as logs:
                body = self.api('POST', 'auth/otp/send/', {'phone': f'912345678{i}'}, token=None, status=502)
            self.assertNotIn('wallet', body['error'])  # the reason is for you, not for shoppers
            self.assertNotIn('f2s-key', str(logs.output))
        with self.answer():  # a code that was never sent does not make the shopper wait
            self.api('POST', 'auth/otp/send/', {'phone': '9123456780'}, token=None, status=200)

    def test_order_message_retry_and_delivery_report(self):
        with self.answer({'return': False, 'message': 'Insufficient wallet balance', 'status_code': 416}):
            self.order(total=600)
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.status, message.error), ('failed', 'Insufficient wallet balance (code 416)'))
        WhatsAppMessage.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        with self.answer():
            call_command('send_whatsapp_messages', stdout=StringIO())
        self.assertEqual(self.report(secret='wrong', request_id='W1', status='read'), 403)
        self.assertEqual(WhatsAppMessage.objects.get().status, 'sent')
        self.assertEqual(self.report(request_id='W1', status='read', webhook_type='status_update'), 200)
        self.assertEqual(self.report(request_id='W1', status='delivered', webhook_type='status_update'), 200)
        self.assertEqual(WhatsAppMessage.objects.get().status, 'read')
        self.assertEqual(self.report(request_id='W1', status='failed', webhook_type='incoming_message'), 200)
        self.assertEqual(self.report(request_id='unknown', status='failed'), 200)
        self.assertEqual(self.client.post(self.url, '[1]', 'application/json', headers={'Authorization': 'report-secret-report-secret'}).status_code, 200)
        self.assertEqual(WhatsAppMessage.objects.get().status, 'read')
        with override_settings(FAST2SMS_WEBHOOK_SECRET=''):
            self.assertEqual(self.report(secret='', request_id='W1', status='failed'), 403)

    def check(self, change=None, **options):
        blanks = {'login': 1, 'placed': 3, 'shipped': 4, 'delivered': 2, 'cancelled': 2}
        templates = [{'template_name': n, 'status': 'Approved', 'language': 'en_US', 'var_count': v} for n, v in blanks.items()]
        templates[1].update(change or {})
        out = StringIO()
        with self.answer({'success': True, 'request_id': 'W1', 'data': [{'phone_number_id': '99', 'verified_name': 'SkandaMart', 'number': '91', 'templates': templates}]}):
            try:
                call_command('check_whatsapp', stdout=out, **options)
            except CommandError as error:
                out.write(str(error))
        return out.getvalue()

    def test_check_command(self):
        self.assertIn('Login codes are ready', self.check())
        self.assertIn('not approved yet (Pending)', self.check({'status': 'Pending'}))
        self.assertIn('has 2 blanks, but needs 3', self.check({'var_count': 2}))
        self.assertIn('WHATSAPP_TEMPLATE_LANG is en_US', self.check({'language': 'en'}))
        with override_settings(WHATSAPP={'PHONE_NUMBER_ID': '', 'TEMPLATES': TEMPLATES, 'LANGUAGE': 'en_US'}):
            self.assertIn('99  SkandaMart', self.check())

    def test_login_works_before_the_order_templates_exist(self):
        only_login = dict.fromkeys(TEMPLATES, '') | {'login_code': 'login'}
        with override_settings(WHATSAPP={'PHONE_NUMBER_ID': '99', 'API_VERSION': 'v26.0', 'LANGUAGE': 'en_US', 'TEMPLATES': only_login}):
            text = self.check(to='9123456789')
            self.assertIn('Sent a test code', text)
            self.assertIn('OFF   Order placed', text)
            self.order(total=600)
            self.assertEqual(WhatsAppMessage.objects.count(), 0)
            with self.answer() as send:
                self.api('POST', 'auth/otp/send/', {'phone': '9123456789'}, token=None, status=200)
        self.assertEqual(send.call_count, 1)

    def test_setting_up_reports(self):
        with self.answer({'success': True}) as send:
            call_command('setup_whatsapp_reports', 'https://shop.example/', stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command('setup_whatsapp_reports', 'http://localhost:8000', stdout=StringIO())
        body = send.call_args.kwargs['json']
        self.assertEqual((body['url'], body['headers']['Authorization']), ('https://shop.example/api/v1/webhooks/whatsapp/', 'report-secret-report-secret'))


class SampleTest(ShopTest):
    def test_samples_load_into_an_empty_shop(self):
        Product.objects.all().delete()
        self.sub.delete()
        self.category.delete()
        call_command('load_samples', stdout=StringIO())
        self.assertEqual(Order.objects.filter(is_sample=True).count(), 64)
