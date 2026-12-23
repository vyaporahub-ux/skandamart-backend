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
