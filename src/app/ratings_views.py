"""The Ratings page shell; everything on it loads from ``/api/v1/ratings/``."""

from django.middleware.csrf import get_token
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET


@never_cache
@require_GET
def ratings_page(request):
    """Show what is left to rate, existing ratings and how they compare."""
    props = {"csrfToken": get_token(request)}
    return render(request, "app/ratings.html", {"ratings_props": props})
