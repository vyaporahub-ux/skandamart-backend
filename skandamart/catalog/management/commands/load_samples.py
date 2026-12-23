import json
import random
from datetime import timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from catalog.models import Category, Product, ShopSettings, SubCategory
from orders.models import Coupon, Order, OrderEvent, OrderItem, ReturnRequest

PEOPLE = [
    ('Asha R.', 'Bengaluru', 'Karnataka', '560001', 12.9767, 77.6010), ('Imran K.', 'Hyderabad', 'Telangana', '500001', 17.3850, 78.4867),
    ('Meena S.', 'Chennai', 'Tamil Nadu', '600001', 13.0827, 80.2707), ('Rohit P.', 'Pune', 'Maharashtra', '411001', 18.5204, 73.8567),
    ('Divya N.', 'Kochi', 'Kerala', '682001', 9.9312, 76.2673), ('Karan G.', 'Jaipur', 'Rajasthan', '302001', 26.9124, 75.7873),
    ('Farah A.', 'Lucknow', 'Uttar Pradesh', '226001', 26.8467, 80.9462), ('Suresh B.', 'Bhubaneswar', 'Odisha', '751001', 20.2961, 85.8245),
    ('Neha T.', 'Indore', 'Madhya Pradesh', '452001', 22.7196, 75.8577), ('Joseph D.', 'Panaji', 'Goa', '403001', 15.4909, 73.8278),
]


class Command(BaseCommand):
    help = 'Fills an empty shop with sample products and 64 made-up orders.'

    @transaction.atomic
    def handle(self, **options):
        if Product.objects.exists() or Order.objects.exists():
            raise CommandError('The shop already has products or orders, so nothing was changed.')
        data = json.loads((Path(__file__).parent / 'sample_catalog.json').read_text())
        categories, subs = {}, {}
        for i, c in enumerate(data['categories'], 1):
            categories[c['id']] = Category.objects.create(name=c['name'], slug=c['id'], art=c['art'], position=i)
        for sub in data['subcategories']:
            subs[sub['id']] = SubCategory.objects.create(name=sub['name'], slug=sub['id'], category=categories[sub['category']])
        products = [
            Product.objects.create(
                name=p['name'], slug=p['id'], sku=p['sku'], category=categories[p['category']], subcategory=subs[p['subcategory']],
                is_featured=p['featured'], is_returnable=p['returnable'], **{k: p[k] for k in ('price', 'mrp', 'stock', 'art', 'color', 'details', 'sizes')},
            ) for p in data['products']
        ]
        ShopSettings.load()
        Coupon.objects.create(code='WELCOME10', value=10, min_order=499, max_discount=150, is_active=False)
        self._orders(products)
        self.stdout.write(self.style.SUCCESS('Added sample categories, products and orders.'))

    def _orders(self, products):
        pick = random.Random(7)  # the same sample every time
        now = timezone.now()
        # Numbers starting with 0 cannot belong to anyone.
        users = [User.objects.create(phone=f'{i:010d}', name=p[0], is_sample=True) for i, p in enumerate(PEOPLE, 1)]
        S, P, M = Order.Status, Order.PaymentStatus, Order.Method
        times = sorted(now - timedelta(days=58 * pick.random() ** 1.3, hours=1) for _ in range(64))
        for i, placed in enumerate(times):
            person = pick.randrange(len(PEOPLE))
            name, city, state, pincode, lat, lng = PEOPLE[person]
            chosen = pick.sample(products, pick.randint(1, 3))
            lines = [(p, pick.choice(p.sizes) if p.sizes else '', 2 if pick.random() > .8 else 1) for p in chosen]
            subtotal = sum(p.price * q for p, _, q in lines)
            age = (now - placed).days
            path = [S.NEW, S.CANCELLED] if pick.random() < .08 else [S.NEW, S.PACKED, S.SHIPPED, S.DELIVERED][:4 if age > 8 else 3 if age > 4 else 2 if age > 1 else 1]
            status, online = path[-1], pick.random() > .45
            paid = (P.REFUNDED if online else P.NOT_NEEDED) if status == S.CANCELLED else P.PAID if online or status == S.DELIVERED else P.PENDING
            sent = status in (S.SHIPPED, S.DELIVERED)
            order = Order.objects.create(
                user=users[person], is_sample=True, created_at=placed, status=status, name=name, phone=users[person].phone,
                line1=f'{10 + i}, Sample Street', city=city, state=state, pincode=pincode, latitude=lat, longitude=lng,
                subtotal=subtotal, delivery=0 if subtotal >= 499 else 49, total=subtotal + (0 if subtotal >= 499 else 49),
                payment_method=M.RAZORPAY if online else M.COD, payment_status=paid,
                courier='Sample Courier' if sent else '', tracking=f'SAMPLE{i}' if sent else '',
            )
            OrderItem.objects.bulk_create(OrderItem(order=order, product=p, product_slug=p.slug, name=p.name, size=size, price=p.price, qty=q) for p, size, q in lines)
            for step, s in enumerate(path):
                OrderEvent.objects.create(order=order, status=s.label.lower() if step else s.value, by='Sample data' if step else 'Customer', at=min(now, placed + timedelta(days=1.7 * step)))
            if status == S.DELIVERED and i % 13 == 5:
                refunded = i % 2 == 0
                ReturnRequest.objects.create(order=order, status='refunded' if refunded else 'requested', reason='Damaged on arrival' if refunded else 'Wrong size', amount=subtotal, created_at=min(now, placed + timedelta(days=7)))
                if refunded:
                    order.payment_status = P.REFUNDED
                    order.save()
