from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from notifications import push, services
from notifications.models import PushMessage, WhatsAppMessage


class Command(BaseCommand):
    help = 'Tries again to send WhatsApp updates and app notifications that failed or were left waiting. Run it every few minutes.'

    def handle(self, **options):
        now = timezone.now()
        for model, sender, name in ((WhatsAppMessage, services, 'WhatsApp messages'), (PushMessage, push, 'app notifications')):
            due = model.objects.filter(status__in=['queued', 'failed'], attempts__lt=sender.MAX_ATTEMPTS, created_at__range=(now - timedelta(hours=24), now - timedelta(minutes=1)))
            ids = list(due.values_list('pk', flat=True)[:200])
            for pk in ids:
                sender.deliver(pk)
            self.stdout.write(f'Tried {len(ids)} {name}.')
