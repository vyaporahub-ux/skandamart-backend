from datetime import timedelta

from django.core.management import call_command
from django.utils import timezone

from accounts.models import AuthToken, User
from catalog.models import ProductView
from notifications.models import Notice
from notifications.push import announce_product
from orders import services
from orders.models import Order

from .helpers import ShopTest


class ProductViews(ShopTest):
    def see(self, slug='blue-kurta', status=200, **extra):
        return self.api('POST', f'products/{slug}/seen/', {'client': 'app'}, status=status, **extra)

    def test_customers_by_name_and_guests_without(self):
        self.see(), self.see(), self.see('soap'), self.see(token=False)
        self.assertEqual(ProductView.objects.get(user=self.user, product=self.kurta).times, 2)
        self.assertEqual(ProductView.objects.filter(user=None).count(), 1)
        self.assertEqual(self.api('GET', 'me/views/')['products'], ['soap', 'blue-kurta'])
        self.see('nothing', status=404)

    def test_a_customer_can_turn_it_off(self):
        self.see()
        self.assertFalse(self.api('PATCH', 'me/', {'keepViews': False}, status=200)['keepViews'])
        self.assertFalse(ProductView.objects.exists())
        self.see()
        self.assertIsNone(ProductView.objects.get().user)
        self.api('PATCH', 'me/', {'keepViews': True}, status=200)
        self.see()
        self.api('DELETE', 'me/views/', status=200)
        self.assertEqual(self.api('GET', 'me/views/')['products'], [])

    def test_kept_for_90_days(self):
        self.see()
        ProductView.objects.update(day=timezone.localdate() - timedelta(days=90))
        self.assertEqual(self.api('GET', 'me/views/')['products'], [])
        call_command('clean_logins', stdout=open('/dev/null', 'w'))
        self.assertFalse(ProductView.objects.exists())

    def test_admin_page(self):
        self.see(), self.see('soap'), self.see(token=False)
        self.order(total=600)
        self.assertEqual(self.client.get('/admin/interest/').status_code, 302)
        self.client.force_login(User.objects.create_superuser('owner@example.in', 'a-long-password', name='Owner'))
        page = self.client.get('/admin/interest/')
        self.assertContains(page, 'Asha Rao')
        self.assertContains(page, 'Soap, Blue kurta')
        self.assertContains(page, '1 of 2')
        self.assertEqual([f[1] for f in page.context['figures']], [3, 1, 2, 1])
        self.assertContains(self.client.get(f'/admin/interest/?product={self.soap.pk}&period=1&q=asha'), 'Who looked at Soap')
        self.assertNotContains(self.client.get('/admin/interest/?q=ravi'), 'Asha Rao')
        self.assertContains(self.client.get(f'/admin/customers/{self.user.pk}/'), 'Products viewed')


class Inbox(ShopTest):
    def titles(self):
        return [(n['title'], n['isNew']) for n in self.api('GET', 'me/notifications/', status=200)['results']]

    def test_orders_and_new_products(self):
        number = self.order(total=600)['id']  # no phone is needed for these
        with self.captureOnCommitCallbacks(execute=True):
            services.change_status(Order.objects.get(number=number).pk, 'packed', 'Owner')
            announce_product(self.soap)
        self.assertEqual(self.api('GET', 'me/')['unread'], 3)
        self.assertEqual(self.titles(), [('New in Fashion', True), ('Your order is packed', True), ('Your order is placed', True)])
        self.api('POST', 'me/notifications/', status=200)
        self.assertEqual(self.api('GET', 'me/')['unread'], 0)
        self.assertEqual({new for _, new in self.titles()}, {False})
        self.soap.is_active = False
        self.soap.save()
        self.assertEqual(len(self.titles()), 2)
        self.api('GET', 'me/notifications/', token=False, status=401)

    def test_other_people(self):
        self.order(total=600)
        announce_product(self.soap)
        Notice.objects.update(created_at=timezone.now() - timedelta(minutes=5))
        self.token = AuthToken.issue(User.objects.create_customer('9123456780', 'Ravi'))
        self.assertEqual(self.titles(), [])  # nothing from before they joined, and no one else's orders
