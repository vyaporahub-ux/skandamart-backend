"""
Copies a picture from a web address, so the shop never depends on another website.

The address is typed by a person, so this must not become a way to reach private
computers: only public addresses are opened, each redirect is checked again, and
the connection goes to exactly the address that was checked.
"""
import socket
from io import BytesIO
from ipaddress import ip_address
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit

import certifi
import urllib3
from django.core.exceptions import ValidationError

from .images import MAX_BYTES, prepare_image

SECONDS = 20
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; SkandaMart)', 'Accept': 'image/webp,image/png,image/jpeg,image/*;q=0.8'}
NOT_A_PICTURE = 'This link opens a web page, not a picture. Right-click the picture and copy the image address.'


def _public_ip(host, port):
    try:
        found = {ip_address(info[4][0].split('%')[0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError, ValueError):
        raise ValidationError('This website can’t be found. Check the link.') from None
    if not found or any(not ip.is_global or ip.is_multicast or getattr(ip, 'ipv4_mapped', None) or getattr(ip, 'sixtofour', None) for ip in found):
        raise ValidationError('This link isn’t on the public internet.')
    return str(min(found, key=lambda ip: ip.version))


def _open(url, seconds):
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.port not in (None, 80, 443):
        raise ValidationError('Enter a full link that starts with https://')
    secure, host = parts.scheme == 'https', parts.hostname
    port = parts.port or (443 if secure else 80)
    limits = {'timeout': urllib3.Timeout(connect=5, read=min(10, seconds)), 'retries': False, 'maxsize': 1}
    ip = _public_ip(host, port)
    pool = (
        urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host, cert_reqs='CERT_REQUIRED', ca_certs=certifi.where(), **limits)
        if secure else urllib3.HTTPConnectionPool(ip, port, **limits)
    )
    path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=~-._") + (f'?{quote(parts.query, safe="/%:@!$&()*+,;=~-._?[]")}' if parts.query else '')
    return pool.urlopen('GET', path, headers={**HEADERS, 'Host': parts.netloc}, redirect=False, preload_content=False)


def picture_from(url):
    """Returns the picture, checked and shrunk like an upload."""
    end = monotonic() + SECONDS
    try:
        for _ in range(5):
            answer = _open(url, max(1, end - monotonic()))
            try:
                if answer.status in (301, 302, 303, 307, 308) and answer.headers.get('Location'):
                    url = urljoin(url, answer.headers['Location'])
                    continue
                if answer.status != 200:
                    raise ValidationError(f'The other website didn’t share this picture (error {answer.status}). Save it to your computer and upload it instead.')
                if answer.headers.get('Content-Type', '').startswith('text/html'):
                    raise ValidationError(NOT_A_PICTURE)
                data = BytesIO()
                for part in answer.stream(65536):
                    data.write(part)
                    if data.tell() > MAX_BYTES:
                        raise ValidationError('Use a picture smaller than 8 MB.')
                    if monotonic() > end:
                        raise ValidationError('The other website is too slow. Save the picture and upload it instead.')
            finally:
                answer.close()
            data.size = data.tell()
            data.seek(0)
            return prepare_image(data)
    except (urllib3.exceptions.HTTPError, OSError, ValueError):
        raise ValidationError('This picture couldn’t be loaded. Check the link, or save the picture and upload it instead.') from None
    raise ValidationError('This link leads from page to page without reaching a picture.')
