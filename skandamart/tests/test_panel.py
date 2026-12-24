import re
from io import BytesIO

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from accounts.models import User
from catalog.models import Category, Product, SubCategory
from orders.models import Coupon, Order

from .helpers import ShopTest, picture

PAGES = ['', 'orders/', 'returns/', 'customers/', 'chats/', 'products/', 'products/new/', 'categories/', 'categories/?add=1', 'subcategories/', 'subcategories/?add=1', 'stock/', 'coupons/', 'coupons/?add=1', 'blog/', 'blog/new/', 'reports/', 'reports/?days=90', 'reports/best-sellers.csv', 'orders/?download=1']
OWNER_PAGES = ['team/', 'team/?add=1', 'settings/']


class PanelTest(ShopTest):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_superuser('owner@example.in', 'plum-arch-saree-9', name='Satya K')
        self.manager = User.objects.create_user('manager@example.in', 'plum-arch-saree-9', name='Mina')

    def post(self, path, **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f'/admin/{path}', data)

    def last_code(self):
        return re.search(r'\b(\d{6})\b', mail.outbox[-1].body)[1]


class AccessTest(PanelTest):
    def test_password_alone_is_not_enough(self):
        self.assertEqual(self.post('login/', email='owner@example.in', password='wrong').status_code, 400)
        self.assertEqual(self.post('login/', email='Owner@example.in', password='plum-arch-saree-9').url, '/admin/login/code/')
        self.assertIn('/admin/login/', self.client.get('/admin/').url)
        self.assertEqual(self.post('login/code/', code='12').status_code, 400)
        self.assertEqual(self.post('login/code/', code=self.last_code()).url, '/admin/')
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        self.post('logout/')
        self.assertEqual(self.client.get('/admin/').status_code, 302)

    def test_guessing_is_limited(self):
        for _ in range(8):
            self.post('login/', email='owner@example.in', password='wrong')
        self.assertEqual(self.post('login/', email='owner@example.in', password='plum-arch-saree-9').status_code, 429)

    @override_settings(RATE_LIMITS=False)
    def test_limits_can_be_off(self):
        for _ in range(45):
            self.post('login/', email='owner@example.in', password='wrong')
        for _ in range(7):
            self.assertEqual(self.post('login/', email='owner@example.in', password='plum-arch-saree-9').status_code, 302)
            self.assertEqual(self.api('POST', 'auth/otp/send/', {'phone': '9123456789'}, token=None, status=200)['retryIn'], 0)
        self.assertEqual(self.post('login/code/', code=self.last_code()).url, '/admin/')

    def test_only_goes_back_to_this_site(self):
        self.client.get('/admin/login/?next=https://evil.example/')
        self.post('login/', email='owner@example.in', password='plum-arch-saree-9')
        self.assertEqual(self.post('login/code/', code=self.last_code()).url, '/admin/')

    def test_reset_password(self):
        self.post('login/forgot/', email='nobody@example.in')
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.post('login/reset/', code='123456', password='new-plum-arch-44').status_code, 400)

    def test_who_can_open_what(self):
        for page in PAGES + OWNER_PAGES:
            self.assertEqual(self.client.get(f'/admin/{page}').status_code, 302, page)
        self.client.force_login(self.manager)
        for page in PAGES:
            self.assertEqual(self.client.get(f'/admin/{page}').status_code, 200, page)
        for page in OWNER_PAGES + ['settings/clear-sample/']:
            self.assertEqual(self.client.get(f'/admin/{page}').status_code, 403, page)
        self.client.force_login(self.owner)
        for page in OWNER_PAGES:
            self.assertEqual(self.client.get(f'/admin/{page}').status_code, 200, page)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/admin/').status_code, 302)

    def test_customer_token_does_not_open_admin_and_admin_session_is_not_a_customer(self):
        self.client.force_login(self.owner)
        self.api('GET', 'me/', token=None, status=401)


class ManageTest(PanelTest):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.owner)

    def product(self, **changes):
        return {'name': 'Steel bottle', 'category': self.category.pk, 'subcategory': self.sub.pk, 'details': 'One\n\nTwo', 'sizes': '', 'price': 200, 'mrp': 250, 'stock': 4, 'sku': 'b1', 'is_active': 'on', **changes}

    def test_product_with_photos(self):
        self.assertEqual(self.post('products/new/', **self.product(price=300)).status_code, 400)
        self.assertEqual(self.post('products/new/', **self.product(photos=SimpleUploadedFile('a.png', b'<script>', 'image/png'))).status_code, 400)
        self.assertEqual(self.post('products/new/', **self.product(photos=[picture(), picture()])).status_code, 302)
        made = Product.objects.get(name='Steel bottle')
        first, second = made.images.all()
        self.assertEqual((made.sku, made.details, first.file.width), ('B1', ['One', 'Two'], 1200))
        first.file.seek(0)
        self.assertEqual(Image.open(BytesIO(first.file.read())).format, 'WEBP')
        self.post(f'products/{made.pk}/', **self.product(main_photo=second.pk, remove_photo=first.pk))
        self.assertEqual([i.pk for i in made.images.all()], [second.pk])
        self.assertFalse(first.file.storage.exists(first.file.name))

    def test_saving_a_product_keeps_stock_sold_meanwhile(self):
        self.client.get(f'/admin/products/{self.soap.pk}/')
        form = {**self.product(name='Soap', sku='S1', subcategory='', price=100, mrp=100, stock=3)}
        self.assertEqual(self.post(f'products/{self.soap.pk}/', **form).status_code, 302)
        self.soap.refresh_from_db()
        self.assertEqual(self.soap.stock, 3)

    def test_web_address(self):
        def save(product=None, **changes):
            return self.post(f'products/{product.pk}/' if product else 'products/new/', **self.product(**changes))
        save(name='Steel bottle, 1 litre')
        save(name='Steel Bottle 1 Litre!', sku='b2')
        first, second = Product.objects.filter(name__istartswith='steel').order_by('pk')
        self.assertEqual((first.slug, second.slug), ('steel-bottle-1-litre', 'steel-bottle-1-litre-2'))
        self.order(total=600)
        kurta = {'name': 'Blue kurta', 'sku': 'K1', 'price': 300, 'mrp': 500, 'stock': 3, 'sizes': 'M, L'}
        self.assertEqual(save(self.kurta, **kurta, slug='steel-bottle-1-litre').status_code, 400)
        self.assertEqual(save(self.kurta, **kurta, slug=' Blue Kurta (Men) ').status_code, 302)
        self.kurta.refresh_from_db()
        self.assertEqual(self.kurta.slug, 'blue-kurta-men')
        # Old links, carts and orders all follow
        self.assertEqual(self.api('GET', 'products/blue-kurta/', status=200)['id'], 'blue-kurta-men')
        self.assertEqual(self.api('GET', 'catalog/')['products'][-1]['oldIds'], ['blue-kurta'])
        self.assertEqual(self.api('GET', 'orders/')['results'][0]['items'][0]['productId'], 'blue-kurta-men')
        self.order(total=349, qty=1)
        # Nobody else can take the old address, but the product itself can have it back
        self.assertEqual(save(second, sku='b2', slug='blue-kurta').status_code, 400)
        self.assertEqual(save(name='Blue kurta', sku='b3').status_code, 302)
        self.assertEqual(Product.objects.get(sku='B3').slug, 'blue-kurta-2')
        self.assertEqual(save(self.kurta, **{**kurta, 'stock': 2}, slug='blue-kurta').status_code, 302)
        self.assertEqual(self.api('GET', 'products/blue-kurta-men/')['id'], 'blue-kurta')
        self.assertEqual(self.api('GET', 'products/blue-kurta/')['oldIds'], ['blue-kurta-men'])
        self.kurta.refresh_from_db()
        self.assertEqual(save(self.kurta, **{**kurta, 'stock': 1}, slug='').status_code, 302)  # Made from the name again
        self.assertEqual(self.api('GET', 'products/blue-kurta-men/')['id'], 'blue-kurta')
        self.assertContains(self.client.get('/sitemap.xml'), '/product/blue-kurta</loc>')

    def test_records(self):
        self.assertEqual(self.post(f'categories/?edit={self.category.pk}', delete=1).status_code, 400)
        self.assertTrue(Category.objects.filter(pk=self.category.pk).exists())
        self.assertEqual(self.post('categories/?add=1', name='Home', position=2, is_active='on', photo=picture()).status_code, 302)
        home = Category.objects.get(name='Home')
        self.assertTrue(home.image.name.endswith('.webp'))
        self.assertEqual(self.post(f'subcategories/?edit={self.sub.pk}', name='Kurtas', category=home.pk).status_code, 400)
        self.assertEqual(self.post('subcategories/?add=1', name='Kurtas', category=self.category.pk).status_code, 400)
        self.assertEqual(self.post('coupons/?add=1', code='diwali20', kind='percent', value=20, is_active='on').status_code, 302)
        coupon = Coupon.objects.get(code='DIWALI20')
        self.assertEqual(self.post(f'coupons/?edit={coupon.pk}', kind='percent', value=95).status_code, 400)
        self.assertEqual(self.post(f'coupons/?edit={coupon.pk}', delete=1).status_code, 302)
        self.assertEqual(SubCategory.objects.count(), 1)

    def test_team_rules(self):
        self.assertEqual(self.post(f'team/?edit={self.owner.pk}', name='S', email='owner@example.in', role='manager', is_active='on').status_code, 400)
        self.assertEqual(self.post(f'team/?edit={self.owner.pk}', delete=1).status_code, 400)
        self.assertEqual(self.post('team/?add=1', name='New', email='New@example.in', role='manager', is_active='on').status_code, 302)
        new = User.objects.get(email='new@example.in')
        self.assertEqual((new.is_staff, new.is_superuser, new.has_usable_password()), (True, False, False))
        self.assertEqual(self.client.get(f'/admin/team/?edit={self.user.pk}').status_code, 404)

    def test_order_steps(self):
        number = self.order(total=600)['id']
        page = f'orders/{number}/'
        self.assertContains(self.client.get(f'/admin/{page}'), 'destination=12.976700%2C77.601000')
        self.post(page, action='delivered')
        self.assertEqual(Order.objects.get().status, 'new')
        self.post(page, action='packed')
        self.assertEqual(self.post(page, action='shipped').status_code, 400)
        self.post(page, action='shipped', courier='Blue', tracking='T1')
        self.post(page, action='delivered')
        order = Order.objects.get()
        self.assertEqual((order.status, order.payment_status, order.tracking), ('delivered', 'paid', 'T1'))
        self.post(page, action='requested', reason='Too small')
        self.post(page, action='received')
        self.post(page, action='refunded', restock='on')
        order = Order.objects.get()
        self.kurta.refresh_from_db()
        self.assertEqual((order.payment_status, order.return_request.status, self.kurta.stock), ('refunded', 'refunded', 5))
        self.post(page, action='nonsense')
        self.assertEqual(list(order.messages.values_list('kind', flat=True)), ['order_delivered', 'order_shipped', 'order_placed'])

    def test_cancel_and_download(self):
        self.address.name = '=HYPERLINK("x")'
        self.address.save()
        number = self.order(total=600)['id']
        self.assertIn('\'=HYPERLINK', self.client.get('/admin/orders/?download=1').content.decode())
        self.post(f'orders/{number}/', action='cancelled')
        self.kurta.refresh_from_db()
        self.assertEqual((Order.objects.get().status, self.kurta.stock), ('cancelled', 5))

    def test_blocking_a_customer(self):
        self.api('GET', 'me/', status=200)
        self.post(f'customers/{self.user.pk}/', name='Asha')
        self.api('GET', 'me/', status=401)


class R2Test(PanelTest):
    def test_photos_go_to_the_bucket(self):
        import boto3
        from botocore.config import Config
        from moto import mock_aws
        with mock_aws(), override_settings(STORAGES={
            'default': {'BACKEND': 'storages.backends.s3.S3Storage', 'OPTIONS': {
                'bucket_name': 'shop', 'access_key': 'a', 'secret_key': 'b', 'region_name': 'us-east-1', 'custom_domain': 'images.example.in', 'querystring_auth': False, 'file_overwrite': False,
                'object_parameters': {'CacheControl': 'public, max-age=31536000, immutable'}, 'client_config': Config(signature_version='s3v4', request_checksum_calculation='when_required', response_checksum_validation='when_required'),
            }},
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
        }):
            s3 = boto3.client('s3', region_name='us-east-1', aws_access_key_id='a', aws_secret_access_key='b')
            s3.create_bucket(Bucket='shop')
            self.client.force_login(self.owner)
            self.post(f'products/{self.soap.pk}/', name='Soap', category=self.category.pk, price=100, mrp=100, stock=3, sku='S1', is_active='on', photos=picture())
            url = self.api('GET', 'products/soap/')['image']
            self.assertTrue(url.startswith('https://images.example.in/products/'), url)
            stored = s3.head_object(Bucket='shop', Key=url.split('.in/')[1])
            self.assertEqual((stored['ContentType'], 'immutable' in stored['CacheControl']), ('image/webp', True))
            self.post(f'products/{self.soap.pk}/', delete=1)
            self.assertNotIn('Contents', s3.list_objects_v2(Bucket='shop'))


class ReportTest(PanelTest):
    def test_days_follow_the_indian_clock(self):
        from datetime import UTC, datetime
        from unittest.mock import patch

        from panel.reports import summary
        self.order(total=600)
        Order.objects.update(created_at=datetime(2026, 5, 1, 18, 45, tzinfo=UTC))  # 12:15 am on 2 May in India
        with patch('django.utils.timezone.now', return_value=datetime(2026, 5, 3, 6, 0, tzinfo=UTC)):
            sales = {d['day'].day: d['sales'] for d in summary(7)['by_day'] if d['sales']}
        self.assertEqual(sales, {2: 600})
