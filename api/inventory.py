"""Stock bookkeeping that cannot oversell.

Stock is taken when an order is placed: the product rows are locked with
SELECT ... FOR UPDATE (in id order, so two checkouts never deadlock), checked
and decremented inside the checkout transaction. A second checkout for the
last item waits for the first one's lock and then sees the new stock.
Cancelling an order puts its stock back.
"""
from collections import defaultdict

from django.db import transaction
from django.db.models import F

from .caching import CATALOG, bump
from .models import Product


class OutOfStock(Exception):
    """Raised with the product name when there is not enough stock."""


def _lock(product_ids):
    return {
        p.pk: p
        for p in Product.all_objects.select_for_update().filter(pk__in=product_ids).order_by("pk")
    }


def take(quantities):
    """Decrement stock for {product_id: quantity}. Must run inside
    transaction.atomic(); raises OutOfStock (nothing is changed then)."""
    products = _lock(quantities)
    for product_id, quantity in quantities.items():
        product = products.get(product_id)
        if product is None or product.stock < quantity:
            raise OutOfStock(product.name if product else str(product_id))
    for product_id, quantity in quantities.items():
        Product.all_objects.filter(pk=product_id).update(stock=F("stock") - quantity)
    transaction.on_commit(lambda: bump(CATALOG))


def quantities_for(items):
    """{product_id: total quantity} for cart or order items."""
    totals = defaultdict(int)
    for item in items:
        totals[item.product_id] += item.quantity
    return dict(totals)


def take_for_order(order):
    """For orders placed before stock was reserved at checkout: take it now
    (when the order moves to Processing). No-op for newer orders."""
    if order.stock_reserved:
        return
    take(quantities_for(order.items.all()))
    order.stock_reserved = True
    order.save(update_fields=["stock_reserved"])


def release_for_order(order):
    """Put a cancelled order's stock back (once)."""
    if not order.stock_reserved:
        return
    for product_id, quantity in quantities_for(order.items.all()).items():
        Product.all_objects.filter(pk=product_id).update(stock=F("stock") + quantity)
    order.stock_reserved = False
    order.save(update_fields=["stock_reserved"])
    transaction.on_commit(lambda: bump(CATALOG))
