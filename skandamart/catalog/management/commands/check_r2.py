from pathlib import Path
from uuid import uuid4

import requests
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from blog.models import Post
from catalog.models import Product
from catalog.services import forget_catalog
from catalog.storage import StorageProblem, reason


class Command(BaseCommand):
    help = 'Checks that pictures reach Cloudflare R2 and can be seen by everyone.'

    def add_arguments(self, parser):
        parser.add_argument('--move', action='store_true', help='Also copy the pictures in media/ to R2')

    def handle(self, *args, **options):
        if not settings.R2_BUCKET:
            raise CommandError('R2 is off: R2_BUCKET in .env is empty. Pictures are kept in media/ on this computer.')
        self.stdout.write(f'Bucket:         {settings.R2_BUCKET}\nPublic address: https://{settings.R2_PUBLIC_DOMAIN}')
        name = f'check/{uuid4().hex}.txt'
        try:
            default_storage.save(name, ContentFile(b'SkandaMart'))
        except StorageProblem as problem:
            raise CommandError(f'Uploading failed: {problem}.') from None
        self.stdout.write(self.style.SUCCESS('Uploading works.'))
        try:
            answer = requests.get(default_storage.url(name), timeout=15)
            seen = answer.status_code == 200 and answer.content == b'SkandaMart'
            problem = f'it answered with error {answer.status_code}'
        except requests.RequestException:
            seen, problem = False, 'it can’t be reached'
        default_storage.delete(name)
        if not seen:
            raise CommandError(
                f'Pictures are stored but can’t be seen at the public address: {problem}.\n'
                'In Cloudflare, open R2 > this bucket > Settings, turn on the Public Development URL or connect a domain,\n'
                'and put that address in R2_PUBLIC_DOMAIN. It must belong to the same bucket.'
            )
        self.stdout.write(self.style.SUCCESS('Pictures can be seen on the website.'))
        self.move(options['move'])

    def move(self, wanted):
        root = Path(settings.MEDIA_ROOT)
        files = [f for f in root.rglob('*') if f.is_file() and not f.name.startswith('.')] if root.exists() else []
        try:
            files = [f for f in files if not default_storage.exists(f.relative_to(root).as_posix())]
            if files and not wanted:
                self.stdout.write(self.style.WARNING(f'{len(files)} on this computer from before R2 was on, so not on the website. To copy them: python manage.py check_r2 --move'))
                return
            for file in files:
                default_storage.save(file.relative_to(root).as_posix(), ContentFile(file.read_bytes()))
        except (BotoCoreError, ClientError) as error:
            raise CommandError(f'Copying stopped: {reason(error)}.') from None
        except StorageProblem as problem:
            raise CommandError(f'Copying stopped: {problem}.') from None
        if not wanted:
            return
        # Pictures inside descriptions and articles hold their full address
        old, new = f'src="{settings.MEDIA_URL}content/', f'src="{default_storage.url("content/x")[:-1]}'
        for model, field in ((Product, 'description'), (Post, 'body')):
            for item in model.objects.filter(**{f'{field}__contains': old}):
                model.objects.filter(pk=item.pk).update(**{field: getattr(item, field).replace(old, new)})
        forget_catalog()
        self.stdout.write(self.style.SUCCESS(f'{len(files)} copied to R2. The files in media/ are still there too.'))
