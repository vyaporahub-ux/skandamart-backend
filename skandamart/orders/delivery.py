"""Where orders have to go, for the map and the trip planner in the admin panel."""
import re
from datetime import timedelta
from urllib.parse import unquote

from django.utils import timezone

from accounts.places import find_pincode

from .models import Order, PinArea

WAITING = [Order.Status.NEW, Order.Status.PACKED, Order.Status.SHIPPED]
NUMBER = r'(-?\d{1,3}\.\d{2,})'
# A Google Maps link holds the place as !3d…!4d…, and otherwise the middle of the map as @…,… . Two plain numbers work too.
PATTERNS = [re.compile(p) for p in (rf'!3d{NUMBER}!4d{NUMBER}', rf'[?&](?:q|query|ll|destination)=(?:loc:)?{NUMBER},\s*{NUMBER}', rf'@{NUMBER},{NUMBER}', rf'^\s*{NUMBER}\s*[, ]\s*{NUMBER}\s*$')]


def in_india(latitude, longitude):
    return 6 <= latitude <= 38 and 68 <= longitude <= 98


def read_place(text):
    """(latitude, longitude) from a Google Maps link or two numbers, or None."""
    text = unquote(text or '').replace('+', ' ')
    for pattern in PATTERNS:
        if found := pattern.search(text):
            place = float(found[1]), float(found[2])
            return place if in_india(*place) else None
    return None


def area_of(pincode):
    """The middle of a PIN code area as (latitude, longitude), or None. Each one is looked up once and then kept."""
    known = PinArea.objects.filter(pincode=pincode).first()
    if known and (known.latitude is not None or known.checked_at > timezone.now() - timedelta(days=7)):
        return known.place
    place, answered = find_pincode(pincode)
    if place and not in_india(*place):
        place = None
    if not answered:
        return None  # ask again next time
    latitude, longitude = place or (None, None)
    return PinArea.objects.update_or_create(pincode=pincode, defaults={'latitude': latitude, 'longitude': longitude, 'checked_at': timezone.now()})[0].place


def add_areas(orders):
    """Gives each order without an exact place the PIN code area we already know."""
    known = {a.pincode: a.place for a in PinArea.objects.filter(pincode__in={o.pincode for o in orders if not o.spot}, latitude__isnull=False)}
    for order in orders:
        order.area = None if order.spot else known.get(order.pincode)
    return orders
