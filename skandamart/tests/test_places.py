from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import override_settings

from accounts.models import RateEvent

from .helpers import ShopTest

HERE = {'latitude': 17.368512, 'longitude': 78.541234}


def answer(**address):
    return Mock(ok=True, json=lambda: {'address': {'country_code': 'in', **address}}, raise_for_status=lambda: None)


@override_settings(PLACES_URL='https://places.example/reverse')
class Places(ShopTest):
    def setUp(self):
        super().setUp()
        cache.clear()

    def ask(self, status=200, **spot):
        return self.api('POST', 'places/here/', {**HERE, **spot}, status=status)

    def test_town_is_found_once_and_roughly(self):
        with patch('accounts.places.requests.get', return_value=answer(city='Hyderabad', state='Telangana', postcode='500 035')) as get:
            self.assertEqual(self.ask(), {'pincode': '500035', 'city': 'Hyderabad', 'state': 'Telangana'})
            self.ask(latitude=17.3687)
            self.ask()
        self.assertEqual(get.call_count, 1)  # the same place isn't asked for again
        self.assertEqual((get.call_args_list[0].kwargs['params']['lat'], get.call_args_list[0].kwargs['params']['lon']), ('17.369', '78.541'))
        self.assertIn('SkandaMart', get.call_args.kwargs['headers']['User-Agent'])

    def test_unknown_places_stay_empty(self):
        nothing = {'pincode': '', 'city': '', 'state': ''}
        with patch('accounts.places.requests.get', side_effect=requests.Timeout):
            self.assertEqual(self.ask(), nothing)
        with patch('accounts.places._my_turn', return_value=True):
            with patch('accounts.places.requests.get', return_value=answer(village='X', state='Nowhere', postcode='12')):
                self.assertEqual(self.ask(), {'pincode': '', 'city': 'X', 'state': ''})
            with patch('accounts.places.requests.get', return_value=answer(country_code='np', city='Kathmandu')):
                self.assertEqual(self.ask(latitude=27.7), nothing)
        with override_settings(PLACES_URL=''):
            self.assertEqual(self.ask(latitude=10), nothing)

    def test_one_question_a_second(self):
        RateEvent.objects.create(key='places')
        with patch('accounts.places.time.sleep'), patch('accounts.places.requests.get') as get:
            self.ask()
        get.assert_not_called()

    def test_needs_login_and_has_a_limit(self):
        self.api('POST', 'places/here/', HERE, token=None, status=401)
        self.ask(status=400, latitude=100)
        with override_settings(RATE_LIMITS=True, PLACES_URL=''):
            for _ in range(20):
                self.ask()
            self.ask(status=429)
