"""Problems reported by the mobile app."""
import hashlib
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .models import AppProblem


def _clean(text, most):
    """Phone numbers, codes and logins must never end up in here."""
    text = re.sub(r'Bearer\s+\S+|\b\S+@\S+\.\S+\b|\d{6,}', '…', str(text or ''))
    return text[:most]


def record_problem(message, stack='', screen='', version='', system=''):
    now = timezone.now()
    message, stack = _clean(message, 300), _clean(stack, 4000)
    screen = _clean(screen, 120)
    digest = hashlib.sha256(f'{message}|{stack[:600]}|{version}'.encode()).hexdigest()
    if AppProblem.objects.filter(digest=digest).update(times=F('times') + 1, last_at=now, screen=screen):
        return
    if AppProblem.objects.count() >= AppProblem.MOST:
        return  # someone may be filling this up on purpose
    try:
        with transaction.atomic():
            AppProblem.objects.create(digest=digest, message=message, stack=stack, screen=screen, version=version[:20], system=system[:40], last_at=now)
    except IntegrityError:
        AppProblem.objects.filter(digest=digest).update(times=F('times') + 1, last_at=now)


def forget_old_problems():
    AppProblem.objects.filter(last_at__lt=timezone.now() - timedelta(days=90)).delete()
