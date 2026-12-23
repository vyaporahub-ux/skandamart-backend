from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from notifications.fast2sms import WhatsAppError, create_webhook


class Command(BaseCommand):
    help = 'Asks Fast2SMS to report when messages are delivered, read or failed. Run it once, on the live server.'

    def add_arguments(self, parser):
        parser.add_argument('site', help='The live address of the shop, such as https://www.example.in')

    def handle(self, *, site, **options):
        if not site.startswith('https://'):
            raise CommandError('Use the live https:// address. Fast2SMS can’t reach your own computer.')
        if not settings.WHATSAPP_LIVE or len(settings.FAST2SMS_WEBHOOK_SECRET) < 20:
            raise CommandError('Set FAST2SMS_API_KEY, WHATSAPP_PHONE_NUMBER_ID and FAST2SMS_WEBHOOK_SECRET (20 characters or more) in .env first.')
        url = f'{site.rstrip("/")}/api/v1/webhooks/whatsapp/'
        try:
            create_webhook(url, settings.FAST2SMS_WEBHOOK_SECRET)
        except WhatsAppError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f'Fast2SMS will send delivery reports to {url}'))
