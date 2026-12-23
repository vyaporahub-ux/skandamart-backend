from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.files.images import get_image_dimensions
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from blog.models import Post
from catalog.storage import StorageProblem

from ..access import staff_only
from ..forms import PhotosField, PostForm
from ..tables import Column, make_filters, make_table
from ..templatetags.panel import GOOD, SOFT, count, day_time, icon, tag


def _status(post):
    if not post.is_published:
        return tag('Draft', 'bg-mist text-grey')
    return tag('Scheduled', SOFT) if post.is_scheduled else tag('Published', GOOD)


def _title(post):
    picture = format_html('<img src="{}" alt="" loading="lazy" class="size-full object-cover">', post.image.url) if post.image else icon('blog')
    return format_html('<span class="flex items-center gap-4"><span class="flex h-12 w-18 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-lilac text-plum">{}</span><span>{}</span></span>', picture, post.title)


@staff_only
def posts(request):
    now, show = timezone.now(), request.GET.get('show')
    rows = Post.objects.order_by('-updated_at')
    for word in request.GET.get('q', '')[:100].split():
        rows = rows.filter(Q(title__icontains=word) | Q(summary__icontains=word))
    if show == 'draft':
        rows = rows.filter(is_published=False)
    elif show == 'scheduled':
        rows = rows.filter(is_published=True, published_at__gt=now)
    elif show == 'published':
        rows = rows.filter(is_published=True, published_at__lte=now)
    return render(request, 'panel/list.html', {
        'title': 'Blog', 'add_url': reverse('panel:post-new'), 'add_name': 'Write an article',
        'filters': make_filters(request, count(rows.count(), 'article'), 'Title or summary', [('show', 'Status', [('draft', 'Drafts'), ('scheduled', 'Scheduled'), ('published', 'Published')])]),
        'table': make_table(request, 'Articles', rows, [
            Column('Article', _title), Column('Status', _status), Column('Publish date', lambda p: day_time(p.published_at) if p.published_at else '–'), Column('Last change', lambda p: day_time(p.updated_at)),
        ], lambda p: reverse('panel:post', args=[p.pk]), 'No articles match.' if request.GET else 'Nothing written yet. Articles that answer your customers’ questions help people find the shop on Google.'),
    })


@staff_only
def post(request, pk=None):
    found = get_object_or_404(Post, pk=pk) if pk else None
    if found and 'delete' in request.POST:
        title, picture = found.title, found.image.name
        found.delete()
        if picture:
            default_storage.delete(picture)
        messages.success(request, f'“{title}” deleted')
        return redirect('panel:posts')
    was_published = bool(found and found.is_published)
    page = {
        'post': found, 'saved_title': found.title if found else '', 'is_published': was_published, 'status': _status(found) if found else '',
        'shop_link': f'{settings.SITE_URL}/blog/{found.slug}' if was_published and not found.is_scheduled else '',
    }
    form = PostForm(request.POST or None, request.FILES or None, instance=found, publish=request.POST.get('do') == 'publish', initial={} if found else {'author': request.user.name})
    if form.is_valid():
        with transaction.atomic():
            saved = form.save()
        if not saved.is_published:
            message = 'Taken off the shop. It’s a draft now.' if was_published else 'Draft saved'
        elif saved.is_scheduled:
            message = f'Scheduled for {day_time(saved.published_at)}'
        else:
            message = 'Changes saved' if was_published else 'Published. It’s on the shop now.'
        messages.success(request, message)
        return redirect('panel:post', saved.pk)
    return render(request, 'panel/post.html', {**page, 'form': form}, status=400 if form.errors else 200)


@staff_only
@require_POST
def upload_picture(request):
    """A picture for the middle of a text."""
    if 'picture' not in request.FILES:
        return JsonResponse({'error': 'Choose a picture.'}, status=400)
    try:
        picture = PhotosField().clean(request.FILES['picture'])[0]
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    width, height = get_image_dimensions(picture)
    picture.seek(0)
    try:
        name = default_storage.save(f'content/{picture.name}', picture)
    except StorageProblem as problem:
        return JsonResponse({'error': f'The picture couldn’t be stored: {problem}.'}, status=502)
    return JsonResponse({'src': default_storage.url(name), 'width': width, 'height': height})
