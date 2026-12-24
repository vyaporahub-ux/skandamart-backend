from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.codes import clean_phone
from notifications import firebase
from notifications.models import Device
from notifications.push import NEW_PRODUCTS, ORDERS


class Command(BaseCommand):
    help = 'Checks the connection to Firebase. With --to, also sends a test notification to that customer’s phones.'

    def add_arguments(self, parser):
        parser.add_argument('--to', metavar='MOBILE', help='A customer who is logged in to the app with notifications on')

    def handle(self, *, to, **options):
        if not settings.FIREBASE_CREDENTIALS:
            raise CommandError('Set FIREBASE_CREDENTIALS in .env first. The README says where to get the key file.')
        try:
            self.stdout.write(f'Firebase project: {firebase.credentials().project_id}')
            firebase.send({'topic': NEW_PRODUCTS, 'notification': {'title': 'Test', 'body': 'Test'}}, only_check=True)
        except firebase.PushError as error:
            raise CommandError(f'{error}') from error
        self.stdout.write(self.style.SUCCESS('Firebase accepts messages from this server.'))
        self.stdout.write(f'Phones that get order updates: {Device.objects.count()}')
        if not to:
            return
        phones = Device.objects.filter(login__user__phone=clean_phone(to) or '')
        if not phones:
            raise CommandError('This customer has no phone with notifications on. Log in to the app and turn them on first.')
        for phone in phones:
            try:
                firebase.send({
                    'token': phone.token, 'notification': {'title': 'SkandaMart notifications work', 'body': 'You’ll get your order updates here.'},
                    'data': {'path': '/orders', 'kind': 'test', 'tag': 'test'}, 'android': {'priority': 'HIGH', 'notification': {'channel_id': ORDERS, 'tag': 'test'}},
                })
            except firebase.PushError as error:
                self.stderr.write(f'Not sent: {error}')
            else:
                self.stdout.write(self.style.SUCCESS('Test notification sent.'))
