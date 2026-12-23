from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from blog.models import Post

from .models import Category, Product, ProductImage, ShopSettings, SubCategory
from .services import forget_catalog

WATCHED = (Category, SubCategory, Product, ProductImage, ShopSettings, Post)


@receiver([post_save, post_delete])
def catalog_changed(sender, **kwargs):
    if sender in WATCHED:
        transaction.on_commit(forget_catalog)


@receiver(post_delete, sender=ProductImage)
def remove_file(instance, **kwargs):
    storage, name = instance.file.storage, instance.file.name
    transaction.on_commit(lambda: storage.delete(name))
