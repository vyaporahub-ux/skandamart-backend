"""Six-digit codes: hashed, valid for 5 minutes, 5 attempts, 30 seconds between sends."""
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import OneTimeCode, RateEvent

LIFE = timedelta(minutes=5)
WAIT = timedelta(seconds=30)
MAX_ATTEMPTS = 5


class CodeError(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


def clean_phone(value):
    """Accepts "98765 43210", "+91…" or "0…" and returns ten digits, or None."""
    digits = re.sub(r'\D', '', str(value or ''))
    digits = re.sub(r'^(?:0091|91|0)(?=\d{10}$)', '', digits)
    return digits if re.fullmatch(r'[6-9]\d{9}', digits) else None


def client_ip(request):
    forwarded = settings.TRUST_PROXY and request.META.get('HTTP_X_FORWARDED_FOR')
    return forwarded.split(',')[-1].strip() if forwarded else request.META.get('REMOTE_ADDR', '')


def wait_seconds():
    """How long people wait before they can ask for another code."""
    return int(WAIT.total_seconds()) if settings.RATE_LIMITS else 0


def check_limit(key, most, message='Too many attempts. Please try again in an hour.'):
    if not settings.RATE_LIMITS:
        return
    since = timezone.now() - timedelta(hours=1)
    if RateEvent.objects.filter(key=key, created_at__gt=since).count() >= most:
        raise CodeError(message, 429)


def count_event(key):
    RateEvent.objects.create(key=key)


def _digest(purpose, target, code):
    return salted_hmac(f'one-time-code.{purpose}', f'{target}.{code}', algorithm='sha256').hexdigest()


def is_review_phone(phone):
    """The one number that reviewers of Google Play and Razorpay log in with. See REVIEW_PHONE in the settings."""
    return bool(settings.REVIEW_PHONE) and phone == settings.REVIEW_PHONE


def create_code(purpose, target, ip):
    now = timezone.now()
    if is_review_phone(target) and purpose in ('login', 'delete'):
        # Several reviewers may use this number at once, so it has no waiting time of its own.
        check_limit(f'code-ip:{ip}', settings.CODES_FROM_ONE_ADDRESS)
        count_event(f'code-ip:{ip}')
        return _save_code(purpose, target, settings.REVIEW_CODE, now)
    last = OneTimeCode.objects.filter(purpose=purpose, target=target).first()
    if settings.RATE_LIMITS and last and last.sent_at + WAIT > now:
        seconds = int((last.sent_at + WAIT - now).total_seconds()) + 1
        raise CodeError(f'Please wait {seconds} seconds before asking for another code.', 429, retryIn=seconds)
    busy = 'Too many codes requested. Please try again in an hour.'
    check_limit(f'code:{purpose}:{target}', 5, busy)
    check_limit(f'code-ip:{ip}', settings.CODES_FROM_ONE_ADDRESS, busy)
    count_event(f'code:{purpose}:{target}')
    count_event(f'code-ip:{ip}')
    return _save_code(purpose, target, f'{secrets.randbelow(1_000_000):06d}', now)


def _save_code(purpose, target, code, now):
    OneTimeCode.objects.update_or_create(
        purpose=purpose, target=target,
        defaults={'digest': _digest(purpose, target, code), 'attempts': 0, 'sent_at': now, 'expires_at': now + LIFE},
    )
    return code


def forget_code(purpose, target):
    OneTimeCode.objects.filter(purpose=purpose, target=target).delete()


def check_code(purpose, target, code):
    """Returns quietly when the code is right, and raises CodeError when it is not."""
    entry = OneTimeCode.objects.filter(purpose=purpose, target=target, expires_at__gt=timezone.now()).first()
    if not entry:
        raise CodeError('This code has expired. Please ask for a new one.', expired=True)
    # Counted in the database first, so guesses sent at the same moment all count.
    if not OneTimeCode.objects.filter(pk=entry.pk, attempts__lt=MAX_ATTEMPTS).update(attempts=F('attempts') + 1):
        raise CodeError('Too many wrong attempts. Please ask for a new code.', 429, expired=True)
    if not constant_time_compare(entry.digest, _digest(purpose, target, str(code or '').strip())):
        raise CodeError('That code isn’t right. Please check it and try again.')
    # Only one request can delete the row, so a code works once.
    if not OneTimeCode.objects.filter(pk=entry.pk, digest=entry.digest).delete()[0]:
        raise CodeError('This code has already been used.', expired=True)
