"""
Products, categories and the blog, sent with their real title, text and links.

nginx asks Django for these addresses (see deploy/nginx.conf). Django takes the
website's index.html and fills it in, so search engines and link previews can
read the page without running any code. In a browser, React then takes over.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.paginator import Paginator
from django.http import HttpResponse, HttpResponsePermanentRedirect
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from django.views.decorators.cache import cache_control

from blog.models import Post
from blog.services import find_post, more_posts
from catalog.models import Category
from catalog.services import find_product, visible_products, visible_subcategories

from .seo import full, post_seo, product_seo, product_trail

START, END, ROOT = '<!-- page:start -->', '<!-- page:end -->', '<div id="root"></div>'
# Used until the website has been built
PLAIN = f'<!doctype html><html lang="en-IN"><head><meta charset="utf-8">{START}{END}</head><body>{ROOT}</body></html>'
POSTS_ON_PAGE = 9
_index = {'at': None, 'html': PLAIN}


def _website():
    """The built index.html, read again when a new build replaces it."""
    file = Path(settings.WEB_DIST) / 'index.html'
    try:
        at = file.stat().st_mtime_ns
        if at != _index['at']:
            html = file.read_text(encoding='utf-8')
            _index.update(at=at, html=html if START in html and END in html and ROOT in html else PLAIN)
    except OSError:
        _index.update(at=None, html=PLAIN)
    return _index['html']


def _page(template, status=200, *, path='', title, description='', image='', image_alt='', kind='website', data=None, hidden=False, **context):
    head = render_to_string('api/page_head.html', {
        'url': full(path), 'title': title, 'description': description, 'image': full(image or '/share.png'), 'image_alt': image_alt or 'SkandaMart', 'has_image': bool(image), 'kind': kind, 'hidden': hidden,
        # "<" can't end the script early when it is written like this
        'data': mark_safe(json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')) if data else '',  # noqa: S308
        **context,
    })
    body = render_to_string(template, {'categories': Category.objects.filter(is_active=True), 'has_blog': Post.objects.visible().exists(), **context})
    html = _website()
    before, after = html[:html.index(START)], html[html.index(END) + len(END):]
    return HttpResponse(before + head + after.replace(ROOT, f'<div id="root"><div class="server-page">{body}</div></div>', 1), status=status)


def missing(request, *args, **kwargs):
    return _page('api/page_missing.html', 404, title='Page not found | SkandaMart', hidden=True)


@cache_control(no_cache=True)
def product(request, slug):
    found = find_product(slug)
    if not found:
        return missing(request)
    if found.slug != slug:
        return HttpResponsePermanentRedirect(f'/product/{found.slug}')
    photo = found.images.first()
    return _page('api/page_product.html', path=f'/product/{slug}', **product_seo(found), image=photo.file.url if photo else '', image_alt=found.name, kind='product', product=found, trail=product_trail(found))


@cache_control(no_cache=True)
def category(request, slug, sub=''):
    if sub:
        found = visible_subcategories().filter(slug=sub, category__slug=slug).first()
        products = visible_products().filter(subcategory=found)
    else:
        found = Category.objects.filter(slug=slug, is_active=True).first()
        products = visible_products().filter(category=found)
    if not found:
        return missing(request)
    title = f'{found.name} in {found.category.name}' if sub else found.name
    return _page(
        'api/page_category.html', path=f'/category/{slug}' + (f'/{sub}' if sub else ''), title=f'{title} | SkandaMart',
        description=f'Shop {found.name.lower()} online on SkandaMart. All prices include taxes.', heading=found.name, products=products, subs=[] if sub else visible_subcategories().filter(category=found), slug=slug,
    )


@cache_control(no_cache=True)
def blog(request):
    number = request.GET.get('page', '1')
    pages = Paginator(Post.objects.visible(), POSTS_ON_PAGE)
    if not number.isdecimal() or not 1 <= int(number) <= pages.num_pages:
        return missing(request)
    page = pages.page(int(number))
    return _page('api/page_blog.html', path='/blog' + (f'?page={page.number}' if page.number > 1 else ''), title=f'Blog{f", page {page.number}" if page.number > 1 else ""} | SkandaMart', description=settings.BLOG_DESCRIPTION, page=page)


@cache_control(no_cache=True)
def post(request, slug):
    found = find_post(slug)
    if not found:
        return missing(request)
    if found.slug != slug:
        return HttpResponsePermanentRedirect(f'/blog/{found.slug}')
    return _page('api/page_post.html', path=f'/blog/{slug}', **post_seo(found), image=found.image.url if found.image else '', image_alt=found.image_alt, kind='article', post=found, more=more_posts(found))
