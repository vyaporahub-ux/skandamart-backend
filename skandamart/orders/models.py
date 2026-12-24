from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from catalog.models import Product


class Coupon(models.Model):
    class Kind(models.TextChoices):
        PERCENT = 'percent', 'Percent off'
        FLAT = 'flat', 'Rupees off'

    code = models.CharField(max_length=20, unique=True, validators=[RegexValidator(r'^[A-Z0-9]{3,20}$', 'Use 3 to 20 letters and numbers, with no spaces.')], error_messages={'unique': 'You already have this code.'})
    kind = models.CharField('Type', max_length=10, choices=Kind, default=Kind.PERCENT)
    value = models.PositiveIntegerField('Amount', validators=[MinValueValidator(1)], help_text='10 means 10% or ₹10.')
    min_order = models.PositiveIntegerField('Minimum order (₹)', null=True, blank=True, help_text='Leave empty for none.')
    max_discount = models.PositiveIntegerField('Biggest discount (₹)', null=True, blank=True, help_text='For percent coupons.')
    limit = models.PositiveIntegerField('Total uses', null=True, blank=True, help_text='Leave empty for no limit.')
    used = models.PositiveIntegerField(default=0, editable=False)
    last_day = models.DateField(null=True, blank=True)
    is_active = models.BooleanField('Turn on', default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.code

    @property
    def expired(self):
        return bool(self.last_day and self.last_day < timezone.localdate())

    @property
    def used_up(self):
        return bool(self.limit and self.used >= self.limit)


class Order(models.Model):
    class Status(models.TextChoices):
        AWAITING_PAYMENT = 'awaiting_payment', 'Awaiting payment'
        NEW = 'new', 'New'
        PACKED = 'packed', 'Packed'
        SHIPPED = 'shipped', 'Shipped'
        DELIVERED = 'delivered', 'Delivered'
        CANCELLED = 'cancelled', 'Cancelled'

    class Method(models.TextChoices):
        COD = 'cod', 'Cash on delivery'
        RAZORPAY = 'razorpay', 'Online'

    class PaymentStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        PAID = 'paid', 'Paid'
        REFUND_DUE = 'refund_due', 'Refund due'
        REFUNDING = 'refunding', 'Refund on its way'
        REFUNDED = 'refunded', 'Refunded'
        NOT_NEEDED = 'not_needed', 'Not needed'

    number = models.CharField(max_length=20, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name='orders')
    status = models.CharField(max_length=20, choices=Status, default=Status.NEW, db_index=True)
    # Sent by the website or app, so a repeated request cannot place the order twice.
    client_ref = models.CharField(max_length=64, null=True, blank=True)

    # The address as it was when ordered. Later edits must not change past orders.
    name = models.CharField(max_length=80)
    phone = models.CharField(max_length=10)
    line1 = models.CharField(max_length=300)
    landmark = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=80)
    state = models.CharField(max_length=80)
    pincode = models.CharField(max_length=6)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    # Set by the shop when the customer shared no location, or a wrong one. Only the admin panel uses it.
    shop_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, editable=False)
    shop_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, editable=False)

    subtotal = models.PositiveIntegerField()
    discount = models.PositiveIntegerField(default=0)
    coupon = models.ForeignKey(Coupon, models.SET_NULL, null=True, blank=True, related_name='orders')
    coupon_code = models.CharField(max_length=20, blank=True)
    delivery = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField()

    payment_method = models.CharField(max_length=10, choices=Method)
    payment_status = models.CharField(max_length=12, choices=PaymentStatus, default=PaymentStatus.PENDING, db_index=True)
    courier = models.CharField(max_length=60, blank=True)
    tracking = models.CharField(max_length=60, blank=True)
    note = models.TextField(max_length=1000, blank=True)
    cancel_reason = models.CharField(max_length=120, blank=True)
    is_sample = models.BooleanField(default=False, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [models.UniqueConstraint(fields=['user', 'client_ref'], name='one_order_per_client_ref')]

    def __str__(self):
        return self.number

    @property
    def spot(self):
        """(latitude, longitude) of the door, or None. The shop's own place wins over the customer's."""
        if self.shop_latitude is not None:
            return self.shop_latitude, self.shop_longitude
        return (self.latitude, self.longitude) if self.latitude is not None else None

    def save(self, *args, **kwargs):
        if self.pk or self.number:
            return super().save(*args, **kwargs)
        # The number comes from the row's own id, so two orders can never share one.
        self.number = f'new-{timezone.now().timestamp()}'[:20]
        super().save(*args, **kwargs)
        self.number = f'SM{1000 + self.pk}'
        super().save(update_fields=['number'])


class OrderItem(models.Model):
    order = models.ForeignKey(Order, models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, models.SET_NULL, null=True, related_name='order_items')
    product_slug = models.CharField(max_length=70)
    name = models.CharField(max_length=120)
    size = models.CharField(max_length=12, blank=True)
    price = models.PositiveIntegerField()
    qty = models.PositiveSmallIntegerField()
    hsn = models.CharField(max_length=8, blank=True)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    @property
    def amount(self):
        return self.price * self.qty


class OrderEvent(models.Model):
    order = models.ForeignKey(Order, models.CASCADE, related_name='events')
    status = models.CharField(max_length=60)
    by = models.CharField(max_length=80)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['at', 'id']


class Payment(models.Model):
    """One Razorpay order. Amounts are in paise, as Razorpay sends them."""

    class Status(models.TextChoices):
        CREATED = 'created', 'Created'
        CAPTURED = 'captured', 'Captured'

    order = models.ForeignKey(Order, models.CASCADE, related_name='payments')
    razorpay_order_id = models.CharField(max_length=40, unique=True)
    razorpay_payment_id = models.CharField(max_length=40, blank=True, db_index=True)
    razorpay_refund_id = models.CharField(max_length=40, blank=True)
    amount = models.PositiveIntegerField()
    refunded = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=Status, default=Status.CREATED)
    method = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class WebhookEvent(models.Model):
    """Razorpay can send the same event again. Each one is handled once."""

    event_id = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=60)
    received_at = models.DateTimeField(auto_now_add=True)


class ReturnRequest(models.Model):
    class Status(models.TextChoices):
        REQUESTED = 'requested', 'Return requested'
        RECEIVED = 'received', 'Return received'
        REFUNDED = 'refunded', 'Refunded'
        DECLINED = 'declined', 'Return declined'

    order = models.OneToOneField(Order, models.CASCADE, related_name='return_request')
    status = models.CharField(max_length=10, choices=Status, default=Status.REQUESTED)
    reason = models.CharField(max_length=300)
    amount = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']


class InvoiceCounter(models.Model):
    """The last invoice number used in a financial year, such as 26-27."""

    year = models.CharField(max_length=5, primary_key=True)
    last = models.PositiveIntegerField(default=0)


class Invoice(models.Model):
    order = models.OneToOneField(Order, models.PROTECT, related_name='invoice')
    number = models.CharField(max_length=16, unique=True)
    issued_on = models.DateField()
    data = models.JSONField()

    def __str__(self):
        return self.number


class PinArea(models.Model):
    """The middle of a PIN code area, for orders without an exact location. Empty when the map doesn't know it."""

    pincode = models.CharField(max_length=6, primary_key=True)
    latitude = models.FloatField(null=True)
    longitude = models.FloatField(null=True)
    checked_at = models.DateTimeField()

    @property
    def place(self):
        return (self.latitude, self.longitude) if self.latitude is not None else None
