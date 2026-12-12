"""Read-through caching for pages that are read far more than they change.

Every cached value lives under a key that includes a version number per data
group ("catalog" for products, categories, vendors and reviews; "orders" for
orders, payments, withdrawals and accounts). Saving or deleting any model of a
group bumps its version (api/cache_signals.py), so stale entries are never
read again and simply expire. The TTL is only a safety net.

In the public demo, visitors see their own private store and orders, so
cached values are kept per visitor ("v<id>") and shared by everyone else
("public").
"""
from django.core.cache import cache

from . import sandbox

CATALOG = "catalog"
ORDERS = "orders"


def _version(group):
    key = f"cachever:{group}"
    version = cache.get(key)
    if version is None:
        cache.add(key, 1, None)
        version = cache.get(key, 1)
    return version


def bump(*groups):
    """Invalidate everything cached under these groups."""
    for group in groups:
        key = f"cachever:{group}"
        try:
            cache.incr(key)
        except ValueError:  # not set yet (or evicted)
            cache.set(key, 2, None)


def scope():
    if sandbox.active() and sandbox.current_is_visitor.get():
        return f"v{sandbox.current_user_id.get()}"
    return "public"


def fragment_key(name, *parts, groups=(CATALOG,)):
    """Key for {% cachedfragment %}: changes with the data and the visitor scope."""
    versions = ".".join(str(_version(g)) for g in groups)
    return ":".join([name, versions, scope(), *map(str, parts)])


def cached(name, ttl, build, groups=(CATALOG,)):
    """Return the cached value of `name`, calling build() on a miss."""
    versions = ".".join(str(_version(g)) for g in groups)
    key = f"view:{name}:{versions}:{scope()}"
    value = cache.get(key)
    if value is None:
        value = build()
        cache.set(key, value, ttl)
    return value
