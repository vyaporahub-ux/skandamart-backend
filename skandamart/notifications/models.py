from django.db import models


class WhatsAppMessage(models.Model):
    """Every order update sent to a shopper, and what happened to it. Login codes are never stored here."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Waiting'
        SENT = 'sent', 'Sent'
        DELIVERED = 'delivered', 'Delivered'
        READ = 'read', 'Read'
        FAILED = 'failed', 'Failed'

    phone = models.CharField(max_length=10)
    kind = models.CharField(max_length=30)
    values = models.JSONField(default=list)
    order = models.ForeignKey('orders.Order', models.CASCADE, null=True, related_name='messages')
    status = models.CharField(max_length=10, choices=Status, default=Status.QUEUED, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    provider_id = models.CharField(max_length=200, blank=True, db_index=True)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class Device(models.Model):
    """A phone that gets a shopper's order updates. It belongs to one login, so logging out also ends the updates."""

    login = models.ForeignKey('accounts.AuthToken', models.CASCADE, related_name='devices')
    token = models.CharField(max_length=500, unique=True)
    updated_at = models.DateTimeField(auto_now=True)


class PushMessage(models.Model):
    """One app notification, to one phone or to everyone who follows a topic."""

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Waiting'
        SENT = 'sent', 'Sent'
        FAILED = 'failed', 'Failed'

    kind = models.CharField(max_length=30)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300)
    path = models.CharField(max_length=120)  # the screen that opens when it is tapped
    image = models.CharField(max_length=500, blank=True)
    device = models.ForeignKey(Device, models.CASCADE, null=True, related_name='messages')
    topic = models.CharField(max_length=40, blank=True)
    order = models.ForeignKey('orders.Order', models.CASCADE, null=True, related_name='app_messages')
    status = models.CharField(max_length=10, choices=Status, default=Status.QUEUED, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class Notice(models.Model):
    """One line on a customer's notifications page, on the website and in the app. Without a user it is for everyone."""

    user = models.ForeignKey('accounts.User', models.CASCADE, null=True, related_name='notices')
    kind = models.CharField(max_length=30)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300)
    path = models.CharField(max_length=120)  # the app's screen. The website adds /account before orders.
    image = models.CharField(max_length=500, blank=True)
    product = models.ForeignKey('catalog.Product', models.CASCADE, null=True, related_name='notices')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']
        indexes = [models.Index(fields=['user', '-id'])]
