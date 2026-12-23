"""What search engines and link previews read about a page. The website shows the same, so both use these."""
from urllib.parse import urljoin

from django.conf import settings

from catalog.richtext import plain_text


def full(path):
    return urljoin(f'{settings.SITE_URL}/', path)


def _trail(steps):
    return {'@type': 'BreadcrumbList', 'itemListElement': [{'@type': 'ListItem', 'position': n, 'name': name, 'item': full(path)} for n, (name, path) in enumerate(steps, 1)]}


def _shop():
    return {'@type': 'Organization', 'name': 'SkandaMart', 'url': full('/'), 'logo': {'@type': 'ImageObject', 'url': full('/icon-512.png')}}


def product_trail(product):
    steps = [('Home', '/'), (product.category.name, f'/category/{product.category.slug}')]
    if product.subcategory and product.subcategory.is_active:
        steps.append((product.subcategory.name, f'/category/{product.category.slug}/{product.subcategory.slug}'))
    return steps


def product_seo(product):
    about = plain_text(product.description, 300) or '. '.join(product.details)
    short = plain_text(product.description, 100) or '. '.join(product.details[:2])
    path = f'/product/{product.slug}'
    return {
        'title': f'{product.seo_title or product.name} | SkandaMart',
        'description': product.seo_description or f'Buy {product.name} for ₹{product.price:,} on SkandaMart. {short}'.strip(),
        'data': {'@context': 'https://schema.org', '@graph': [
            {
                '@type': 'Product', 'name': product.name, 'description': about or product.name, 'sku': product.sku,
                **({'image': [full(i.file.url) for i in product.images.all()]} if product.images.all() else {}),
                'offers': {'@type': 'Offer', 'url': full(path), 'price': product.price, 'priceCurrency': 'INR', 'availability': f'https://schema.org/{"InStock" if product.stock > 0 else "OutOfStock"}'},
            },
            _trail([*product_trail(product), (product.name, path)]),
        ]},
    }


def post_seo(post):
    path = f'/blog/{post.slug}'
    return {
        'title': f'{post.seo_title or post.title} | SkandaMart',
        'description': post.seo_description or post.summary or plain_text(post.body, 160),
        'data': {'@context': 'https://schema.org', '@graph': [
            {
                '@type': 'BlogPosting', 'headline': post.title, 'description': post.summary or plain_text(post.body, 160), 'mainEntityOfPage': full(path), 'url': full(path),
                'image': [full(post.image.url if post.image else '/share.png')],
                'datePublished': post.published_at.isoformat(), 'dateModified': max(post.updated_at, post.published_at).isoformat(),
                'author': {'@type': 'Person', 'name': post.author} if post.author else _shop(), 'publisher': _shop(), 'inLanguage': 'en-IN',
            },
            _trail([('Home', '/'), ('Blog', '/blog'), (post.title, path)]),
        ]},
    }
