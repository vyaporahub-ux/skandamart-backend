import pymysql
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Creates the MySQL database named in .env, if it is not there yet. Existing data is left alone.'
    requires_system_checks = []

    def handle(self, **options):
        db = settings.DATABASES['default']
        if not db['ENGINE'].endswith('mysql'):
            raise CommandError('Set MYSQL_DATABASE in .env first, and remove DATABASE_URL.')
        try:
            server = pymysql.connect(host=db['HOST'] or '127.0.0.1', port=int(db['PORT'] or 3306), user=db['USER'], password=db['PASSWORD'], charset='utf8mb4')
        except pymysql.OperationalError as error:
            hint = {
                1045: 'MySQL refused this user name and password. Check MYSQL_USER and MYSQL_PASSWORD in .env.',
                2003: f'MySQL isn’t answering at {db["HOST"]}:{db["PORT"]}. Is it running?',
            }.get(error.args[0], str(error))
            raise CommandError(hint) from error
        with server, server.cursor() as cursor:
            cursor.execute('SELECT VERSION()')
            version = cursor.fetchone()[0]
            numbers = tuple(int(n) for n in version.split('-')[0].split('.')[:2])
            if numbers < ((10, 11) if 'mariadb' in version.lower() else (8, 4)):
                raise CommandError(f'This is MySQL {version}. Django 6.1 needs MySQL 8.4 or newer.')
            name = db['NAME'].replace('`', '``')
            cursor.execute(f'CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
        self.stdout.write(self.style.SUCCESS(f'The database {db["NAME"]} is ready on MySQL {version}. Next, run: python manage.py migrate'))
