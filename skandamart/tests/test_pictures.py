from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import boto3
import urllib3
from botocore.config import Config
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import override_settings
from moto import mock_aws

from accounts.models import User
from catalog.download import MAX_BYTES, _public_ip, picture_from
from catalog.models import Category, Product, ProductImage, SubCategory

from .helpers import ShopTest, picture

PNG = picture().read()


def answer(body=PNG, status=200, **headers):
    return urllib3.HTTPResponse(BytesIO(body), {'Content-Type': 'image/png', **{k.replace('_', '-'): v for k, v in headers.items()}}, status, preload_content=False)


def names(*ips):
    """Pretends that every name leads to these addresses."""
    return patch('catalog.download.socket.getaddrinfo', return_value=[(2, 1, 6, '', (ip, 443)) for ip in ips])


def website(*answers):
    return patch('urllib3.connectionpool.HTTPConnectionPool.urlopen', side_effect=answers)


class LinkTest(ShopTest):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'plum-arch-saree-9', name='Satya'))

    def refused(self, url):
        with self.assertRaises(ValidationError) as caught:
            picture_from(url)
        return caught.exception.messages[0]

    def test_private_addresses_are_never_opened(self):
        with website() as opened:
            for ip in ('127.0.0.1', '10.0.0.5', '192.168.1.1', '172.16.0.1', '169.254.169.254', '100.64.0.1', '0.0.0.0', '224.0.0.1', '::1', 'fc00::1', 'fe80::1', '::ffff:127.0.0.1', '2002:7f00:1::'):
                with names(ip):
                    self.assertIn('public internet', self.refused('https://shop.test/a.png'), ip)
                with names('93.184.216.34', ip):
                    self.assertIn('public internet', self.refused('https://shop.test/a.png'), ip)
            for url in ('http://127.0.0.1/a.png', 'http://2130706433/', 'http://0x7f.1/', 'http://[::1]/', 'http://localhost/a.png'):
                self.refused(url)
            for url in ('ftp://a.test/a.png', 'file:///etc/passwd', '/media/a.png', 'a.png', 'https://', 'https://user:pw@a.test/a.png', 'https://a.test:8000/a.png', 'https://a.test:x/', 'https://a b.test/', 'https://[::1/a'):
                self.refused(url)
            opened.assert_not_called()
        with names('93.184.216.34') as lookup, website(answer(status=302, Location='http://inside.test/a.png')) as opened:
            lookup.side_effect = [lookup.return_value, [(2, 1, 6, '', ('10.0.0.5', 80))]]
            self.assertIn('public internet', self.refused('https://shop.test/a.png'))
            self.assertEqual(opened.call_count, 1)
        with names('93.184.216.34', '2606:4700::1'):
            self.assertEqual(_public_ip('shop.test', 443), '93.184.216.34')

    def test_what_comes_back(self):
        with names('93.184.216.34'):
            with website(answer(status=301, Location='/b.png'), answer()):
                self.assertTrue(picture_from('https://shop.test/a b.png?x=1&y=é').name.endswith('.webp'))
            for answers, words in (
                ([answer(b'<html>', Content_Type='text/html; charset=utf-8')], 'web page'), ([answer(status=403)], 'error 403'), ([answer(b'nope')], 'isn’t a picture'), ([answer(b'')], 'isn’t a picture'),
                ([answer(b'x' * (MAX_BYTES + 1))], 'smaller than 8 MB'), ([answer(status=302, Location='/again') for _ in range(5)], 'page to page'), ([urllib3.exceptions.SSLError('bad')], 'couldn’t be loaded'), ([TimeoutError()], 'couldn’t be loaded'),
            ):
                with website(*answers):
                    self.assertIn(words, self.refused('https://shop.test/a.png'))

    def test_products(self):
        data = {'name': 'Soap', 'slug': 'soap', 'sku': 'S1', 'category': self.category.pk, 'price': 100, 'mrp': 100, 'stock': 3, 'is_active': 'on'}
        path = f'/admin/products/{self.soap.pk}/'
        with names('93.184.216.34'):
            with website(answer(), answer()):
                self.assertEqual(self.client.post(path, {**data, 'photo_urls': 'https://a.test/1.png\r\n\r\n https://a.test/2.png ', 'photos': picture()}).status_code, 302)
            self.assertEqual([i.position for i in self.soap.images.all()], [0, 1, 2])
            with website(answer(status=404)):
                failed = self.client.post(path, {**data, 'photo_urls': 'https://a.test/3.png'})
            self.assertContains(failed, 'https://a.test/3.png: The other website', status_code=400)
            with website() as opened:  # nothing is loaded while something else is wrong, or for too many
                self.assertEqual(self.client.post(path, {**data, 'price': 200, 'photo_urls': 'https://a.test/3.png'}).status_code, 400)
                self.assertEqual(self.client.post(path, {**data, 'photo_urls': '\n'.join(f'https://a.test/{n}' for n in range(6))}).status_code, 400)
                opened.assert_not_called()
        self.assertEqual(self.soap.images.count(), 3)

    def test_categories_and_subcategories(self):
        for path, record, extra in ((f'/admin/categories/?edit={self.category.pk}', self.category, {'position': 1}), (f'/admin/subcategories/?edit={self.sub.pk}', self.sub, {'category': self.category.pk})):
            data = {'name': record.name, 'is_active': 'on', **extra}
            with names('93.184.216.34'), website(answer()):
                self.assertEqual(self.client.post(path, {**data, 'photo_url': 'https://a.test/1.png'}).status_code, 302)
            record.refresh_from_db()
            first = record.image.name
            self.assertTrue(first)
            self.client.post(path, {**data, 'photo': picture()})
            record.refresh_from_db()
            self.assertNotEqual(record.image.name, first)
            self.assertFalse(record.image.storage.exists(first))
            self.assertContains(self.client.get(path), record.image.url)
        self.assertEqual(self.api('GET', 'subcategories/')[0]['image'], self.sub.image.url)
        self.client.post(path, {**data, 'remove_photo': 'on'})
        self.assertEqual(SubCategory.objects.get().image, '')


OPTIONS = {
    'bucket_name': 'shop', 'access_key': 'a', 'secret_key': 'b', 'region_name': 'us-east-1', 'custom_domain': 'images.example.in', 'querystring_auth': False, 'file_overwrite': False,
    'client_config': Config(signature_version='s3v4', request_checksum_calculation='when_required', response_checksum_validation='when_required'),
}


class R2CommandTest(ShopTest):
    def setUp(self):
        super().setUp()
        self.enterContext(mock_aws())
        self.s3 = boto3.client('s3', region_name='us-east-1', aws_access_key_id='a', aws_secret_access_key='b')
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.media = Path(folder.name)
        self.enterContext(override_settings(R2_BUCKET='shop', R2_PUBLIC_DOMAIN='images.example.in', MEDIA_ROOT=folder.name, STORAGES={
            'default': {'BACKEND': 'catalog.storage.R2Storage', 'OPTIONS': OPTIONS}, 'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
        }))

    def check(self, *args, status=200, content=b'SkandaMart'):
        out = StringIO()
        with patch('requests.get', return_value=type('Answer', (), {'status_code': status, 'content': content})()) as get:
            call_command('check_r2', *args, stdout=out)
        self.assertTrue(get.call_args[0][0].startswith('https://images.example.in/check/'))
        return out.getvalue()

    def test_check_and_move(self):
        self.s3.create_bucket(Bucket='shop')
        with self.assertRaisesMessage(CommandError, 'can’t be seen'):
            self.check(status=401)
        name = f'content/{"a" * 32}.webp'
        (self.media / 'products').mkdir()
        (self.media / 'content').mkdir()
        (self.media / 'products/old.webp').write_bytes(b'one')
        (self.media / name).write_bytes(b'two')
        ProductImage.objects.create(product=self.soap, file='products/old.webp')
        Product.objects.filter(pk=self.soap.pk).update(description=f'<img src="/media/{name}" alt="a">')
        self.assertIn('2 on this computer', self.check())
        self.assertNotIn('Contents', self.s3.list_objects_v2(Bucket='shop'))
        self.assertIn('2 copied', self.check('--move'))
        self.assertIn('0 copied', self.check('--move'))
        self.assertEqual(self.s3.get_object(Bucket='shop', Key='products/old.webp')['Body'].read(), b'one')
        self.soap.refresh_from_db()
        self.assertEqual(self.soap.description, f'<img src="https://images.example.in/{name}" alt="a">')
        self.assertEqual(self.api('GET', 'products/soap/')['image'], 'https://images.example.in/products/old.webp')

    def test_problems_are_explained(self):
        with self.assertRaisesMessage(CommandError, 'R2_BUCKET doesn’t exist'):
            self.check()
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'plum-arch-saree-9', name='Satya'))
        page = self.client.post(f'/admin/categories/?edit={self.category.pk}', {'name': 'Changed', 'position': 1, 'photo': picture()}, follow=True)
        self.assertContains(page, 'R2_BUCKET doesn’t exist')
        self.assertEqual(Category.objects.get().name, 'Fashion')
        self.assertIn('doesn’t exist', self.client.post('/admin/editor/picture/', {'picture': picture()}).json()['error'])
