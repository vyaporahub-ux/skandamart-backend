from .models import Post


def post_data(post):
    return {
        'id': post.slug, 'title': post.title, 'summary': post.summary, 'image': post.image.url if post.image else '', 'imageAlt': post.image_alt,
        'author': post.author, 'publishedAt': post.published_at.isoformat(), 'minutes': post.minutes,
    }


def find_post(slug):
    """A visible post, also by an address it had before."""
    return Post.objects.visible().filter(slug=slug).first() or Post.objects.visible().filter(old_slugs__slug=slug).first()


def more_posts(post, limit=3):
    return Post.objects.visible().exclude(pk=post.pk)[:limit]
