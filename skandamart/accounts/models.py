import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

valid_phone = RegexValidator(r'^[6-9]\d{9}$', 'Enter a valid 10-digit Indian mobile number.')
valid_pincode = RegexValidator(r'^[1-9]\d{5}$', 'Enter a 6-digit PIN code.')


class UserManager(BaseUserManager):
    def create_customer(self, phone, name=''):
        user = self.model(phone=phone, name=name)
        user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError('Staff accounts need an email address.')
        user = self.model(email=self.normalize_email(email).lower(), is_staff=True, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        return self.create_user(email, password, is_superuser=True, **extra)

    def get_by_natural_key(self, email):
        return self.get(email__iexact=email)


class User(AbstractBaseUser, PermissionsMixin):
    """
    One table for everyone. Shoppers have a phone number and log in with a
    WhatsApp code. Staff have an email and password. The superuser owns the shop.
    """

    phone = models.CharField(max_length=10, unique=True, null=True, blank=True, validators=[valid_phone])
    email = models.EmailField(unique=True, null=True, blank=True)
    name = models.CharField(max_length=80, blank=True)
    # Where a shopper gets order emails. It is not used to log in, so it is kept apart from the staff email.
    contact_email = models.EmailField(blank=True)
    keep_views = models.BooleanField('Remember the products I look at', default=True)
    notices_seen_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_sample = models.BooleanField(default=False, editable=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['name']
    objects = UserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(phone__isnull=False) | Q(email__isnull=False), name='user_has_phone_or_email'),
        ]

    def __str__(self):
        return self.name or self.email or self.phone

    @property
    def role(self):
        return 'Owner' if self.is_superuser else 'Manager' if self.is_staff else 'Customer'


class AuthToken(models.Model):
    """A shopper's login on one device. Only a hash is stored, so a leaked database gives no access."""

    user = models.ForeignKey(User, models.CASCADE, related_name='tokens')
    digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def issue(cls, user):
        token = secrets.token_urlsafe(32)
        expires = timezone.now() + timedelta(days=settings.CUSTOMER_TOKEN_DAYS)
        cls.objects.create(user=user, digest=cls.hash(token), expires_at=expires)
        return token

    def renew(self):
        """Keeps people who use the shop logged in. It writes at most once a day for each login."""
        now = timezone.now()
        until = min(now + timedelta(days=settings.CUSTOMER_TOKEN_DAYS), self.created_at + timedelta(days=settings.CUSTOMER_TOKEN_MOST_DAYS))
        if until - self.expires_at > timedelta(days=1):
            AuthToken.objects.filter(pk=self.pk).update(expires_at=until)
            self.expires_at = until


class OneTimeCode(models.Model):
    """The latest code for one person and purpose."""

    purpose = models.CharField(max_length=20)
    target = models.CharField(max_length=200)
    digest = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['purpose', 'target'], name='one_code_per_purpose')]


class RateEvent(models.Model):
    """Counts code requests and failed logins, so they can be limited."""

    key = models.CharField(max_length=250)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['key', 'created_at'])]


class Address(models.Model):
    class Label(models.TextChoices):
        HOME = 'home', 'Home'
        WORK = 'work', 'Work'
        OTHER = 'other', 'Other'

    user = models.ForeignKey(User, models.CASCADE, related_name='addresses')
    label = models.CharField(max_length=10, choices=Label, default=Label.HOME)
    name = models.CharField(max_length=80)
    phone = models.CharField(max_length=10, validators=[valid_phone])
    line1 = models.CharField('house number, building and street', max_length=300)
    landmark = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=80)
    state = models.CharField(max_length=80)
    pincode = models.CharField(max_length=6, validators=[valid_pincode])
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-180), MaxValueValidator(180)])
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_default', '-created_at']
        verbose_name_plural = 'addresses'
        constraints = [
            models.UniqueConstraint(fields=['user'], condition=Q(is_default=True), name='one_default_address'),
            models.CheckConstraint(
                condition=Q(latitude__isnull=True, longitude__isnull=True) | Q(latitude__isnull=False, longitude__isnull=False),
                name='address_location_is_complete',
            ),
        ]

    def __str__(self):
        return f'{self.name}, {self.city} {self.pincode}'

    @transaction.atomic
    def save(self, *args, **kwargs):
        User.objects.select_for_update().get(pk=self.user_id)  # one change at a time, so there is one default
        others = Address.objects.filter(user=self.user).exclude(pk=self.pk)
        if self.is_default:
            others.filter(is_default=True).update(is_default=False)
        elif not others.filter(is_default=True).exists():
            self.is_default = True  # there is always one default
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        User.objects.select_for_update().get(pk=self.user_id)
        result = super().delete(*args, **kwargs)
        if self.is_default and (heir := Address.objects.filter(user=self.user).first()):
            heir.is_default = True
            heir.save()
        return result
