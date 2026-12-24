"""Finds the town around a position, to fill in an address. Uses OpenStreetMap's Nominatim, or any service that answers the same way."""
import logging
import re
import time
from datetime import timedelta

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .models import RateEvent
from .states import find_state

log = logging.getLogger('skandamart.places')
NOTHING = {'pincode': '', 'city': '', 'state': ''}


def _my_turn():
    """The free service allows one question a second for the whole shop."""
    for _ in range(4):
        if not RateEvent.objects.filter(key='places', created_at__gt=timezone.now() - timedelta(seconds=1.1)).exists():
            RateEvent.objects.create(key='places')
            return True
        time.sleep(0.5)
    return False


def find_pincode(pincode):
    """((latitude, longitude) or None, whether the service answered). It only hears the PIN code, nothing about an order."""
    if not settings.PLACES_URL or not _my_turn():
        return None, False
    try:
        answer = requests.get(
            settings.PLACES_URL.rstrip('/').removesuffix('/reverse') + '/search', timeout=6,
            params={'format': 'jsonv2', 'postalcode': pincode, 'countrycodes': 'in', 'limit': 1},
            headers={'User-Agent': f'SkandaMart/1.0 ({settings.SITE_URL})'},
        )
        answer.raise_for_status()
        found = answer.json()
        return ((float(found[0]['lat']), float(found[0]['lon'])) if found else None), True
    except (requests.RequestException, ValueError, LookupError, TypeError) as error:
        log.warning('Could not look up a PIN code: %s', type(error).__name__)
        return None, False


def town_at(latitude, longitude):
    """{'pincode', 'city', 'state'}, each empty when it isn't known. It never fails: people can always type their address."""
    # About 100 metres. Enough for a town, and it doesn't tell the service whose house this is.
    spot = f'{latitude:.3f}', f'{longitude:.3f}'
    key = f'place:{spot[0]}:{spot[1]}'
    if (known := cache.get(key)) is not None:
        return known
    if not settings.PLACES_URL or not _my_turn():
        return NOTHING
    try:
        answer = requests.get(
            settings.PLACES_URL, timeout=6,
            params={'format': 'jsonv2', 'lat': spot[0], 'lon': spot[1], 'zoom': 18, 'addressdetails': 1, 'accept-language': 'en'},
            headers={'User-Agent': f'SkandaMart/1.0 ({settings.SITE_URL})'},
        )
        answer.raise_for_status()
        found = answer.json().get('address') or {}
    except (requests.RequestException, ValueError, AttributeError) as error:
        log.warning('Could not look up a place: %s', type(error).__name__)  # the full text holds the position
        return NOTHING
    town = NOTHING
    if found.get('country_code') == 'in':
        pincode = re.sub(r'\s', '', str(found.get('postcode', '')))
        town = {
            'pincode': pincode if re.fullmatch(r'[1-9]\d{5}', pincode) else '',
            'city': next((found[k] for k in ('city', 'town', 'village', 'municipality', 'county', 'state_district') if found.get(k)), '')[:80],
            'state': find_state(found.get('state', '')) or '',
        }
    cache.set(key, town, 30 * 86400)
    return town
