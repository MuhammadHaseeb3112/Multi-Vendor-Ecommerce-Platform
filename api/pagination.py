"""One pagination rule for every list page.

?page=N picks the page, ?page_size=N (1-100) the number of rows; anything
else falls back to the page's default. No list ever returns more than
MAX_PAGE_SIZE rows in one response.
"""
from django.core.paginator import Paginator

MAX_PAGE_SIZE = 100


def page_size(request, default):
    try:
        size = int(request.GET.get("page_size", default))
    except (TypeError, ValueError):
        return default
    return max(1, min(size, MAX_PAGE_SIZE))


def paginate(request, queryset, per_page=20, param="page"):
    """Return the requested Page of `queryset` (an ordered queryset or list).
    `param` lets one page hold two lists (e.g. ?page= and ?bought_page=)."""
    size = page_size(request, min(per_page, MAX_PAGE_SIZE))
    return Paginator(queryset, size).get_page(request.GET.get(param))
