

from datetime import datetime

from django.conf import settings

from .caching import cached
from .models import Cart, categories_with_products


def add_year(request):
    return {'year': datetime.now().year}

def cart_total_items(request):
    # A guest without a session has no cart yet: show an empty one without
    # creating rows. Everyone else gets the request's (lazy) cart.
    if not request.user.is_authenticated and not request.session.session_key:
        return {'cart': None}
    return {'cart': getattr(request, 'cart', None) or Cart.get_or_create_cart(request)}



def monitoring(request):
    """Settings the browser error reporter needs (empty when Sentry is off)."""
    return {
        "SENTRY_FRONTEND_DSN": settings.SENTRY_FRONTEND_DSN,
        "SENTRY_ENVIRONMENT": settings.SENTRY_ENVIRONMENT,
        "SENTRY_RELEASE": settings.SENTRY_RELEASE,
    }


def demo(request):
    """Expose demo-mode details (shared logins shown on the login page)."""
    if not settings.DEMO_MODE:
        return {"DEMO_MODE": False}
    return {
        "DEMO_MODE": True,
        "demo_password": settings.DEMO_PASSWORD,
        # Customer and Vendor get private accounts (api/demoviews.py);
        # Admin is a shared, read-only view of the whole marketplace.
        "demo_accounts": [
            ("Admin", "demo_admin"),
        ],
    }


def categories(request):
    # On every page (menus): cached, refreshed when the catalogue changes.
    return {
        "categories": cached("nav-categories", 10 * 60, lambda: list(categories_with_products()))
    }
