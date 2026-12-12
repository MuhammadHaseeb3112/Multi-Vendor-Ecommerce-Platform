"""Product search.

On PostgreSQL: full-text search (stemmed, so "phones" finds "Phone") over
name, brand, tags and short description, ranked by relevance, backed by a
GIN index (migration 0012). Partial words ("sams") and category names still
match through a plain substring test. On SQLite (local development) only the
substring test is used.
"""
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db import connection
from django.db.models import Q

# Must match the expression of the GIN index in migration 0012 exactly, or
# PostgreSQL will not use the index.
SEARCH_CONFIG = "english"
PRODUCT_VECTOR = SearchVector("name", "brand", "tags", "short_details", config=SEARCH_CONFIG)


def _substring(query):
    return (Q(name__icontains=query) | Q(brand__icontains=query)
            | Q(short_details__icontains=query) | Q(category__name__icontains=query))


def search(products, query):
    """Filter a Product queryset by `query`, best matches first."""
    query = (query or "").strip()
    if not query:
        return products
    if connection.vendor != "postgresql":
        return products.filter(_substring(query)).order_by("-id")
    ts_query = SearchQuery(query, search_type="websearch", config=SEARCH_CONFIG)
    return (
        products.annotate(document=PRODUCT_VECTOR, rank=SearchRank(PRODUCT_VECTOR, ts_query))
        .filter(Q(document=ts_query) | _substring(query))
        .order_by("-rank", "-id")
    )
