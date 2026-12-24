from django.conf import settings
from django.core.cache import cache
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import F, Q
from django.utils.text import slugify

from accounts.states import STATES

from .richtext import clean_html


def unique_slug(model, name, fallback, but_not=None):
    base = slugify(name)[:60].strip('-') or fallback
    slug, n = base, 2
    while is_slug_taken(model, slug, but_not):
        slug, n = f'{base}-{n}', n + 1
    return slug


def is_slug_taken(model, slug, but_not=None):
    """An address that a product or post used before still leads to it, so it stays taken too."""
    if model.objects.filter(slug=slug).exclude(pk=but_not).exists():
        return True
    if not hasattr(model, 'old_slugs'):
        return False
    history = model._meta.get_field('old_slugs')
    return history.related_model.objects.filter(slug=slug).exclude(**{history.field.name: but_not}).exists()


class Category(models.Model):
    name = models.CharField(max_length=40, unique=True, error_messages={'unique': 'You already have a category with this name.'})
    slug = models.SlugField(max_length=70, unique=True, editable=False)
    image = models.ImageField(upload_to='categories/', blank=True)
    art = models.CharField(max_length=20, blank=True, editable=False, help_text='Drawing shown when there is no picture')
    position = models.PositiveSmallIntegerField(default=1, help_text='1 shows first.')
    is_active = models.BooleanField('Show on the shop', default=True)

    class Meta:
        ordering = ['position', 'name']
        verbose_name_plural = 'categories'

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.slug = self.slug or unique_slug(Category, self.name, 'category')
        super().save(*args, **kwargs)


class SubCategory(models.Model):
    category = models.ForeignKey(Category, models.PROTECT, related_name='subcategories')
    name = models.CharField(max_length=40)
    slug = models.SlugField(max_length=70, unique=True, editable=False)
    image = models.ImageField(upload_to='subcategories/', blank=True)
    is_active = models.BooleanField('Show on the shop', default=True)

    class Meta:
        ordering = ['category__position', 'name']
        verbose_name = 'subcategory'
        verbose_name_plural = 'subcategories'
        constraints = [
            models.UniqueConstraint(
                fields=['category', 'name'], name='subcategory_name_in_category',
                violation_error_message='This category already has a subcategory with this name.',
            ),
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.slug = self.slug or unique_slug(SubCategory, self.name, 'subcategory')
        super().save(*args, **kwargs)


class Product(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField('Web address', max_length=70, unique=True, blank=True)
    sku = models.CharField('SKU', max_length=40, unique=True, error_messages={'unique': 'Another product already uses this SKU.'})
    category = models.ForeignKey(Category, models.PROTECT, related_name='products')
    subcategory = models.ForeignKey(SubCategory, models.PROTECT, related_name='products', null=True, blank=True)
    price = models.PositiveIntegerField('Selling price (₹)', validators=[MinValueValidator(1)])
    mrp = models.PositiveIntegerField('MRP (₹)', validators=[MinValueValidator(1)])
    stock = models.PositiveIntegerField('In stock', default=0)
    details = models.JSONField(default=list, blank=True)
    description = models.TextField(blank=True)
    seo_title = models.CharField('Title in search results', max_length=70, blank=True)
    seo_description = models.CharField('Description in search results', max_length=170, blank=True)
    sizes = models.JSONField(default=list, blank=True)
    origin = models.CharField('Country of origin', max_length=60, blank=True)
    seller = models.CharField(max_length=120, blank=True)
    hsn = models.CharField('HSN code', max_length=8, blank=True, validators=[RegexValidator(r'^(\d{4}|\d{6}|\d{8})$', 'An HSN code has 4, 6 or 8 digits.')])
    gst_rate = models.DecimalField('GST rate (%)', max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)])
    art = models.CharField(max_length=20, blank=True, editable=False)
    color = models.CharField(max_length=7, default='#7A3FC0', editable=False)
    is_featured = models.BooleanField('Feature on the home page', default=False)
    is_returnable = models.BooleanField('Can be returned', default=True)
    is_active = models.BooleanField('Show on the shop', default=True)
    announced_at = models.DateTimeField(null=True, blank=True, editable=False)  # when app users were told about it
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['is_active', 'category'])]
        constraints = [models.CheckConstraint(condition=Q(price__lte=F('mrp')), name='price_not_above_mrp', violation_error_message='The selling price can’t be more than the MRP.')]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.description = clean_html(self.description)
        self.slug = self.slug or unique_slug(Product, self.name, 'product', but_not=self.pk)
        before = Product.objects.filter(pk=self.pk).values_list('slug', flat=True).first() if self.pk else None
        with transaction.atomic():
            super().save(*args, **kwargs)
            if before and before != self.slug:
                # Links that people saved or shared keep working, and past orders point to the new address.
                OldProductSlug.objects.filter(slug=self.slug, product=self).delete()
                OldProductSlug.objects.get_or_create(slug=before, defaults={'product': self})
                self.order_items.update(product_slug=self.slug)


class OldProductSlug(models.Model):
    """A web address that a product had before."""

    product = models.ForeignKey(Product, models.CASCADE, related_name='old_slugs')
    slug = models.SlugField(max_length=70, unique=True)


class ProductImage(models.Model):
    product = models.ForeignKey(Product, models.CASCADE, related_name='images')
    file = models.ImageField(upload_to='products/')
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['position', 'id']


class ShopSettings(models.Model):
    """One row of shop-wide choices, edited in the admin panel."""

    cod_enabled = models.BooleanField('Accept cash on delivery', default=False)
    online_enabled = models.BooleanField('Accept online payment', default=False)
    delivery_charge = models.PositiveIntegerField('Delivery charge (₹)', default=49, help_text='Use 0 for free delivery.')
    free_delivery_above = models.PositiveIntegerField('Free delivery from (₹)', null=True, blank=True, default=499, help_text='Leave empty to always charge.')
    low_stock_at = models.PositiveIntegerField('Warn me when stock reaches', default=10)
    return_days = models.PositiveSmallIntegerField('Days to ask for a return', default=7, help_text='Counted from delivery. Use 0 to turn off online returns.')
    notice = models.CharField('Message above the header', max_length=120, blank=True, help_text='For offers or holiday delays. Leave empty to hide it.')

    # Printed on invoices and parcel stickers
    legal_name = models.CharField('Registered business name', max_length=120, blank=True)
    gstin = models.CharField('GSTIN', max_length=15, blank=True, help_text='Leave empty if you aren’t registered for GST. Invoices then show no tax.')
    business_address = models.CharField('Address', max_length=300, blank=True, help_text='Parcels that can’t be delivered come back here.')
    business_city = models.CharField('City or town', max_length=80, blank=True)
    business_state = models.CharField('State', max_length=80, blank=True, choices=[(name, name) for name in STATES])
    business_pincode = models.CharField('PIN code', max_length=6, blank=True, validators=[RegexValidator(r'^[1-9]\d{5}$', 'Enter a 6-digit PIN code.')])
    business_phone = models.CharField('Customer care number', max_length=20, blank=True)
    business_email = models.EmailField('Customer care email', blank=True)

    # Shown on the website's policy and contact pages, with the details above
    support_hours = models.CharField('Customer care hours', max_length=80, blank=True, help_text='For example: Monday to Saturday, 10 am to 6 pm.')
    court_city = models.CharField('City for disputes', max_length=80, blank=True, help_text='The city whose courts handle disputes.')
    officer_name = models.CharField('Grievance officer', max_length=80, blank=True, help_text='The person who answers complaints. Indian online shops must name one.')
    officer_designation = models.CharField('Their position', max_length=80, blank=True)
    officer_email = models.EmailField('Their email', blank=True)
    officer_phone = models.CharField('Their phone number', max_length=20, blank=True)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete('shop-settings')

    @classmethod
    def load(cls):
        found = cache.get('shop-settings')
        if found is None:
            found, _ = cls.objects.get_or_create(pk=1)
            cache.set('shop-settings', found, 60)
        return found


class ProductView(models.Model):
    """
    How often a product was looked at on one day, by one customer or by everyone who isn't logged in.
    Customers are told about this, can turn it off in their profile, and it is deleted after 90 days.
    """

    KEPT_DAYS = 90

    product = models.ForeignKey(Product, models.CASCADE, related_name='views')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE, null=True, related_name='product_views')
    in_app = models.BooleanField(default=False)
    day = models.DateField()
    times = models.PositiveIntegerField(default=1)
    last_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['product', 'user', 'in_app', 'day'], name='one_view_row_a_day')]
        indexes = [models.Index(fields=['user', '-last_at']), models.Index(fields=['day'])]
