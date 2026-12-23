from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, connections

from accounts.models import User
from catalog.models import Product
from orders.models import Order

# Made by migrate, or only useful for a few minutes.
SKIP = ['contenttypes', 'auth', 'sessions', 'accounts.onetimecode', 'accounts.rateevent']


class Command(BaseCommand):
    help = 'Copies everything from the old SQLite file into the empty database that .env points to. The file is only read.'

    def add_arguments(self, parser):
        parser.add_argument('file', nargs='?', default=settings.BASE_DIR / 'skandamart.sqlite3', type=Path)

    def handle(self, *, file, **options):
        if connection.vendor == 'sqlite':
            raise CommandError('Set the MySQL values in .env first.')
        if not file.is_file():
            raise CommandError(f'There is no file at {file}.')
        if User.objects.exists() or Product.objects.exists():
            raise CommandError('The new database already has users or products, so nothing was copied.')
        connections.databases['old'] = {**connections.databases['default'], 'ENGINE': 'django.db.backends.sqlite3', 'NAME': file, 'OPTIONS': {}}
        with TemporaryDirectory() as folder:
            data = Path(folder) / 'shop.json'
            try:
                call_command('dumpdata', database='old', exclude=SKIP, output=str(data), verbosity=0)
            except (CommandError, DatabaseError) as error:
                raise CommandError(f'The old file could not be read: {error}') from error
            call_command('loaddata', str(data), verbosity=0)
        self.stdout.write(self.style.SUCCESS(f'Copied {User.objects.count()} users, {Product.objects.count()} products and {Order.objects.count()} orders.'))
