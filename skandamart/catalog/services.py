"""The catalogue that shoppers see, kept ready in the cache."""
from django.conf import settings
from django.core.cache import cache

from blog.models import Post

from .models import Category, Product, ShopSettings, SubCategory

KEY = 'catalog-bundle'


def forget_catalog():
    cache.delete(KEY)


def product_data(p):
    images = [i.file.url for i in p.images.all()]
    return {
        'id': p.slug, 'oldIds': [o.slug for o in p.old_slugs.all()], 'name': p.name, 'category': p.category.slug, 'subcategory': p.subcategory.slug if p.subcategory else '',
        'price': p.price, 'mrp': p.mrp, 'image': images[0] if images else '', 'images': images, 'art': p.art, 'color': p.color,
        'details': p.details, 'sizes': p.sizes or None, 'origin': p.origin, 'seller': p.seller,
        'featured': p.is_featured, 'returnable': p.is_returnable, 'createdAt': p.created_at.isoformat(),
        'soldOut': p.stock < 1, 'left': p.stock if 0 < p.stock <= 5 else None,
    }


def category_data(c):
    return {'id': c.slug, 'name': c.name, 'art': c.art, 'image': c.image.url if c.image else ''}


def subcategory_data(s):
    return {'id': s.slug, 'category': s.category.slug, 'name': s.name, 'image': s.image.url if s.image else ''}


def visible_products():
    return Product.objects.filter(is_active=True, category__is_active=True).select_related('category', 'subcategory').prefetch_related('images', 'old_slugs')


def find_product(slug):
    """A product that is on the shop, also by an address it had before."""
    return visible_products().filter(slug=slug).first() or visible_products().filter(old_slugs__slug=slug).first()


def visible_subcategories():
    return SubCategory.objects.filter(is_active=True, category__is_active=True).select_related('category')


def business_data(shop):
    """What customers may know about the business, for the policy and contact pages and the footer."""
    place = ' '.join(filter(None, [shop.business_state, shop.business_pincode]))
    return {
        'legalName': shop.legal_name, 'address': ', '.join(filter(None, [shop.business_address, shop.business_city, place])), 'gstin': shop.gstin,
        'email': shop.business_email, 'phone': shop.business_phone, 'hours': shop.support_hours, 'courtCity': shop.court_city,
        'grievanceOfficer': {'name': shop.officer_name, 'designation': shop.officer_designation, 'email': shop.officer_email, 'phone': shop.officer_phone},
    }


def shop_options():
    shop = ShopSettings.load()
    return {
        'business': business_data(shop),
        'codEnabled': shop.cod_enabled,
        'onlineEnabled': shop.online_enabled and bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET),
        'notice': shop.notice,
        'blog': Post.objects.visible().exists(),
    }


def catalog():
    bundle = cache.get(KEY)
    if bundle is None:
        bundle = {
            'categories': [category_data(c) for c in Category.objects.filter(is_active=True)],
            'subcategories': [subcategory_data(s) for s in visible_subcategories()],
            'products': [product_data(p) for p in visible_products().defer('description')],
            'settings': shop_options(),
        }
        # Saves clear this at once. The minute covers servers with separate caches.
        cache.set(KEY, bundle, 60)
    return bundle
