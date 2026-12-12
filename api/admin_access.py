"""Who may use Django's own admin site, and where it lives.

The admin is served at ADMIN_URL (an environment variable). Outside the demo
it defaults to "admin/". In DEMO_MODE it is off unless ADMIN_URL is set, and
then only the owner's own superuser account can use it: the shared demo logins
(demo_*) and per-visitor accounts (visitor_*) are refused even though
demo_admin is a superuser, so demo visitors can never edit users or passwords.
Admin logins are throttled with the same limits as the site's login form.
"""
import os

from django.conf import settings
from django.contrib import admin
from django.http import HttpResponse

from . import ratelimit
from .sandbox import VISITOR_PREFIX

DEMO_PREFIXES = ("demo_", VISITOR_PREFIX)


def admin_path():
    """URL prefix for the admin ("secret-path/"), or None when it is off."""
    raw = os.getenv("ADMIN_URL", "").strip().strip("/")
    if not raw:
        return None if settings.DEMO_MODE else "admin/"
    return raw + "/"


def owner_only(request):
    """AdminSite.has_permission: active superusers that are not demo accounts."""
    user = request.user
    if not (user.is_active and user.is_superuser):
        return False
    if settings.DEMO_MODE and user.get_username().startswith(DEMO_PREFIXES):
        return False
    return True


def install(site=admin.site):
    """Lock the admin site down (called from the root URLconf)."""
    site.has_permission = owner_only
    original_login = site.login

    def login(request, extra_context=None):
        if request.method != "POST":
            return original_login(request, extra_context)
        username = request.POST.get("username", "")
        if ratelimit.is_locked(request, username):
            return HttpResponse("Too many failed login attempts. Please try again later.",
                                status=429, content_type="text/plain")
        response = original_login(request, extra_context)
        if request.user.is_authenticated and owner_only(request):
            ratelimit.reset(request, username)
        else:
            ratelimit.register_failure(request, username)
        return response

    site.login = login
    site.site_header = "MarketHub administration"
    site.site_title = "MarketHub admin"
