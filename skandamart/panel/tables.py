"""Describes a table once. The template draws it as a table on computers and as cards on phones."""
from dataclasses import dataclass
from typing import Any, Callable

from django.core.paginator import Paginator
from django.utils.html import format_html

SIZE = 20


@dataclass
class Column:
    name: str
    show: Callable[[Any], Any]
    right: bool = False
    hide_name: bool = False


def link(url, text):
    return format_html('<a href="{}" class="font-bold text-plum underline">{}</a>', url, text)


def make_table(request, label, rows, columns, row_link=None, empty='Nothing here yet.'):
    """The first column is the title of each card on phones."""
    page = Paginator(rows, SIZE).get_page(request.GET.get('page'))
    return {
        'label': label, 'columns': columns, 'page': page, 'empty': empty,
        'rows': [{'link': row_link(row) if row_link else '', 'cells': [(column, column.show(row)) for column in columns]} for row in page],
    }


def edit_column(name_of, url_of):
    return Column('Edit', lambda r: format_html('<a href="{}" class="inline-flex min-h-11 items-center px-2 font-bold text-plum underline" aria-label="Edit {}">Edit</a>', url_of(r), name_of(r)), right=True, hide_name=True)


def make_filters(request, result, search='', selects=()):
    """selects: (name, label, [(value, text)])"""
    return {'search': search, 'q': request.GET.get('q', ''), 'result': result, 'selects': [(name, label, request.GET.get(name, ''), options) for name, label, options in selects]}


def safe_csv(value):
    """Stops spreadsheets from running text that a shopper typed as a formula."""
    text = str(value if value is not None else '')
    return f"'{text}" if text[:1] in '=+-@\t\r' and not text.lstrip('+-').isdigit() else text
