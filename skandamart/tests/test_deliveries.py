from unittest.mock import Mock, patch

import requests
from django.test import override_settings

from accounts.models import Address, User
from orders import services
from orders.delivery import read_place
from orders.models import Order, PinArea

from .helpers import ShopTest


@override_settings(PLACES_URL='https://places.example/reverse')
class Deliveries(ShopTest):
    def setUp(self):
        super().setUp()
        self.made = Order.objects.get(number=self.order(total=600)['id'])
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner'))

    def page(self):
        return self.client.get('/admin/deliveries/')

    def test_waiting_orders_only(self):
        Order.objects.update(latitude='17.368500', longitude='78.541200')
        self.assertContains(self.page(), 'data-lat="17.368500" data-lng="78.541200" data-exact')
        self.assertContains(self.page(), 'Collect ₹')
        for step in ('packed', 'shipped'):
            services.change_status(self.made.pk, step, 'Owner', courier='X', tracking='1')
        self.assertContains(self.page(), 'Mark as delivered')
        self.assertRedirects(self.client.post('/admin/deliveries/', {'number': self.made.number}), '/admin/deliveries/')
        self.made.refresh_from_db()
        self.assertEqual(self.made.status, 'delivered')
        self.assertContains(self.page(), 'Nothing to deliver')
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_pin_code_is_asked_once(self):
        Order.objects.update(latitude=None, longitude=None)
        ask = lambda pin: self.client.post('/admin/deliveries/area/', {'pincode': pin}).json()['place']  # noqa: E731
        with patch('accounts.places._my_turn', return_value=True), patch('accounts.places.requests.get', side_effect=requests.Timeout) as get:
            self.assertIsNone(ask(self.made.pincode))
            self.assertFalse(PinArea.objects.exists())  # tries again next time
            get.side_effect, get.return_value = None, Mock(json=lambda: [{'lat': '17.36', 'lon': '78.54'}])
            self.assertEqual([ask(self.made.pincode) for _ in range(2)], [[17.36, 78.54]] * 2)
            self.assertEqual(get.call_count, 2)
            self.assertEqual((get.call_args.args[0], get.call_args.kwargs['params']['postalcode']), ('https://places.example/search', self.made.pincode))
            self.assertIsNone(ask('999999'))  # no order goes there, so nobody is asked
            self.assertEqual(get.call_count, 2)
        page = self.page()
        self.assertContains(page, 'data-lat="17.36" data-lng="78.54" class')
        self.assertContains(page, 'only the PIN code area')

    def test_shop_sets_the_place(self):
        Order.objects.update(latitude='12.900000', longitude='77.600000')
        url = f'/admin/orders/{self.made.number}/'
        self.assertContains(self.client.get(url), 'Shared by the customer.')
        self.client.post(f'{url}place/', {'latitude': '17.368512', 'longitude': '78.541234'})
        self.made.refresh_from_db()
        self.assertEqual([str(n) for n in self.made.spot], ['17.368512', '78.541234'])
        self.assertEqual(str(self.made.latitude), '12.900000')  # what the customer shared stays
        self.assertNotIn('17.3685', self.client.get(f'/api/v1/orders/{self.made.number}/', headers={'Authorization': f'Bearer {self.token}'}).content.decode())
        self.assertContains(self.client.get(url), 'Set by you.')
        self.client.post(f'{url}place/', {'text': 'somewhere'})
        self.client.post(f'{url}place/', {'latitude': 'nan', 'longitude': '78'})
        self.made.refresh_from_db()
        self.assertEqual(str(self.made.spot[0]), '17.368512')
        self.client.post(f'{url}place/', {'clear': 1})
        self.made.refresh_from_db()
        self.assertEqual(str(self.made.spot[0]), '12.900000')

    def test_reading_links(self):
        for text in ('17.3685, 78.5412', 'https://www.google.com/maps?q=17.3685,78.5412', 'https://www.google.com/maps/search/?api=1&query=17.3685%2C78.5412', 'https://www.google.com/maps/place/X/@17.1,78.1,17z/data=!3d17.3685!4d78.5412', 'https://www.google.com/maps/@17.3685,78.5412,15z'):
            self.assertEqual(read_place(text), (17.3685, 78.5412), text)
        for text in ('', None, 'https://maps.app.goo.gl/abc', '51.5001, 0.1200', 'Flat 12, 500035'):
            self.assertIsNone(read_place(text), text)
        self.assertTrue(Address.objects.exists())
