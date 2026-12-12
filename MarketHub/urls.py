import os

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

urlpatterns = [
    path('', include('api.urls')),
]

# Django's own admin site lives at ADMIN_URL (see api/admin_access.py): "admin/"
# by default, off in the public demo unless ADMIN_URL is set, and usable only
# by the owner's superuser (never the shared demo logins).
from api import admin_access  # noqa: E402

admin_access.install()
if admin_access.admin_path():
    urlpatterns.insert(0, path(admin_access.admin_path(), admin.site.urls))

# Uploaded media: served by Django in development, or when SERVE_MEDIA=True
# (small single-container deployments without a separate web server).
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif os.getenv("SERVE_MEDIA", "False") == "True":
    urlpatterns += [re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT})]
# Development only (settings.ENABLE_DEBUG_TOOLBAR): Django Debug Toolbar.
if getattr(settings, "ENABLE_DEBUG_TOOLBAR", False):
    from debug_toolbar.toolbar import debug_toolbar_urls
    urlpatterns += debug_toolbar_urls()
