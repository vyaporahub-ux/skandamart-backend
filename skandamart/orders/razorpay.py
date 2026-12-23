"""A small client for the parts of Razorpay's API that the shop uses."""
import hashlib
import hmac
import logging
import uuid

import requests
from django.conf import settings

log = logging.getLogger('skandamart.razorpay')
API = 'https://api.razorpay.com/v1'


class RazorpayError(Exception):
    pass


def _call(method, path, body=None, headers=None):
    try:
        response = requests.request(
            method, f'{API}/{path}', json=body, headers=headers, timeout=15,
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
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
