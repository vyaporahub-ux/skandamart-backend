from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from accounts.models import Address, AuthToken, User
from catalog.models import ShopSettings
from notifications.models import Device, WhatsAppMessage
from orders import services
from orders.models import Order
from support.models import AppProblem, Chat

from .helpers import ShopTest


class Logins(ShopTest):
    def test_using_the_shop_keeps_people_logged_in(self):
        now = timezone.now()
        AuthToken.objects.update(expires_at=now + timedelta(days=2))
        self.api('GET', 'me/', status=200)
        self.assertGreater(AuthToken.objects.get().expires_at, now + timedelta(days=29))
        with self.assertNumQueries(1):  # not written again on the same day
            self.api('GET', 'me/views/', token='wrong')
        AuthToken.objects.update(expires_at=now + timedelta(days=2), created_at=now - timedelta(days=360))
        self.api('GET', 'me/', status=200)
        self.assertLess(AuthToken.objects.get().expires_at, now + timedelta(days=6))  # never longer than a year
        AuthToken.objects.update(expires_at=now - timedelta(seconds=1))
        self.api('GET', 'me/', status=401)

    def test_the_website_keeps_its_cookie(self):
        self.client.cookies['sm_session'] = self.token
        answer = self.client.get('/api/v1/me/')
        self.assertEqual(answer.cookies['sm_session'].value, self.token)
        self.assertNotIn('sm_session', self.client.get('/api/v1/me/', headers={'Authorization': f'Bearer {self.token}x'}).cookies)

    def test_log_out_everywhere(self):
        other = AuthToken.issue(self.user)
        Device.objects.create(login=AuthToken.objects.first(), token='x' * 40)
        self.api('POST', 'auth/logout-all/', status=200)
        self.assertFalse(AuthToken.objects.exists() or Device.objects.exists())
        self.api('GET', 'me/', token=other, status=401)

    def test_many_people_behind_one_address(self):
        with patch('api.views.send_login_code'):
            for n in range(30):
                self.api('POST', 'auth/otp/send/', {'phone': f'98765{n:05d}'}, token=None, status=200)
            with override_settings(CODES_FROM_ONE_ADDRESS=30):
                self.api('POST', 'auth/otp/send/', {'phone': '9876599999'}, token=None, status=429)


class LeavingTest(ShopTest):
    def leave(self, status=200):
        with patch('api.views.send_login_code') as send:
            self.api('POST', 'me/delete/code/', status=200)
        self.api('POST', 'me/delete/', {'code': '000000' if send.call_args.args[1] != '000000' else '111111'}, status=400)
        self.api('POST', 'me/delete/', {'code': send.call_args.args[1]}, status=status)

    def test_without_orders_nothing_is_left(self):
        Chat.objects.create(shopper=self.user)
        self.leave()
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists() or Address.objects.exists() or Chat.objects.exists() or AuthToken.objects.exists())

    def test_past_orders_stay_with_the_shop(self):
        order = Order.objects.get(number=self.order(total=600)['id'])
        answer = self.api('POST', 'me/delete/code/', status=409)
        self.assertIn(order.number, answer['error'])
        for step in ('packed', 'shipped', 'delivered'):
            services.change_status(order.pk, step, 'Owner', courier='X', tracking='1')
        self.leave()
        person = User.objects.get(pk=self.user.pk)
        self.assertEqual((person.phone, person.name, person.is_active, person.addresses.count(), person.notices.count()), (None, 'Deleted customer', False, 0, 0))
        self.assertFalse(WhatsAppMessage.objects.exclude(phone='').exists())
        order.refresh_from_db()
        self.assertEqual((order.name, order.phone), ('Asha Rao', '9876543210'))  # on the invoice, which must be kept
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner'))
        self.assertContains(self.client.get(f'/admin/orders/{order.number}/'), 'deleted their account')
        self.assertNotContains(self.client.get('/admin/customers/'), 'Deleted customer')
        again = User.objects.create_customer('9876543210', 'Asha')  # the same number can start again
        self.assertNotEqual(again.pk, person.pk)

    def test_staff_cannot_leave_this_way(self):
        User.objects.filter(pk=self.user.pk).update(is_staff=True, email='a@example.in')
        self.api('POST', 'me/delete/code/', status=409)


class Problems(ShopTest):
    def report(self, message='x is not a function', **extra):
        self.api('POST', 'app-problems/', {'message': message, 'stack': 'at Home (index.js)', 'screen': '/home', 'version': '1.0.0', 'system': 'android 15', **extra}, token=None, status=200)

    def test_counted_and_cleaned(self):
        self.report(), self.report()
        self.report('Failed for 9876543210 and a@b.in')
        self.assertEqual(sorted(AppProblem.objects.values_list('message', 'times')), [('Failed for … and …', 1), ('x is not a function', 2)])
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner'))
        self.assertContains(self.client.get('/admin/app-problems/'), '2 times')
        self.client.post('/admin/app-problems/', {'fixed': AppProblem.objects.get(times=2).pk})
        self.assertEqual(AppProblem.objects.count(), 1)
        with patch.object(AppProblem, 'MOST', 1):
            self.report('another')
        self.assertEqual(AppProblem.objects.count(), 1)


class LiveCheck(ShopTest):
    def test_command_and_business_details(self):
        out = StringIO()
        with override_settings(DEBUG=True):
            call_command('check_live', stdout=out)
        self.assertIn('Set DEBUG=False', out.getvalue())
        self.assertIn('grievance officer', out.getvalue())
        shop = ShopSettings.load()
        shop.legal_name, shop.business_address, shop.business_city, shop.business_state, shop.business_pincode, shop.officer_name = 'Skanda Traders', '1 MG Road', 'Bengaluru', 'Karnataka', '560001', 'Asha'
        shop.save()
        business = self.api('GET', 'catalog/')['settings']['business']
        self.assertEqual((business['address'], business['grievanceOfficer']['name']), ('1 MG Road, Bengaluru, Karnataka 560001', 'Asha'))
