from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from notifications.models import WhatsAppMessage
from notifications.services import MAX_ATTEMPTS, deliver


class Command(BaseCommand):
    help = 'Tries again to send order updates that failed or were left waiting. Run it every few minutes.'

    def handle(self, **options):
        now = timezone.now()
        due = WhatsAppMessage.objects.filter(status__in=['queued', 'failed'], attempts__lt=MAX_ATTEMPTS, created_at__range=(now - timedelta(hours=24), now - timedelta(minutes=1)))
        ids = list(due.values_list('pk', flat=True)[:200])
        for pk in ids:
            deliver(pk)
        self.stdout.write(f'Tried {len(ids)} messages.')
