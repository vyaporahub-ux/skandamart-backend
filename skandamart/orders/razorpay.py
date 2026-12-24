"""A small client for the parts of Razorpay's API that the shop uses."""
import hashlib
import hmac
import logging
import uuid

import requests
from django.conf import settings
from django.core.cache import cache

log = logging.getLogger('skandamart.razorpay')
API = 'https://api.razorpay.com/v1'


class RazorpayError(Exception):
    pass


def _call(method, path, body=None, headers=None, public=False):
    try:
        response = requests.request(
            method, f'{API}/{path}', json=body, headers=headers, timeout=15,
            auth=(settings.RAZORPAY_KEY_ID, '' if public else settings.RAZORPAY_KEY_SECRET),
        )
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        log.error('%s %s failed: %s', method, path, error)
        raise RazorpayError('We can’t reach the payment service. Please try again.') from error
    if not response.ok:
        reason = data.get('error', {}).get('description', 'no detail') if isinstance(data, dict) else 'no detail'
        log.error('%s %s returned %s: %s', method, path, response.status_code, reason)
        raise RazorpayError(reason)
    return data


def create_order(amount, receipt):
    return _call('POST', 'orders', {'amount': amount, 'currency': 'INR', 'receipt': receipt, 'notes': {'order': receipt}})


WALLETS = {
    'phonepe': 'PhonePe', 'amazonpay': 'Amazon Pay', 'mobikwik': 'MobiKwik', 'olamoney': 'Ola Money', 'airtelmoney': 'Airtel Money', 'freecharge': 'Freecharge',
    'jiomoney': 'JioMoney', 'payzapp': 'PayZapp', 'paytm': 'Paytm', 'bajajpay': 'Bajaj Pay',
}
# Shown when Razorpay can't be asked. Its own page always shows what the account really has.
USUAL_METHODS = {'methods': ['upi', 'card', 'netbanking'], 'wallets': [], 'banks': 0}


def _enabled(value):
    """The parts that are on, of {'name': true or details, …} or ['name', …]."""
    if isinstance(value, dict):
        return [name for name, on in value.items() if on]
    return [str(name) for name in value] if isinstance(value, list) else []


def payment_methods():
    """The ways to pay that are turned on in the Razorpay account, for the shop's own list."""
    key = f'razorpay-methods:{settings.RAZORPAY_KEY_ID}'
    if found := cache.get(key):
        return found
    try:
        data = _call('GET', 'methods', public=True)
        wallets, banks = _enabled(data.get('wallet')), _enabled(data.get('netbanking'))
        on = {
            'upi': data.get('upi') or data.get('upi_intent'), 'card': any(data.get(k) for k in ('card', 'credit_card', 'debit_card')), 'netbanking': banks,
            'wallet': wallets, 'emi': data.get('emi'), 'paylater': _enabled(data.get('paylater')),
        }
        found = {'methods': [name for name, value in on.items() if value], 'wallets': [WALLETS[w] for w in wallets if w in WALLETS], 'banks': len(banks)}
    except (RazorpayError, AttributeError, TypeError):
        found = {'methods': []}
    if not found['methods']:
        cache.set(key, USUAL_METHODS, 60)
        return USUAL_METHODS
    cache.set(key, found, 3600)
    return found


def fetch_payment(payment_id):
    return _call('GET', f'payments/{payment_id}')


def capture_payment(payment_id, amount):
    return _call('POST', f'payments/{payment_id}/capture', {'amount': amount, 'currency': 'INR'})


def refund_payment(payment_id, amount, receipt):
    # The same key for the same refund, so a retry can never pay twice.
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, f'skandamart-refund:{payment_id}:{amount}'))
    return _call('POST', f'payments/{payment_id}/refund', {'amount': amount, 'speed': 'normal', 'receipt': receipt}, {'X-Refund-Idempotency': key})


def _matches(secret, message, signature):
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return bool(secret) and hmac.compare_digest(expected.encode(), str(signature or '').encode())


def is_payment_signed(razorpay_order_id, payment_id, signature):
    return _matches(settings.RAZORPAY_KEY_SECRET, f'{razorpay_order_id}|{payment_id}'.encode(), signature)


def is_webhook_signed(body, signature):
    return _matches(settings.RAZORPAY_WEBHOOK_SECRET, body, signature)
