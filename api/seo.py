"""Search-engine and monitoring endpoints: robots.txt, sitemap.xml, /health/.

The sitemaps use the default (sandbox-aware) managers, so in the public demo
they list only the shared catalogue, never a visitor's private test store.
"""
import logging

from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.core.cache import cache
from django.db import connection
from django.db.models import Exists, OuterRef
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.http import require_GET

from .models import Product, Vendor, categories_with_products

logger = logging.getLogger(__name__)


class StaticPagesSitemap(Sitemap):
    changefreq = "weekly"

    def items(self):
        return ["home", "shop", "about_us", "contact", "track_order"]

    def location(self, item):
        return reverse(item)

    def priority(self, item):
        return {"home": 1.0, "shop": 0.9}.get(item, 0.5)


class ProductSitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.8

    def items(self):
        return Product.objects.filter(is_available=True).order_by("id")

    def location(self, product):
        return reverse("product_detail", args=[product.slug])

    def lastmod(self, product):
        return product.updated_at


class CategorySitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.7

    def items(self):
        return categories_with_products().exclude(slug="").order_by("id")

    def location(self, category):
        return reverse("category_products", args=[category.slug])


class VendorSitemap(Sitemap):
    """Public store pages of vendors that have something for sale."""
    changefreq = "weekly"
    priority = 0.6

    def items(self):
        selling = Product.objects.filter(vendor=OuterRef("pk"), is_available=True)
        return (
            Vendor.objects.filter(Exists(selling))
            .exclude(vendor_slug__isnull=True).exclude(vendor_slug="")
            .order_by("id")
        )

    def location(self, vendor):
        return reverse("vendor_detail", args=[vendor.vendor_slug])


SITEMAPS = {
    "pages": StaticPagesSitemap,
    "products": ProductSitemap,
    "categories": CategorySitemap,
    "vendors": VendorSitemap,
}

# Areas that need a login or hold personal data: not for search engines.
PRIVATE_PATHS = [
    "/admin-panel/", "/admin/", "/vendor/dashboard/", "/vendor/products/",
    "/vendor/orders/", "/vendor/earnings/", "/vendor/payments/", "/vendor/edit-profile/",
    "/dashboard/", "/my-orders/", "/profile/", "/cart/", "/checkout/", "/receipt/",
    "/order/", "/orders/", "/order-history/", "/payments/", "/track-orders/",
    "/update-payment-method/", "/password-reset/", "/reset/", "/activate/", "/demo/",
    "/ajax/", "/search/",
]


@require_GET
@cache_control(max_age=86400, public=True)
def robots_txt(request):
    lines = ["User-agent: *"]
    lines += [f"Disallow: {path}" for path in PRIVATE_PATHS]
    lines += ["Allow: /", "", f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain; charset=utf-8")


def _check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()


def _check_cache():
    """Write and read back a key: proves Redis (or the database cache) works."""
    key = "health:probe"
    token = get_random_string(12)
    cache.set(key, token, 30)
    if cache.get(key) != token:
        raise RuntimeError("cache read-back mismatch")


@require_GET
@never_cache
def health(request):
    """For uptime monitors and the deploy script: 200 when the app, its
    database and its cache (Redis in production) answer, 503 otherwise.
    Shows which part failed, never why."""
    result = {"status": "ok"}
    for name, check in (("database", _check_database), ("cache", _check_cache)):
        try:
            check()
            result[name] = "ok"
        except Exception:
            logger.exception("Health check failed: %s", name)
            result[name] = "unavailable"
            result["status"] = "error"
    result["cache_backend"] = "redis" if "redis" in settings.CACHES["default"]["BACKEND"].lower() else "database"
    return JsonResponse(result, status=200 if result["status"] == "ok" else 503)
