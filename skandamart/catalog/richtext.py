"""Text written in the admin panel's editor: cleaned before it is stored, and turned into plain text where needed."""
import html
import re

import nh3
from django.utils.html import strip_tags
from django.utils.text import Truncator

# Pictures that were uploaded in the editor, wherever the files are kept
OUR_PICTURE = re.compile(r'(?:https?://[^\s/]+)?/(?:[\w.-]+/)*content/[0-9a-f]{32}\.webp')
TAGS = {'p', 'br', 'h2', 'h3', 'strong', 'em', 'ul', 'ol', 'li', 'blockquote', 'hr', 'a', 'img'}


def _keep(tag, name, value):
    if tag == 'img' and name == 'src':
        return value if OUR_PICTURE.fullmatch(value) else None
    if name in ('width', 'height', 'start'):
        return value if value.isdigit() and len(value) < 6 else None
    return value


_cleaner = nh3.Cleaner(
    tags=TAGS, attributes={'a': {'href'}, 'img': {'src', 'alt', 'width', 'height'}, 'ol': {'start'}}, attribute_filter=_keep,
    url_schemes={'http', 'https', 'mailto', 'tel'}, link_rel='noopener', set_tag_attribute_values={'img': {'loading': 'lazy'}},
)


def clean_html(text):
    """Only the formatting that the editor offers. Scripts, styles and other websites' pictures are removed."""
    text = _cleaner.clean((text or '').replace('\x00', ''))
    text = re.sub(r'<img(?![^>]*\ssrc=)[^>]*>', '', text)
    text = re.sub(r'<p>(?:\s|&nbsp;|<br>)*</p>', '', text).strip()
    return text if '<img' in text or strip_tags(text).replace('&nbsp;', ' ').strip() else ''


def plain_text(text, limit=0):
    """The words alone, cut at the end of a word."""
    words = ' '.join(html.unescape(strip_tags(re.sub(r'</(?:p|h2|h3|li|blockquote)>|<br>', ' ', text))).split())
    return Truncator(words).chars(limit, truncate='…') if limit else words
