import re
from datetime import date, timedelta

from django.core import mail
from django.test import override_settings
from django.utils import timezone

from accounts.models import AuthToken, User
from accounts.states import STATES, find_state
from catalog.models import Product, ShopSettings
from orders import invoices, services
from orders.models import Coupon, Invoice, InvoiceCounter, Order, OrderEvent, OrderItem
from panel.forms import is_gstin

from .helpers import sign
from .test_panel import PanelTest

GSTIN = '29AAPFU0939F1ZR'


class FlowTest(PanelTest):
    def setUp(self):
        super().setUp()
        shop = ShopSettings.load()
        for name, value in {'legal_name': 'Skanda Traders', 'gstin': GSTIN, 'business_address': '1 Market Road', 'business_city': 'Bengaluru', 'business_state': 'Karnataka', 'business_pincode': '560002'}.items():
            setattr(shop, name, value)
        shop.save()
        Product.objects.filter(sku='K1').update(hsn='6205', gst_rate=5)
        Product.objects.filter(sku='S1').update(hsn='3401', gst_rate=18)

    def two_items(self, **extra):
        body = {'lines': [{'id': 'blue-kurta', 'size': 'M', 'qty': 1}, {'id': 'soap', 'qty': 1}], 'address': self.address.pk, 'payment': 'cod', 'total': 449, **extra}
        return Order.objects.get(number=self.api('POST', 'orders/', body, status=201)['id'])

    def deliver(self, order):
        for step in ('packed', 'shipped', 'delivered'):
            services.change_status(order.pk, step, 'x')


class InvoiceTest(FlowTest):
    def test_words_and_shares(self):
        self.assertEqual(invoices.in_words(1234567), 'twelve lakh thirty-four thousand five hundred sixty-seven')
        self.assertEqual(invoices.in_words(10_000_000), 'one crore')
        for amount in range(0, 400, 7):
            parts = invoices.share_out(amount, [333, 333, 334, 1])
            self.assertEqual(sum(parts), amount)
            self.assertTrue(all(p >= 0 for p in parts))
        self.assertEqual([invoices.financial_year(date(2027, 3, 31)), invoices.financial_year(date(2027, 4, 1)), invoices.financial_year(date(2099, 5, 1))], ['26-27', '27-28', '99-00'])

    def test_gstin_and_states(self):
        self.assertTrue(is_gstin('27AAPFU0939F1ZV'))
        self.assertTrue(is_gstin(GSTIN))
        for wrong in ('27AAPFU0939F1ZW', '27AAPFU0939F1Z', '', 'x' * 15):
            self.assertFalse(is_gstin(wrong))
        self.assertEqual([find_state(s) for s in ('tamil nadu', 'Jammu & Kashmir', 'Orissa', 'NEW DELHI', 'Narnia')], ['Tamil Nadu', 'Jammu and Kashmir', 'Odisha', 'Delhi', None])
        self.assertEqual((len(STATES), len(set(STATES.values()))), (36, 36))

    def test_tax_within_the_state(self):
        Coupon.objects.create(code='TEN', value=10)
        data = invoices.issue(self.two_items(coupon='TEN', total=409).pk).data
        self.assertEqual((data['title'], data['same_state'], data['state_tax'], data['sum']['total']), ('Tax invoice', True, 'SGST', 40900))
        for line in data['lines']:
            self.assertEqual(line['taxable'] + line['tax'], line['total'])
            self.assertEqual(line['tax'] % 2, 0)
            self.assertAlmostEqual(line['taxable'] * line['rate'] / 10_000, line['tax'], delta=1.5)
        self.assertEqual((data['sum']['discount'], data['sum']['delivery']), (4000, 4900))
        self.assertEqual(data['words'], 'Rupees four hundred nine only')

    def test_tax_to_another_state_and_union_territory(self):
        self.address.state = 'Tamil Nadu'
        self.address.save()
        data = invoices.issue(self.two_items().pk).data
        self.assertEqual((data['same_state'], data['buyer']['code'], data['sum']['total']), (False, '33', 44900))
        self.assertTrue(all(abs(x['total'] * x['rate'] / (10_000 + x['rate']) - x['tax']) <= 0.5 for x in data['lines']))

    def test_titles(self):
        Product.objects.update(gst_rate=0)
        self.assertEqual(invoices.issue(self.two_items().pk).data['title'], 'Bill of supply')
        Product.objects.filter(sku='K1').update(gst_rate=5)
        self.assertEqual(invoices.issue(self.two_items().pk).data['title'], 'Invoice-cum-bill of supply')
        ShopSettings.objects.update(gstin='')
        from django.core.cache import cache
        cache.clear()
        plain = invoices.issue(self.two_items().pk).data
        self.assertEqual((plain['title'], plain['sum']['tax'], plain['has_tax']), ('Invoice', 0, False))

    def test_numbers_have_no_gaps_and_invoices_never_change(self):
        first, second = self.two_items(), self.two_items()
        Product.objects.filter(sku='K1').update(hsn='')
        OrderItem.objects.update(hsn='')
        with self.assertRaisesMessage(services.OrderError, 'HSN code and GST rate of Blue kurta'):
            invoices.issue(first.pk)  # a failed one must not use up a number
        Product.objects.filter(sku='K1').update(hsn='6205')
        made = [invoices.issue(first.pk), invoices.issue(second.pk), invoices.issue(first.pk)]
        year = invoices.financial_year(timezone.localdate())
        self.assertEqual([i.number for i in made], [f'SM/{year}/000001', f'SM/{year}/000002', f'SM/{year}/000001'])
        self.assertLessEqual(len(made[0].number), 16)
        ShopSettings.objects.update(legal_name='Changed')
        Order.objects.update(name='Changed')
        self.assertEqual(Invoice.objects.get(order=first).data['seller']['name'], 'Skanda Traders')
        self.assertEqual(InvoiceCounter.objects.get().last, 2)

    def test_samples_take_no_number(self):
        order = self.two_items()
        Order.objects.update(is_sample=True)
        self.assertEqual(invoices.issue(order.pk).number, 'SAMPLE')
        self.assertEqual((Invoice.objects.count(), InvoiceCounter.objects.get().last), (0, 0))

    def test_packing_makes_the_invoice_and_the_shopper_can_open_it(self):
        self.client.force_login(self.owner)
        order = self.two_items()
        self.assertIsNone(self.api('GET', f'orders/{order.number}/')['invoice'])
        self.post(f'orders/{order.number}/', action='packed')
        invoice = self.api('GET', f'orders/{order.number}/')['invoice']
        self.client.logout()
        page = self.client.get(invoice['url'])
        self.assertContains(page, invoice['number'])
        self.assertContains(page, GSTIN)
        self.assertEqual(self.client.get('/api/invoice/made-up/').status_code, 410)

    def test_packing_still_works_without_business_details(self):
        ShopSettings.objects.update(legal_name='')
        from django.core.cache import cache
        cache.clear()
        self.client.force_login(self.manager)
        order = self.two_items()
        self.post(f'orders/{order.number}/', action='packed')
        self.assertContains(self.client.get(f'/admin/orders/{order.number}/'), 'Add your business name in Settings')
        self.assertEqual(Order.objects.get().status, 'packed')

    def test_settings_check_the_gstin(self):
        self.client.force_login(self.owner)
        good = {'delivery_charge': 49, 'low_stock_at': 10, 'return_days': 7, 'gstin': GSTIN.lower(), 'business_state': 'Karnataka'}
        self.assertEqual(self.post('settings/', **{**good, 'gstin': '29AAPFU0939F1ZA'}).status_code, 400)
        self.assertEqual(self.post('settings/', **{**good, 'business_state': 'Goa'}).status_code, 400)
        self.assertEqual(self.post('settings/', **good).status_code, 302)
        self.assertEqual(ShopSettings.objects.get().gstin, GSTIN)


class StickerTest(FlowTest):
    def test_sticker(self):
        order = self.two_items()
        self.assertEqual(self.client.get('/admin/orders/stickers/').status_code, 302)
        self.client.force_login(self.manager)
        page = self.client.get(f'/admin/orders/stickers/?order={order.number}')
        for text in ('collect', '₹449', '560001', '+91 98765 43210', 'Skanda Traders', order.number):
            self.assertContains(page, text)
        self.assertEqual(page.content.count(b'class="qr"'), 2)
        self.assertContains(self.client.get('/admin/orders/stickers/?paper=a4&status=new'), 'class="sheet"')
        self.assertEqual(self.client.get('/admin/orders/stickers/?status=delivered').status_code, 302)

    def test_paid_orders_say_prepaid(self):
        order = self.two_items()
        Order.objects.update(payment_method='razorpay', payment_status='paid')
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(f'/admin/orders/stickers/?order={order.number}'), 'PREPAID')


class CustomerActionsTest(FlowTest):
    def test_cancel_until_it_is_sent(self):
        order = self.two_items()
        self.assertTrue(self.api('GET', f'orders/{order.number}/')['canCancel'])
        self.api('POST', f'orders/{order.number}/cancel/', {'reason': 'Ordered by mistake'}, status=200)
        order.refresh_from_db()
        self.soap.refresh_from_db()
        self.assertEqual((order.status, order.cancel_reason, order.payment_status, self.soap.stock), ('cancelled', 'Ordered by mistake', 'not_needed', 3))
        self.api('POST', f'orders/{order.number}/cancel/', {}, status=409)
        sent = self.two_items()
        services.change_status(sent.pk, 'packed', 'x')
        services.change_status(sent.pk, 'shipped', 'x')
        self.api('POST', f'orders/{sent.number}/cancel/', {}, status=409)

    def test_cancelling_a_paid_order_makes_a_refund_due(self):
        started = self.order('razorpay', 600)
        rp = started['razorpay']['order_id']
        self.razorpay.pay(rp, 60000)
        self.api('POST', 'payments/razorpay/done/', {'razorpay_order_id': rp, 'razorpay_payment_id': 'pay_1', 'razorpay_signature': sign('key-secret', f'{rp}|pay_1')}, status=200)
        self.api('POST', f'orders/{started["id"]}/cancel/', {}, status=200)
        self.assertEqual(Order.objects.get().payment_status, 'refund_due')

    def test_return(self):
        order = self.two_items()
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'It arrived damaged'}, status=409)
        self.deliver(order)
        options = self.api('GET', f'orders/{order.number}/')['returnOptions']
        self.assertEqual(options['until'], (timezone.localdate() + timedelta(days=7)).isoformat())
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'Because'}, status=400)
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'I changed my mind', 'note': 'Too blue'}, status=200)
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'I changed my mind'}, status=409)
        order = Order.objects.get()
        self.assertEqual((order.return_request.reason, order.return_request.status), ('I changed my mind. Too blue', 'requested'))

    def test_return_limits(self):
        Product.objects.filter(sku='S1').update(is_returnable=False)
        order = self.two_items()
        self.deliver(order)
        self.assertTrue(self.api('GET', f'orders/{order.number}/')['returnOptions']['limited'])
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'I changed my mind'}, status=400)
        OrderEvent.objects.filter(status='delivered').update(at=timezone.now() - timedelta(days=8))
        self.assertIsNone(self.api('GET', f'orders/{order.number}/')['returnOptions'])
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'It arrived damaged'}, status=409)

    def test_not_for_other_people(self):
        order = self.two_items()
        other = AuthToken.issue(User.objects.create_customer('9000000001'))
        self.api('POST', f'orders/{order.number}/cancel/', {}, token=other, status=404)
        self.api('POST', f'orders/{order.number}/return/', {'reason': 'x'}, token=other, status=404)

    def test_state_names(self):
        base = {'name': 'Asha', 'phone': '9876543210', 'line1': '4 Lake View', 'city': 'X town', 'pincode': '570001'}
        self.assertEqual(self.api('POST', 'addresses/', {**base, 'state': 'tamilnadu'}, status=201)['state'], 'Tamil Nadu')
        self.assertIn('state', self.api('POST', 'addresses/', {**base, 'state': 'Atlantis'}, status=400)['fields'])


class EmailTest(FlowTest):
    def add(self, email='Asha@Example.in'):
        self.api('POST', 'me/email/', {'email': email}, status=200)
        return re.search(r'\d{6}', mail.outbox[-1].subject)[0]

    def test_email_is_added_only_after_the_code(self):
        self.api('POST', 'me/email/', {'email': 'nonsense'}, status=400)
        code = self.add()
        self.assertEqual(self.api('GET', 'me/')['email'], '')
        self.api('POST', 'me/email/verify/', {'email': 'other@example.in', 'code': code}, status=400)
        self.assertEqual(self.api('POST', 'me/email/verify/', {'email': 'asha@example.in', 'code': code}, status=200)['email'], 'asha@example.in')
        self.api('PATCH', 'me/', {'name': 'Asha R', 'email': 'sneaky@example.in'}, status=200)
        self.assertEqual(User.objects.get(pk=self.user.pk).contact_email, 'asha@example.in')
        self.assertEqual(self.api('DELETE', 'me/email/', status=200)['email'], '')

    def test_it_never_mixes_with_staff_login(self):
        code = self.add('owner@example.in')
        self.api('POST', 'me/email/verify/', {'email': 'owner@example.in', 'code': code}, status=200)
        self.assertEqual(User.objects.get(email='owner@example.in'), self.owner)

    @override_settings(SITE_URL='https://shop.example')
    def test_order_emails(self):
        self.two_items()
        self.assertEqual(len(mail.outbox), 0)
        User.objects.filter(pk=self.user.pk).update(contact_email='asha@example.in')
        order = self.two_items()
        self.assertEqual(mail.outbox[0].to, ['asha@example.in'])
        self.assertIn(f'https://shop.example/account/orders/{order.number}', mail.outbox[0].body)
        self.api('POST', f'orders/{order.number}/cancel/', {}, status=200)
        self.assertIn('is cancelled', mail.outbox[1].subject)
