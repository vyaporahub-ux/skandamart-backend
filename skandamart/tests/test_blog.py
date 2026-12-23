import json
import re
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from accounts.models import User
from api import pages
from blog.models import Post
from catalog.models import Product
from catalog.richtext import clean_html, plain_text

from .helpers import ShopTest, picture

INDEX = '<!doctype html><html><head><!-- page:start --><title>Home</title><!-- page:end --><script src="/assets/a.js"></script></head><body><div id="root"></div></body></html>'
BODY = '<h2>How to wash</h2><p>Use <strong>cold</strong> water. See <a href="/product/blue-kurta">this kurta</a>.</p>'


class RichTextTest(ShopTest):
    def test_only_plain_formatting_stays(self):
        src = f'/media/content/{"a" * 32}.webp'
        good = f'<h2>A</h2><p><strong>b</strong> <em>c</em><br>d</p><ul><li><p>e</p></li></ul><blockquote><p>f</p></blockquote><hr><img src="{src}" alt="g" width="10" height="5" loading="lazy">'
        self.assertEqual(clean_html(good), good)
        self.assertEqual(clean_html(clean_html(good)), good)
        for bad in (
            '<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '<p onclick="x()">a</p>', '<a href="javascript:alert(1)">a</a>', '<a href=" jAvascript:alert(1)">a</a>', '<a href="data:text/html,x">a</a>',
            '<svg onload=alert(1)></svg>', '<iframe src="https://evil.test"></iframe>', '<style>p{}</style>', '<p style="position:fixed">a</p>', '<form action="https://evil.test"><input></form>', '<h2 id="root" class="x">a</h2>',
            '<img src="https://evil.test/a.png">', f'<img src="https://evil.test/?/content/{"a" * 32}.webp">', f'<img src="{src}" srcset="https://evil.test 2x" onload="x()">', '<math><mi//xlink:href="data:x,<script>alert(1)</script>">',
        ):
            self.assertNotRegex(clean_html(bad), r'(?i)script|onerror|onclick|onload|evil|style|<svg|<iframe|<form|<input|class=|id=|data:', bad)
        self.assertEqual(clean_html('<p>a</p><p></p><p><br></p><p>b</p>'), '<p>a</p><p>b</p>')
        self.assertIn('rel="noopener"', clean_html('<a href="https://other.test">a</a>'))
        for empty in ('', None, '<p></p>', '<p>&nbsp;</p><p><br></p>', '<h2> </h2>'):
            self.assertEqual(clean_html(empty), '')
        self.assertEqual(plain_text('<h2>Fish &amp; chips</h2><p>A&lt;b</p>'), 'Fish & chips A<b')


class BlogTest(ShopTest):
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_superuser('owner@example.in', 'plum-arch-saree-9', name='Satya K')
        self.client.force_login(self.owner)

    def save(self, post=None, do='publish', **data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f'/admin/blog/{post.pk}/' if post else '/admin/blog/new/', {'title': 'Caring for cotton', 'summary': 'Three simple steps.', 'body': BODY, 'do': do, **data})

    def test_writing(self):
        self.assertContains(self.client.get('/admin/blog/new/'), 'value="Satya K"')
        self.assertEqual(self.save(title='').status_code, 400)
        self.assertEqual(self.save(body='<p></p>').status_code, 400)
        self.assertEqual(self.save(photo=picture()).status_code, 400)  # no words for the picture
        self.assertEqual(Post.objects.count(), 0)
        self.assertEqual(self.save(do='draft', summary='', body='').status_code, 302)
        post = Post.objects.get()
        self.assertEqual((post.slug, post.is_published, post.published_at), ('caring-for-cotton', False, None))
        self.api('GET', 'blog/caring-for-cotton/', status=404)
        self.assertEqual(self.api('GET', 'blog/')['results'], [])
        self.assertIs(self.api('GET', 'catalog/')['settings']['blog'], False)

        self.assertEqual(self.save(post, body=BODY + '<script>alert(1)</script>', photo=picture(), image_alt='A kurta').status_code, 302)
        found = self.api('GET', 'blog/caring-for-cotton/', status=200)
        self.assertEqual((found['title'], found['minutes'], found['imageAlt']), ('Caring for cotton', 1, 'A kurta'))
        self.assertNotIn('script', found['body'])
        self.assertEqual(found['seo']['data']['@graph'][0]['headline'], 'Caring for cotton')
        self.assertIs(self.api('GET', 'catalog/')['settings']['blog'], True)
        self.assertContains(self.client.get('/sitemap.xml'), '/blog/caring-for-cotton</loc>')

        self.assertEqual(self.save(post, slug='Cotton Care!', image_alt='A kurta').status_code, 302)
        self.assertEqual(self.api('GET', 'blog/caring-for-cotton/')['id'], 'cotton-care')
        self.save()  # the same title again can't take the old address
        self.assertEqual(Post.objects.order_by('pk').last().slug, 'caring-for-cotton-2')
        for path in ('', '?show=draft', '?show=scheduled', '?show=published', '?q=cotton'):
            self.assertEqual(self.client.get(f'/admin/blog/{path}').status_code, 200)

        post.refresh_from_db()
        image = post.image
        self.save(post, do='draft', slug='cotton-care')
        self.api('GET', 'blog/cotton-care/', status=404)
        self.client.post(f'/admin/blog/{post.pk}/', {'delete': '1'})
        self.assertFalse(Post.objects.filter(pk=post.pk).exists())
        self.assertFalse(image.storage.exists(image.name))

    def test_schedule(self):
        later = timezone.localtime() + timedelta(days=1)
        self.save(published_at=later.strftime('%Y-%m-%dT%H:%M'))
        self.api('GET', 'blog/caring-for-cotton/', status=404)
        self.assertNotContains(self.client.get('/sitemap.xml'), 'blog')
        self.assertEqual(self.client.get('/blog/caring-for-cotton').status_code, 404)
        self.assertContains(self.client.get('/admin/blog/'), 'Scheduled')
        Post.objects.update(published_at=timezone.now())
        self.api('GET', 'blog/caring-for-cotton/', status=200)

    def test_pages(self):
        for n in range(11):
            Post.objects.create(title=f'Post {n}', summary='x', body='<p>x</p>', is_published=True, published_at=timezone.now() - timedelta(days=n))
        first, second = self.api('GET', 'blog/'), self.api('GET', 'blog/?page=2')
        self.assertEqual((len(first['results']), len(second['results']), first['pages'], first['results'][0]['id']), (9, 2, 2, 'post-0'))
        for page in ('0', '3', 'x', '-1', '9' * 30):
            self.api('GET', f'blog/?page={page}', status=404)
            self.assertEqual(self.client.get(f'/blog?page={page}').status_code, 404)
        self.assertContains(self.client.get('/blog?page=2'), 'rel="canonical" href="http://localhost:5173/blog?page=2"')

    def test_editor_pictures(self):
        done = self.client.post('/admin/editor/picture/', {'picture': picture()}).json()
        self.assertEqual((done['width'], done['height']), (1200, 600))
        self.assertIn(done['src'], clean_html(f'<img src="{done["src"]}" alt="a">'))
        self.assertIn('error', self.client.post('/admin/editor/picture/', {'picture': SimpleUploadedFile('a.png', b'no')}).json())
        self.assertEqual(self.client.post('/admin/editor/picture/').status_code, 400)
        self.assertEqual(self.client.get('/admin/editor/picture/').status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post('/admin/editor/picture/', {'picture': picture()}).status_code, 302)

    def test_product_description(self):
        data = {'name': 'Blue kurta', 'slug': 'blue-kurta', 'sku': 'K1', 'category': self.category.pk, 'price': 300, 'mrp': 500, 'stock': 5, 'sizes': 'M, L', 'is_active': 'on'}
        with self.captureOnCommitCallbacks(execute=True):
            answer = self.client.post(f'/admin/products/{self.kurta.pk}/', {**data, 'description': '<h2>Soft cotton</h2><p onclick="x">Made for summer.</p>', 'seo_title': 'Blue cotton kurta for men'})
        self.assertEqual(answer.status_code, 302)
        found = self.api('GET', 'products/blue-kurta/')
        self.assertEqual(found['description'], '<h2>Soft cotton</h2><p>Made for summer.</p>')
        self.assertEqual(found['seo']['title'], 'Blue cotton kurta for men | SkandaMart')
        self.assertEqual(found['seo']['description'], 'Buy Blue kurta for ₹300 on SkandaMart. Soft cotton Made for summer.')
        self.assertNotIn('description', self.api('GET', 'catalog/')['products'][0])


class SearchPagesTest(ShopTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(pages._index.update, at=None, html=pages.PLAIN)
        (Path(folder.name) / 'index.html').write_text(INDEX, encoding='utf-8')
        self.enterContext(override_settings(WEB_DIST=folder.name))
        self.post = Post.objects.create(title='Cotton </script><b>care', slug='cotton', summary='Three "simple" steps', body=BODY, is_published=True, published_at=timezone.now())

    def read(self, path, status=200):
        answer = self.client.get(path)
        self.assertEqual(answer.status_code, status, path)
        html = answer.content.decode()
        self.assertEqual((html.count('<title>'), html.count('id="root"'), html.count('/assets/a.js')), (1, 1, 1))
        return html

    def test_everything_is_in_the_page(self):
        Product.objects.filter(pk=self.kurta.pk).update(description='<p>Made for summer.</p>')
        html = self.read('/product/blue-kurta')
        for text in ('<title>Blue kurta | SkandaMart</title>', '<h1 class="text-3xl">Blue kurta</h1>', '<p>Made for summer.</p>', 'og:type" content="product"', 'price:amount" content="300"', 'og:image" content="http://localhost:5173/share.png"', 'rel="canonical" href="http://localhost:5173/product/blue-kurta"', '/category/fashion/kurtas"'):
            self.assertIn(text, html)
        html = self.read('/blog/cotton')
        for text in ('<h2>How to wash</h2>', 'content="Three &quot;simple&quot; steps"', 'og:type" content="article"', 'Cotton &lt;/script&gt;&lt;b&gt;care'):
            self.assertIn(text, html)
        data = json.loads(re.search(r'application/ld\+json">(.*?)</script>', html, re.S)[1])
        self.assertEqual(data['@graph'][0]['headline'], 'Cotton </script><b>care')
        self.assertIn('href="/blog/cotton"', self.read('/blog'))
        self.assertIn('href="/product/blue-kurta"', self.read('/category/fashion'))
        self.assertIn('<title>Kurtas in Fashion | SkandaMart</title>', self.read('/category/fashion/kurtas/'))

    def test_missing_and_moved(self):
        for path in ('/product/nothing', '/category/nothing', '/category/fashion/nothing', '/blog/nothing', '/blog/a/b/c', '/product/', '/product/a.b'):
            html = self.read(path, 404)
            self.assertIn('content="noindex"', html)
            self.assertNotIn('canonical', html)
        self.kurta.slug = 'new-kurta'
        self.kurta.save()
        self.post.slug = 'new-cotton'
        self.post.save()
        for old, new in (('/product/blue-kurta', '/product/new-kurta'), ('/blog/cotton', '/blog/new-cotton')):
            answer = self.client.get(old)
            self.assertEqual((answer.status_code, answer.url), (301, new))
        Product.objects.filter(pk=self.kurta.pk).update(is_active=False)
        self.read('/product/new-kurta', 404)

    def test_before_the_website_is_built(self):
        with override_settings(WEB_DIST='/nowhere'):
            self.assertContains(self.client.get('/product/blue-kurta'), '<title>Blue kurta | SkandaMart</title>')
