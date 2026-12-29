"""The visitor's address, for rate limits.

Production traffic takes one path: Cloudflare, then the cloudflared container, then
Gunicorn on the Docker network (see docker-compose.example.yml). Cloudflare sets
``CF-Connecting-IP`` itself, so we read it only when the direct peer is inside
``settings.TRUSTED_PROXY_NETWORKS``. Every other request is keyed on ``REMOTE_ADDR``.
We never read ``X-Forwarded-For``, because a client can send its own value.
"""

import ipaddress

from django.conf import settings


def get_client_ip(request):
    """Return the visitor's IP address as a string."""
    remote_addr = request.META.get("REMOTE_ADDR") or "127.0.0.1"
    try:
        peer = ipaddress.ip_address(remote_addr)
        if any(peer in network for network in settings.TRUSTED_PROXY_NETWORKS):
            return str(ipaddress.ip_address(request.META.get("HTTP_CF_CONNECTING_IP", "").strip()))
    except ValueError:
        pass
    return remote_addr
