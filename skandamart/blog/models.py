from django.db import models, transaction
from django.utils import timezone

from catalog.models import unique_slug
from catalog.richtext import clean_html, plain_text


class PostQuerySet(models.QuerySet):
    def visible(self):
        return self.filter(is_published=True, published_at__lte=timezone.now())


class Post(models.Model):
    title = models.CharField(max_length=120)
    slug = models.SlugField('Web address', max_length=70, unique=True, blank=True)
    summary = models.CharField(max_length=300, blank=True)
    body = models.TextField('Article', blank=True)
    image = models.ImageField(upload_to='blog/', blank=True)
    image_alt = models.CharField('What the picture shows', max_length=160, blank=True)
    author = models.CharField('Written by', max_length=80, blank=True)
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField('Publish on', null=True, blank=True)
    seo_title = models.CharField('Title in search results', max_length=70, blank=True)
    seo_description = models.CharField('Description in search results', max_length=170, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = PostQuerySet.as_manager()

    class Meta:
        ordering = ['-published_at', '-id']
        indexes = [models.Index(fields=['is_published', '-published_at'], name='post_newest')]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.body = clean_html(self.body)
        self.slug = self.slug or unique_slug(Post, self.title, 'post', but_not=self.pk)
        before = Post.objects.filter(pk=self.pk).values_list('slug', flat=True).first() if self.pk else None
        with transaction.atomic():
            super().save(*args, **kwargs)
            if before and before != self.slug:
                OldPostSlug.objects.filter(slug=self.slug, post=self).delete()
                OldPostSlug.objects.get_or_create(slug=before, defaults={'post': self})

    @property
    def is_scheduled(self):
        return self.is_published and self.published_at > timezone.now()

    @property
    def minutes(self):
        """Reading time, at 200 words a minute."""
        return max(1, round(len(plain_text(self.body).split()) / 200))


class OldPostSlug(models.Model):
    """A web address that a post had before."""

    post = models.ForeignKey(Post, models.CASCADE, related_name='old_slugs')
    slug = models.SlugField(max_length=70, unique=True)
