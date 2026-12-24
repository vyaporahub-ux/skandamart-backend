"""Which products people look at. The rules are on the ProductView model."""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F, Max
from django.utils import timezone

from .models import ProductView


def first_day(days=ProductView.KEPT_DAYS):
    return timezone.localdate() - timedelta(days=days - 1)


def forget_old_views():
    ProductView.objects.filter(day__lt=first_day()).delete()


def record_view(product, user=None, in_app=False):
    now = timezone.now()
    who = user if user and user.keep_views else None
    row = {'product': product, 'user': who, 'in_app': in_app, 'day': timezone.localdate(now)}

    def add():
        return ProductView.objects.filter(**row).update(times=F('times') + 1, last_at=now)

    if add():
        return
    try:
        with transaction.atomic():
            ProductView.objects.create(**row, last_at=now)
    except IntegrityError:  # the same person opened it twice at the same moment
        add()


def recent_products(user, most=8):
    """The web addresses of what this customer looked at last, newest first."""
    rows = ProductView.objects.filter(user=user, day__gte=first_day(), product__is_active=True, product__category__is_active=True)
    return list(rows.values('product__slug').annotate(last=Max('last_at')).order_by('-last').values_list('product__slug', flat=True)[:most])
