from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from catalog.models import Category, Product, ShopSettings, SubCategory

from notifications.push import announce_product

from ..access import staff_only
from ..forms import CategoryForm, ProductForm, StockForm, SubCategoryForm
from ..tables import Column, link, make_filters, make_table
from ..templatetags.panel import BAD, GOOD, WAIT, count, picture, rupees, tag, visible_tag
from .records import Records, records_page


def _tile(item, text):
    return format_html('<span class="flex items-center gap-4"><span class="flex size-12 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-lilac">{}</span><span>{}</span></span>', picture(item), text)


@staff_only
def categories(request):
    return records_page(request, Records(
        'Categories', 'category', form=CategoryForm, empty='Add your first category to start building the shop.', intro='The first six show as arches on the home page.',
        rows=lambda r: Category.objects.annotate(product_count=Count('products', distinct=True), sub_count=Count('subcategories', distinct=True)).order_by('position', 'name'),
        new=lambda r: {'position': (Category.objects.aggregate(last=Max('position'))['last'] or 0) + 1},
        columns=[
            Column('Category', lambda c: _tile(c, c.name)), Column('Position', lambda c: c.position, right=True),
            Column('Subcategories', lambda c: link(f'{reverse("panel:subcategories")}?category={c.pk}', c.sub_count), right=True),
            Column('Products', lambda c: link(f'{reverse("panel:products")}?category={c.pk}', c.product_count), right=True),
            Column('On the shop', lambda c: visible_tag(c.is_active)),
        ],
    ))


def _id(request, name):
    value = request.GET.get(name, '')
    return int(value) if value.isdecimal() and len(value) < 12 else None


@staff_only
def subcategories(request):
    wanted = _id(request, 'category')

    def rows(request):
        found = SubCategory.objects.select_related('category').annotate(product_count=Count('products')).order_by('category__position', 'name')
        return found.filter(category=wanted) if wanted else found

    return records_page(request, Records(
        'Subcategories', 'subcategory', form=SubCategoryForm, empty='No subcategories here yet.', rows=rows, new=lambda r: {'category': wanted},
        extra=lambda r, found: {'filters': make_filters(r, count(found.count(), 'subcategory', 'subcategories'), selects=[('category', 'Category', [(str(c.pk), c.name) for c in Category.objects.all()])])},
        columns=[
            Column('Subcategory', lambda s: _tile(s, s.name)), Column('Category', lambda s: s.category.name),
            Column('Products', lambda s: link(f'{reverse("panel:products")}?sub={s.pk}', s.product_count), right=True),
            Column('On the shop', lambda s: visible_tag(s.is_active)),
        ],
    ))


def _search(found, request):
    for word in request.GET.get('q', '')[:100].split():
        found = found.filter(Q(name__icontains=word) | Q(sku__icontains=word))
    return found


@staff_only
def products(request):
    rows, category, sub = _search(Product.objects.select_related('category', 'subcategory').prefetch_related('images'), request), _id(request, 'category'), _id(request, 'sub')
    if category:
        rows = rows.filter(category=category)
    if sub:
        rows = rows.filter(subcategory=sub)
    if request.GET.get('show') in ('showing', 'hidden'):
        rows = rows.filter(is_active=request.GET['show'] == 'showing')
    if request.GET.get('missing') == 'origin':
        rows = rows.filter(origin='')
    if request.GET.get('missing') == 'tax':
        rows = rows.filter(Q(hsn='') | Q(gst_rate=None))
    subs = SubCategory.objects.filter(category=category) if category else SubCategory.objects.all()
    return render(request, 'panel/list.html', {
        'title': 'Products', 'add_url': reverse('panel:product-new'), 'add_name': 'Add product',
        'filters': make_filters(request, count(rows.count(), 'product'), 'Product name or SKU', [
            ('category', 'Category', [(str(c.pk), c.name) for c in Category.objects.all()]), ('sub', 'Subcategory', [(str(s.pk), s.name) for s in subs]),
            ('show', 'On the shop', [('showing', 'Showing'), ('hidden', 'Hidden')]), ('missing', 'Details', [('origin', 'No country of origin'), ('tax', 'No HSN or GST rate')]),
        ]),
        'table': make_table(request, 'Products', rows, [
            Column('Product', lambda p: _tile(p, format_html('{}<span class="block text-sm font-medium text-grey">{}</span>', p.name, p.sku))),
            Column('Category', lambda p: format_html('{}<span class="block text-sm text-grey">{}</span>', p.category.name, p.subcategory or '')),
            Column('Price', lambda p: format_html('<b>{}</b>', rupees(p.price)), right=True),
            Column('Stock', lambda p: p.stock or format_html('<b class="text-alert">{}</b>', 'Sold out'), right=True),
            Column('On the shop', lambda p: visible_tag(p.is_active)),
        ], lambda p: reverse('panel:product', args=[p.pk]), 'No products match. Try removing a filter.'),
    })


@staff_only
def product(request, pk=None):
    found = get_object_or_404(Product, pk=pk) if pk else None
    if found and 'delete' in request.POST:
        for image in found.images.all():
            image.delete()
        found.delete()
        messages.success(request, f'{found.name} deleted')
        return redirect('panel:products')
    shop_link = f'{settings.SITE_URL}/product/{found.slug}' if found and found.is_active and found.category.is_active else ''
    form = ProductForm(request.POST or None, request.FILES or None, instance=found, initial={} if found else {'category': _id(request, 'category')})
    if form.is_valid():
        with transaction.atomic():
            if found and 'stock' not in form.changed_data:
                # Orders may have come in while this page was open. Keep the current stock.
                form.instance.stock = F('stock')
            saved = form.save()
            announced = form.cleaned_data.get('announce') and announce_product(saved)
        messages.success(request, ('Changes saved' if found else f'{saved.name} added') + (', and app customers are told' if announced else ''))
        return redirect('panel:products')
    return render(request, 'panel/product.html', {'product': found, 'shop_link': shop_link, 'form': form, 'subs': SubCategory.objects.all(), 'chosen_sub': str(form['subcategory'].value() or '')}, status=400 if form.errors else 200)


@staff_only
def stock(request):
    low = ShopSettings.load().low_stock_at
    rows = _search(Product.objects.order_by('stock', 'name'), request)
    if request.GET.get('show') == 'low':
        rows = rows.filter(is_active=True, stock__lte=low)
    if request.GET.get('show') == 'out':
        rows = rows.filter(stock=0)
    from django.template.loader import render_to_string
    return render(request, 'panel/list.html', {
        'title': 'Stock',
        'filters': make_filters(request, count(rows.count(), 'product'), 'Product name or SKU', [('show', 'Stock', [('low', f'Low or sold out ({low} or fewer)'), ('out', 'Sold out')])]),
        'table': make_table(request, 'Stock', rows, [
            Column('Product', lambda p: format_html('<a href="{}" class="font-bold text-plum hover:underline">{}</a>', reverse('panel:product', args=[p.pk]), p.name)), Column('SKU', lambda p: p.sku),
            Column('Level', lambda p: tag('Sold out', BAD) if p.stock == 0 else tag('Low', WAIT) if p.stock <= low else tag('Fine', GOOD)),
            Column('In stock', lambda p: render_to_string('panel/parts/stock_form.html', {'product': p}, request), right=True),
        ], empty='No products match.'),
    })


@staff_only
@require_POST
def save_stock(request, pk):
    found, form = get_object_or_404(Product, pk=pk), StockForm(request.POST)
    if form.is_valid():
        found.stock = form.cleaned_data['stock']
        found.save(update_fields=['stock', 'updated_at'])
        messages.success(request, f'{found.name}: stock saved')
    else:
        messages.error(request, f'{found.name}: enter a whole number, 0 or more.')
    back = request.POST.get('back', '')
    return redirect(reverse('panel:stock') + (back if back.startswith('?') else ''))
