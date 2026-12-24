from django.conf import settings
from django.db import models


class Chat(models.Model):
    """The one ongoing conversation between a shopper and the shop."""

    shopper = models.OneToOneField(settings.AUTH_USER_MODEL, models.CASCADE, primary_key=True, related_name='chat')
    is_open = models.BooleanField(default=True)
    last_message_at = models.DateTimeField(null=True, db_index=True)
    # The newest message that each side has seen.
    shopper_seen = models.BigIntegerField(default=0)
    staff_seen = models.BigIntegerField(default=0)


class Message(models.Model):
    chat = models.ForeignKey(Chat, models.CASCADE, related_name='messages')
    from_staff = models.BooleanField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, related_name='+')
    text = models.TextField(max_length=2000)
    # Made by the browser or app, so sending again after a lost connection never posts twice.
    ref = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['chat', 'ref'], name='chat_message_once')]
        indexes = [models.Index(fields=['chat', 'id'], name='chat_message_order')]


class AppProblem(models.Model):
    """Something that went wrong inside the mobile app. The same problem is kept once and counted. It holds nothing about the customer."""

    MOST = 300

    digest = models.CharField(max_length=64, unique=True)
    message = models.CharField(max_length=300)
    stack = models.TextField(blank=True)
    screen = models.CharField(max_length=120, blank=True)
    version = models.CharField(max_length=20, blank=True)
    system = models.CharField(max_length=40, blank=True)
    times = models.PositiveIntegerField(default=1)
    first_at = models.DateTimeField(auto_now_add=True)
    last_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ['-last_at']
