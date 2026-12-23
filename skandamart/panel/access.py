from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.cache import never_cache

from catalog.storage import StorageProblem


def _guard(view, allowed):
    @wraps(view)
    @never_cache
    def wrapped(request, *args, **kwargs):
        user = request.user
        if not (user.is_authenticated and user.is_staff):
            back = f'?{urlencode({"next": request.get_full_path()})}' if request.method == 'GET' else ''
            return redirect(reverse('panel:login') + back)
        if not allowed(user):
            raise PermissionDenied
        try:
            return view(request, *args, **kwargs)
        except StorageProblem as problem:
            messages.error(request, f'Nothing was saved, because the picture couldn’t be stored: {problem}. To find out more, run: python manage.py check_r2')
            return redirect(request.get_full_path())
    return wrapped


def staff_only(view):
    return _guard(view, lambda user: True)


def owner_only(view):
    """Team, settings and anything else that only the superuser may touch."""
    return _guard(view, lambda user: user.is_superuser)
