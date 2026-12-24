"""The notifications page of each customer. It has everything, also for people without the app."""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .models import Notice

SHOWN = 50


def notices(user):
    start = max(user.date_joined, timezone.now() - timedelta(days=90))
    news = Q(user=None, product__is_active=True, product__category__is_active=True)
    return Notice.objects.filter(Q(user=user) | news, created_at__gte=start)


def unread(user):
    found = notices(user)
    return (found.filter(created_at__gt=user.notices_seen_at) if user.notices_seen_at else found)[:100].count()


def as_data(notice, seen_at):
    return {
        'id': notice.pk, 'kind': notice.kind, 'title': notice.title, 'body': notice.body, 'path': notice.path, 'image': notice.image,
        'at': notice.created_at.isoformat(), 'isNew': not seen_at or notice.created_at > seen_at,
    }
