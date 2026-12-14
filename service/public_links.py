"""Validate the origin used for classroom links (including HTTPS default port)."""
from urllib.parse import urlsplit
import re

def normalize_origin(value):
    value = value.strip()
    if not value or any(c.isspace() for c in value) or '\\' in value:
        raise ValueError('Invalid origin')
    u = urlsplit(value)
    if u.scheme not in ('http', 'https') or not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or u.path not in ('', '/'):
        raise ValueError('Invalid origin')
    port = u.port
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('Invalid port')
    if not re.fullmatch(r'[A-Za-z0-9.-]+', u.hostname):
        raise ValueError('Invalid hostname')
    if u.scheme == 'http' and u.hostname not in ('localhost', '127.0.0.1') and not re.fullmatch(r'(?:10\.|192\.168\.|172\.(?:1[6-9]|2[0-9]|3[01])\.)[0-9.]+', u.hostname):
        raise ValueError('Public links require HTTPS')
    return f'{u.scheme}://{u.netloc}'

def assignment_url(origin, token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise ValueError('Invalid token')
    return normalize_origin(origin) + '/?assignment=' + token
