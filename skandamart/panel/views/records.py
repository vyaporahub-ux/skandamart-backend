"""The list, add, edit and delete page shared by categories, subcategories, coupons and the team."""
from dataclasses import dataclass, field
from typing import Callable

from django.contrib import messages
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render

from ..tables import edit_column, make_table


@dataclass
class Records:
    title: str
    what: str
    rows: Callable
    columns: list
    form: type
    empty: str
    intro: str = ''
    wide: tuple = ('is_active', 'photo')
    new: Callable = lambda request: {}
    form_args: Callable = lambda request: {}
    before_delete: Callable = lambda request, record: ''
    extra: Callable = field(default=lambda request, rows: {})


def _url(request, **changes):
    query = request.GET.copy()
    for name in ('edit', 'add', *changes):
        query.pop(name, None)
    for name, value in changes.items():
        query[name] = value
    return f'{request.path}?{query.urlencode()}' if query else request.path


def records_page(request, page):
    rows = page.rows(request)
    here, form, record, delete_error = _url(request), None, None, ''
    if request.GET.get('edit', '').isdigit():
        record = get_object_or_404(rows, pk=request.GET['edit'])
    if record or 'add' in request.GET:
        args = {'instance': record, 'initial': {} if record else page.new(request), **page.form_args(request)}
        form = page.form(**args)
        if request.method == 'POST' and 'delete' in request.POST and record:
            name = str(record)
            delete_error = page.before_delete(request, record)
            if not delete_error:
                try:
                    record.delete()
                    messages.success(request, f'{name} deleted')
                    return redirect(here)
                except ProtectedError as error:
                    n = len(error.protected_objects)
                    kind = next(iter(error.protected_objects))._meta
                    delete_error = f'Move or delete the {n} {kind.verbose_name if n == 1 else kind.verbose_name_plural} in this {page.what} first. You can also hide the {page.what} instead.'
        elif request.method == 'POST':
            form = page.form(request.POST, request.FILES, **args)
            if form.is_valid():
                with transaction.atomic():
                    form.save()
                messages.success(request, 'Changes saved' if record else f'{page.title}: added')
                return redirect(here)
    columns = [*page.columns, edit_column(str, lambda r: _url(request, edit=r.pk))]
    return render(request, 'panel/records.html', {
        'title': page.title, 'what': page.what, 'intro': page.intro, 'form': form, 'record': record, 'delete_error': delete_error, 'here': here,
        'add_url': _url(request, add=1), 'wide': page.wide, 'table': make_table(request, page.title, rows, columns, empty=page.empty), **page.extra(request, rows),
    }, status=400 if form and (form.errors or delete_error) else 200)
