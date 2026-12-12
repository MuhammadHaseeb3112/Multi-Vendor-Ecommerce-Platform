"""Bump the cache version of a data group whenever one of its rows changes
(see api/caching.py). Registered in ApiConfig.ready()."""
from django.contrib.auth import get_user_model
from django.db.models.signals import m2m_changed, post_delete, post_save

from .caching import CATALOG, ORDERS, bump
from .models import (
    Category,
    Coupon,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductColorVariant,
    ProductSizeVariant,
    Review,
    Vendor,
    Withdrawal,
)

GROUPS = {
    Category: (CATALOG,),
    Product: (CATALOG,),
    ProductColorVariant: (CATALOG,),
    ProductSizeVariant: (CATALOG,),
    Review: (CATALOG,),
    Vendor: (CATALOG, ORDERS),
    Order: (ORDERS,),
    OrderItem: (ORDERS,),
    Payment: (ORDERS,),
    Withdrawal: (ORDERS,),
    Coupon: (ORDERS,),
}


def _invalidate(sender, **kwargs):
    groups = GROUPS.get(sender)
    if groups:
        bump(*groups)


def _user_changed(sender, **kwargs):
    # Customer and vendor counts on the admin dashboard.
    if kwargs.get("created") or kwargs.get("signal") is post_delete:
        bump(ORDERS)


def _make_thumbnails(sender, instance, **kwargs):
    # New or replaced product image: make its WebP thumbnails now (a few
    # hundred milliseconds, once per upload).
    if instance.image and instance.thumb_source != instance.image.name:
        from .images import generate_thumbnails
        generate_thumbnails(instance)


def connect():
    post_save.connect(_make_thumbnails, sender=Product, dispatch_uid="product-thumbnails")
    for model in GROUPS:
        post_save.connect(_invalidate, sender=model, dispatch_uid=f"cache-save-{model.__name__}")
        post_delete.connect(_invalidate, sender=model, dispatch_uid=f"cache-del-{model.__name__}")
    user = get_user_model()
    post_save.connect(_user_changed, sender=user, dispatch_uid="cache-user-save")
    post_delete.connect(_user_changed, sender=user, dispatch_uid="cache-user-del")
    m2m_changed.connect(_invalidate, sender=Coupon.applicable_products.through, dispatch_uid="cache-coupon-m2m")
