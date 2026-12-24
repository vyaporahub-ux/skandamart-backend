from datetime import timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import AuthToken, OneTimeCode, RateEvent
from catalog.views_log import forget_old_views
from support.problems import forget_old_problems


class Command(BaseCommand):
    help = 'Deletes expired codes, tokens, sessions and old rate-limit records, and product views after 90 days. Run it once a day.'

    def handle(self, **options):
        now = timezone.now()
        OneTimeCode.objects.filter(expires_at__lt=now).delete()
        AuthToken.objects.filter(expires_at__lt=now).delete()
        RateEvent.objects.filter(created_at__lt=now - timedelta(hours=2)).delete()
        forget_old_views()
        forget_old_problems()
        call_command('clearsessions')
        self.stdout.write('Done.')
