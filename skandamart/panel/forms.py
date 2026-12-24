import re
from concurrent.futures import ThreadPoolExecutor

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import User
from accounts.states import STATES
from blog.models import Post
from catalog.download import picture_from
from catalog.images import prepare_image
from catalog.models import Category, Product, ProductImage, ShopSettings, SubCategory, is_slug_taken
from catalog.richtext import clean_html
from orders.models import Coupon

MAX_PHOTOS = 8


class CleanMixin:
    """Trims text and removes the browser's own bubbles, so our messages show instead."""

    use_required_attribute = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.label_suffix = ''
        for f in self.fields.values():
            f.error_messages['required'] = 'This is needed.'
            if isinstance(f, forms.IntegerField):
                f.widget = forms.TextInput(attrs={'inputmode': 'numeric'})
                f.error_messages['invalid'] = 'Enter a whole number.'


# --- Login ------------------------------------------------------------------

class PasswordForm(CleanMixin, forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'autocomplete': 'username'}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))


class CodeForm(CleanMixin, forms.Form):
    code = forms.CharField(label='6-digit code', max_length=7, help_text='The code works for 5 minutes.', widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code', 'data-code': ''}))

    def clean_code(self):
        return ''.join(c for c in self.cleaned_data['code'] if c.isdigit())


class ForgotForm(CleanMixin, forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'autocomplete': 'username'}))


class ResetForm(CodeForm):
    password = forms.CharField(label='New password', strip=False, help_text='At least 10 characters.', widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def clean_password(self):
        validate_password(self.cleaned_data['password'])
        return self.cleaned_data['password']


# --- Catalogue --------------------------------------------------------------

class ImageInput(forms.FileInput):
    allow_multiple_selected = True


class PhotosField(forms.FileField):
    """One or more pictures, each checked and shrunk."""

    widget = ImageInput(attrs={'accept': 'image/jpeg,image/png,image/webp'})

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        return [prepare_image(super(PhotosField, self).clean(f, initial)) for f in files]


class ManyFilesInput(ImageInput):
    def value_from_datadict(self, data, files, name):
        return files.getlist(name)


def load_pictures(urls):
    """Copies pictures from their web addresses, all at the same time. Returns the pictures and the problems."""
    def load(url):
        try:
            return picture_from(url), ''
        except forms.ValidationError as error:
            return None, error.messages[0]
    with ThreadPoolExecutor(MAX_PHOTOS) as workers:
        found = list(workers.map(load, urls))
    return [picture for picture, _ in found if picture], [(url, problem) for url, (_, problem) in zip(urls, found, strict=True) if problem]


class PictureMixin(forms.Form):
    """One picture: a file, or a link that is copied."""

    photo = PhotosField(label='Picture', required=False)
    photo_url = forms.CharField(label='Or paste a link to a picture', required=False, max_length=2000, widget=forms.TextInput(attrs={'inputmode': 'url', 'autocomplete': 'off', 'autocapitalize': 'none', 'spellcheck': 'false', 'placeholder': 'https://'}))
    remove_photo = forms.BooleanField(label='Remove this picture', required=False)

    def clean(self):
        data = super().clean()
        if data.get('photo_url') and not data.get('photo') and not self.errors:
            pictures, problems = load_pictures([data['photo_url']])
            data['photo'] = pictures
            if problems:
                self.add_error('photo_url', problems[0][1])
        return data

    def save(self, commit=True):
        old = self.instance.image.name
        if self.cleaned_data['photo']:
            self.instance.image = self.cleaned_data['photo'][0]
        elif self.cleaned_data['remove_photo']:
            self.instance.image = ''
        saved = super().save(commit)
        if old and old != saved.image.name:
            saved.image.storage.delete(old)
        return saved


class CategoryForm(PictureMixin, CleanMixin, forms.ModelForm):
    class Meta:
        model = Category
        fields = ['name', 'position', 'is_active']
        help_texts = {'is_active': 'Hiding a category also hides its products.'}


class SubCategoryForm(PictureMixin, CleanMixin, forms.ModelForm):
    class Meta:
        model = SubCategory
        fields = ['name', 'category', 'is_active']
        help_texts = {'is_active': 'Its products stay in the main category.'}

    def clean_category(self):
        category = self.cleaned_data['category']
        if self.instance.pk and category.pk != SubCategory.objects.get(pk=self.instance.pk).category_id and self.instance.products.exists():
            raise forms.ValidationError('Move its products to another subcategory first.')
        return category


class LinesField(forms.CharField):
    """Text in the form, and a list in the database."""

    def __init__(self, separator, **kwargs):
        self.separator = separator
        super().__init__(required=False, **kwargs)

    def prepare_value(self, value):
        return (', ' if self.separator == ',' else self.separator).join(value) if isinstance(value, list) else value

    def clean(self, value):
        parts = [p.strip() for p in super().clean(value).replace('\r', '').split(self.separator)]
        return list(dict.fromkeys(p for p in parts if p))


class SlugMixin:
    """A web address that people can write themselves. Each one leads to one page, now and later."""

    taken = 'Another page uses this web address, or used it before.'

    def __init__(self, data=None, *args, **kwargs):
        if data and data.get('slug'):  # “Blue Kurta (Men)” becomes “blue-kurta-men”
            data = data.copy()
            data['slug'] = slugify(data['slug'])[:60].strip('-')
        super().__init__(data, *args, **kwargs)
        self.fields['slug'].help_text = 'Use small letters, numbers and hyphens. Leave it empty to make it from the name.'

    def clean_slug(self):
        slug = self.cleaned_data['slug']
        if slug and is_slug_taken(self._meta.model, slug, but_not=self.instance.pk):
            raise forms.ValidationError(self.taken)
        return slug


class EditorField(forms.CharField):
    """Text with headings, lists, links and pictures. It arrives as HTML and is cleaned here."""

    widget = forms.Textarea

    def __init__(self, **kwargs):
        super().__init__(required=False, max_length=200_000, error_messages={'max_length': 'This text is too long. Shorten it.'}, **kwargs)

    def clean(self, value):
        return clean_html(super().clean(value))


class ProductForm(SlugMixin, CleanMixin, forms.ModelForm):
    taken = 'Another product uses this web address, or used it before.'
    description = EditorField()
    details = LinesField('\n', label='Short points', max_length=3000, help_text='One point on each line. These show next to the price.', widget=forms.Textarea(attrs={'rows': 5}))
    sizes = LinesField(',', max_length=200, help_text='Only for clothes and shoes. Separate with commas: S, M, L.')
    photo_urls = LinesField('\n', label='Or paste links to pictures', max_length=8000, help_text='One link on each line. We copy each picture to your shop.', widget=forms.Textarea(attrs={'rows': 2, 'inputmode': 'url', 'autocapitalize': 'none', 'spellcheck': 'false', 'placeholder': 'https://'}))
    photos = PhotosField(required=False, widget=ManyFilesInput(attrs={'accept': 'image/jpeg,image/png,image/webp', 'multiple': True}))
    announce = forms.BooleanField(label='Tell app customers', required=False, help_text='Sends one notification to everyone who uses the app, when the product is on the shop and in stock.')

    class Meta:
        model = Product
        fields = ['name', 'slug', 'category', 'subcategory', 'details', 'description', 'seo_title', 'seo_description', 'sizes', 'price', 'mrp', 'stock', 'sku', 'origin', 'seller', 'hsn', 'gst_rate', 'is_active', 'is_featured', 'is_returnable']
        help_texts = {
            'name': 'Include the size or pack, such as “Bath soap, pack of 4”.', 'price': 'Including GST.', 'mrp': 'As printed on the pack.', 'stock': 'Total across all sizes.',
            'sku': 'Your own stock code.', 'origin': 'Required on Indian online shops.', 'hsn': 'The 4, 6 or 8 digits of the product’s tax category.', 'gst_rate': 'Usually 5 or 18. Your accountant can confirm it. Use 0 if there is no tax.',
            'seller': 'Leave empty if your own business sells it.', 'is_returnable': 'Turn off for soap and other hygiene items.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        p = self.instance
        if p.announced_at:
            del self.fields['announce']
        else:
            # On for new products, and for ones that customers couldn't buy yet. Otherwise a small edit would announce an old product.
            self.initial.setdefault('announce', not (p.pk and p.is_active and p.stock))

    def clean_sku(self):
        return self.cleaned_data['sku'].upper()

    def clean_sizes(self):
        if any(len(s) > 12 for s in self.cleaned_data['sizes']):
            raise forms.ValidationError('Keep each size under 12 letters.')
        return self.cleaned_data['sizes']

    def clean(self):
        data = super().clean()
        if data.get('price') and data.get('mrp') and data['price'] > data['mrp']:
            self.add_error('price', 'The selling price can’t be more than the MRP.')
        if data.get('subcategory') and data.get('category') and data['subcategory'].category_id != data['category'].pk:
            self.add_error('subcategory', 'Choose a subcategory of this category.')
        gone = set(self.data.getlist('remove_photo'))
        kept = [i for i in self.instance.images.all() if str(i.pk) not in gone] if self.instance.pk else []
        links = data.get('photo_urls') or []
        if len(kept) + len(data.get('photos') or []) + len(links) > MAX_PHOTOS:
            self.add_error('photos', f'A product can have up to {MAX_PHOTOS} photos.')
        if links and not self.errors:
            pictures, problems = load_pictures(links)
            data['photos'] = [*(data.get('photos') or []), *pictures]
            for url, problem in problems:
                self.add_error('photo_urls', f'{url[:60]}{"…" if len(url) > 60 else ""}: {problem}')
        return data

    def save(self, commit=True):
        product = super().save(commit)
        gone, main = self.data.getlist('remove_photo'), self.data.get('main_photo')
        product.images.filter(pk__in=[g for g in gone if g.isdigit()]).delete()
        kept = sorted(product.images.all(), key=lambda i: (str(i.pk) != main, i.position))
        for position, image in enumerate(kept):
            ProductImage.objects.filter(pk=image.pk).update(position=position)
        for position, file in enumerate(self.cleaned_data['photos'], len(kept)):
            ProductImage.objects.create(product=product, file=file, position=position)
        return product


# --- Blog -------------------------------------------------------------------

class PostForm(SlugMixin, CleanMixin, forms.ModelForm):
    taken = 'Another article uses this web address, or used it before.'
    body = EditorField(label='Article')
    photo = PhotosField(label='Main picture', required=False)
    remove_photo = forms.BooleanField(label='Remove this picture', required=False)

    class Meta:
        model = Post
        fields = ['title', 'slug', 'summary', 'body', 'image_alt', 'author', 'published_at', 'seo_title', 'seo_description']
        widgets = {'summary': forms.Textarea(attrs={'rows': 3}), 'published_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')}
        help_texts = {
            'summary': 'One or two sentences. It shows in the list of articles and under the title.', 'image_alt': 'For people who can’t see the picture, and for search engines.',
            'author': 'Leave empty to publish as SkandaMart.', 'published_at': 'Leave empty for now. Choose a later time to publish it by itself.',
        }

    def __init__(self, *args, publish=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.publish = publish

    def clean(self):
        data = super().clean()
        self.has_picture = bool(data.get('photo') or self.instance.image and not data.get('remove_photo'))
        if self.publish:
            for name, message in (('summary', 'Write a summary before you publish.'), ('body', 'Write the article before you publish.')):
                if name not in self.errors and not data.get(name):
                    self.add_error(name, message)
            if self.has_picture and not data.get('image_alt') and 'image_alt' not in self.errors:
                self.add_error('image_alt', 'Describe the picture in a few words.')
        return data

    def save(self, commit=True):
        post, old = self.instance, self.instance.image.name
        post.is_published = self.publish
        if self.publish and not post.published_at:
            post.published_at = timezone.now()
        if self.cleaned_data['photo']:
            post.image = self.cleaned_data['photo'][0]
        elif self.cleaned_data['remove_photo']:
            post.image = ''
        saved = super().save(commit)
        if old and old != saved.image.name:
            saved.image.storage.delete(old)
        return saved


class StockForm(forms.Form):
    stock = forms.IntegerField(min_value=0, max_value=1_000_000)


# --- Orders -----------------------------------------------------------------

class ShipForm(CleanMixin, forms.Form):
    courier = forms.CharField(max_length=60)
    tracking = forms.CharField(label='Tracking number', max_length=60, help_text='The customer sees this in their account.')


class ReturnForm(CleanMixin, forms.Form):
    reason = forms.CharField(label='Why is the customer returning it?', max_length=300, widget=forms.Textarea(attrs={'rows': 3}))


class RestockForm(CleanMixin, forms.Form):
    restock = forms.BooleanField(label='Put the items back in stock', help_text='Leave this off if they are damaged.', required=False)


class NoteForm(CleanMixin, forms.Form):
    note = forms.CharField(label='Only your team sees this', required=False, max_length=1000, widget=forms.Textarea(attrs={'rows': 3}))


class CouponForm(CleanMixin, forms.ModelForm):
    class Meta:
        model = Coupon
        fields = ['code', 'kind', 'value', 'min_order', 'max_discount', 'limit', 'last_day', 'is_active']
        widgets = {'code': forms.TextInput(attrs={'autocapitalize': 'characters', 'autocomplete': 'off'}), 'last_day': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')}
        help_texts = {'code': 'What customers type, such as DIWALI20.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['code'].disabled = True
            self.fields['code'].help_text = 'A code can’t be changed.'

    def clean_code(self):
        return self.cleaned_data['code'].upper()

    def full_clean(self):
        if self.is_bound and self.data.get('code'):  # typed in small letters is fine
            self.data = self.data.copy()
            self.data['code'] = self.data['code'].strip().upper()
        super().full_clean()

    def clean(self):
        data = super().clean()
        if data.get('kind') == Coupon.Kind.PERCENT and (data.get('value') or 0) > 90:
            self.add_error('value', 'Use 90% or less.')
        return data


# --- People and settings ----------------------------------------------------

class TeamForm(CleanMixin, forms.ModelForm):
    role = forms.ChoiceField(choices=[('manager', 'Manager'), ('owner', 'Owner')])

    class Meta:
        model = User
        fields = ['name', 'email', 'is_active']
        labels = {'is_active': 'Can log in'}
        help_texts = {'email': 'Login codes go here.', 'is_active': ''}
        error_messages = {'email': {'unique': 'Someone already uses this email.'}}

    def __init__(self, *args, editor, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor
        self.fields['name'].required = self.fields['email'].required = True
        self.fields['role'].initial = 'owner' if self.instance.is_superuser else 'manager'

    def clean_email(self):
        return self.cleaned_data['email'].lower()

    def clean(self):
        data = super().clean()
        if self.instance.pk == self.editor.pk and (data.get('role') != 'owner' or not data.get('is_active')):
            raise forms.ValidationError('You can’t remove your own owner access. Ask another owner to do it.')
        return data

    def save(self, commit=True):
        self.instance.is_staff = True
        self.instance.is_superuser = self.cleaned_data['role'] == 'owner'
        if not self.instance.pk:
            self.instance.set_unusable_password()
        return super().save(commit)


class CustomerForm(CleanMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ['name', 'is_active']
        labels = {'is_active': 'Can log in and order'}
        help_texts = {'is_active': 'Turn off to block this customer.'}


class SettingsForm(CleanMixin, forms.ModelForm):
    class Meta:
        model = ShopSettings
        fields = [
            'online_enabled', 'cod_enabled', 'delivery_charge', 'free_delivery_above', 'low_stock_at', 'return_days', 'notice',
            'legal_name', 'gstin', 'business_address', 'business_city', 'business_state', 'business_pincode', 'business_phone', 'business_email',
            'support_hours', 'court_city', 'officer_name', 'officer_designation', 'officer_email', 'officer_phone',
        ]
        help_texts = {'cod_enabled': 'The customer pays the courier in cash.'}

    def clean_gstin(self):
        gstin = self.cleaned_data['gstin'].upper().replace(' ', '')
        if gstin and not is_gstin(gstin):
            raise forms.ValidationError('This GSTIN isn’t right. Check each letter and number.')
        return gstin

    def clean(self):
        data = super().clean()
        if data.get('gstin') and data.get('business_state') and STATES[data['business_state']] != data['gstin'][:2]:
            self.add_error('business_state', 'The first two digits of your GSTIN belong to another state.')
        return data


def is_gstin(text):
    """Checks the pattern and the last character, which is worked out from the other 14."""
    if not re.fullmatch(r'\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]', text):
        return False
    digits, total = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ', 0
    for i, letter in enumerate(text[:14]):
        value = digits.index(letter) * (1 + i % 2)
        total += value // 36 + value % 36
    return digits[-total % 36] == text[14]
