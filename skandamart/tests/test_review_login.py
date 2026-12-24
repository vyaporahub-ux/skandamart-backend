from unittest.mock import patch

from django.test import override_settings

from accounts.models import OneTimeCode, User
from orders import services
from orders.models import Order

from .helpers import ShopTest

PHONE = '9999999999'


@override_settings(REVIEW_PHONE=PHONE, REVIEW_CODE='123456')
class ReviewLogin(ShopTest):
    def login(self, phone=PHONE, code='123456', status=200):
        with patch('api.views.send_login_code') as send:
            self.api('POST', 'auth/otp/send/', {'phone': phone}, token=None, status=200)
        self.assertEqual(send.called, phone != PHONE)
        return self.api('POST', 'auth/otp/verify/', {'phone': phone, 'code': code, 'client': 'app'}, token=None, status=status)

    def test_only_this_number(self):
        for _ in range(8):  # no waiting time and no limit of 5 an hour
            made = self.login()
        self.assertEqual((made['user']['name'], made['isNew']), ('Test customer', False))
        self.login(code='123457', status=400)
        with patch('accounts.codes.secrets.randbelow', return_value=7):
            self.login(phone='9876500000', status=400)
        OneTimeCode.objects.all().delete()
        with override_settings(REVIEW_PHONE='', REVIEW_CODE=''), patch('api.views.send_login_code') as send:
            self.api('POST', 'auth/otp/send/', {'phone': PHONE}, token=None, status=200)
            self.assertTrue(send.called)
        User.objects.filter(phone=PHONE).update(is_staff=True, email='x@example.in')
        self.login(status=403)

    def test_orders_are_samples(self):
        User.objects.filter(pk=self.user.pk).update(phone=PHONE)
        made = Order.objects.get(number=self.order(total=600)['id'])
        self.assertTrue(made.is_sample)
        self.assertFalse(made.messages.exists())
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner'))
        self.assertContains(self.client.get('/admin/deliveries/'), 'Nothing to deliver')
        paid = self.order('razorpay', 600)
        self.razorpay.pay(paid['razorpay']['order_id'], 60000)
        services.finish_payment(paid['razorpay']['order_id'], 'pay_1')
        self.client.post('/admin/settings/clear-sample/')
        self.assertEqual(list(Order.objects.values_list('number', flat=True)), [paid['id']])  # its money is still here

    def test_can_delete_the_account(self):
        token = self.login()['token']
        self.api('POST', 'me/delete/code/', token=token, status=200)
        self.api('POST', 'me/delete/', {'code': '123456'}, token=token, status=200)
        self.assertFalse(User.objects.filter(phone=PHONE).exists())
