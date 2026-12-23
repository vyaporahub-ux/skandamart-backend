from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.codes import clean_phone
from notifications.fast2sms import WhatsAppError, get_numbers, send_template

# How many {{blanks}} each template needs. Login templates are written by WhatsApp itself.
BLANKS = {'login_code': None, 'order_placed': 3, 'order_shipped': 4, 'order_delivered': 2, 'order_cancelled': 2}


class Command(BaseCommand):
    help = 'Checks the Fast2SMS key, WhatsApp number and templates. Add --to with your own number to get a test login code.'

    def add_arguments(self, parser):
        parser.add_argument('--to', help='A 10-digit mobile number for a test message. Fast2SMS charges for it.')

    def handle(self, *, to=None, **options):
        if not settings.FAST2SMS_API_KEY:
            raise CommandError('Add FAST2SMS_API_KEY to the .env file first.')
        try:
            numbers = get_numbers()
        except WhatsAppError as error:
            raise CommandError(str(error)) from error
        self.good('Fast2SMS accepts the key.')
        if not numbers:
            raise CommandError('There is no WhatsApp number on this Fast2SMS account yet. Connect one in the Fast2SMS panel.')

        wanted = settings.WHATSAPP['PHONE_NUMBER_ID']
        number = next((n for n in numbers if str(n.get('phone_number_id')) == wanted), None)
        if not number:
            self.stdout.write('WHATSAPP_PHONE_NUMBER_ID is empty or not on this account. Copy one of these into .env:')
            for n in numbers:
                self.stdout.write(f'  {n.get("phone_number_id")}  {n.get("verified_name", "")}, {n.get("number", "")}')
            raise CommandError('Then run this again.')
        self.good(f'Sending from {number.get("verified_name", "")}, {number.get("number", "")}.')

        problems = [p for kind, name in settings.WHATSAPP['TEMPLATES'].items() if (p := self.check_template(kind, name, number.get('templates') or []))]
        if problems:
            raise CommandError('Fix the templates marked above, then run this again.')
        if not to:
            self.stdout.write('Login codes are ready. Add --to with your own number to get a test login code.')
            return
        phone = clean_phone(to)
        if not phone:
            raise CommandError('Use a valid 10-digit Indian mobile number.')
        try:
            send_template(phone, 'login_code', ['123456'], is_code=True)
        except WhatsAppError as error:
            raise CommandError(str(error)) from error
        self.good(f'Sent a test code, 123456, to +91 {phone}.')

    def good(self, text):
        self.stdout.write(self.style.SUCCESS(f'OK    {text}'))

    def check_template(self, kind, name, templates):
        """Returns True when something is wrong."""
        if not name and kind != 'login_code':
            self.stdout.write(f'OFF   {kind.replace("_", " ").capitalize()}: no template name in .env, so this update is not sent')
            return False
        label = kind.replace('_', ' ').capitalize()
        language = settings.WHATSAPP['LANGUAGE']
        same_name = [t for t in templates if t.get('template_name') == name]
        found = next((t for t in same_name if t.get('language') == language), None)
        problem = ''
        if not name:
            problem = 'no template name in .env'
        elif not same_name:
            problem = f'there is no template called {name}'
        elif not found:
            problem = f'{name} is in {", ".join(str(t.get("language")) for t in same_name)}, but WHATSAPP_TEMPLATE_LANG is {language}'
        elif str(found.get('status', '')).lower() != 'approved':
            problem = f'{name} is not approved yet ({found.get("status")})'
        elif BLANKS[kind] is not None and found.get('var_count') not in (None, BLANKS[kind]):
            problem = f'{name} has {found["var_count"]} blanks, but needs {BLANKS[kind]}'
        if problem:
            self.stdout.write(self.style.ERROR(f'FIX   {label}: {problem}'))
        else:
            self.good(f'{label}: {name}')
        return bool(problem)
