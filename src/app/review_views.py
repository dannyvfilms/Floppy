"""
Individual review pages and the per-profile review browser (issue #2449).

A review is an existing tracker note the owner has published; these views
only decide who may see it and render it. They are the web surface for
public and unlisted reviews, so anonymous visitors are allowed exactly
where the visibility allows (the same policy public lists already use),
and private reviews answer 404 to everyone but their owner.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from app.models.choices import ReviewVisibility
from app.services import reviews as review_service
from app.templatetags import app_tags

User = get_user_model()


def _base_template(request):
    public_view = not request.user.is_authenticated
    return "base_public.html" if public_view else "base.html", public_view


@login_not_required
@never_cache
@require_http_methods(["GET", "POST"])
def review_detail(request, review_uuid):
    """Show one published review at its durable link, with owner controls."""
    entry = review_service.find_review(review_uuid)
    if entry is None or not review_service.visible_to(entry, request.user):
        raise Http404

    is_owner = (
        request.user.is_authenticated and review_service.owner_of(entry) == request.user
    )

    if request.method == "POST":
        if not is_owner:
            raise Http404
        action = request.POST.get("action", "save")
        try:
            if action == "delete":
                review_service.remove_review(entry)
                messages.success(request, _("Review removed. Your private note is kept."))
                return redirect("user_profile", username=request.user.username)
            review_service.set_review_publication(
                entry,
                request.POST.get("review_visibility", ReviewVisibility.PRIVATE),
                bool(request.POST.get("review_contains_spoilers")),
            )
            messages.success(request, _("Review settings saved."))
        except ValueError:
            messages.error(request, _("Those review settings could not be saved."))
        return redirect(
            reverse("review_detail", kwargs={"review_uuid": entry.review_uuid})
        )

    review = review_service.review_context(entry)
    show_body = is_owner or not review["contains_spoilers"] or (
        request.GET.get("spoilers") == "1"
    )
    base_template, public_view = _base_template(request)
    og_description = (
        _("A review with spoilers by %(author)s about %(title)s.")
        % {"author": review["author_username"], "title": review["title"]}
        if review["contains_spoilers"]
        else review["excerpt"]
    )
    proxied_image = app_tags.image_url(review["image"]) if review["image"] else ""
    og_image = (
        request.build_absolute_uri(proxied_image)
        if proxied_image.startswith("/")
        else proxied_image
    )
    return render(
        request,
        "app/review_detail.html",
        {
            "user": request.user,
            "review": review,
            "is_owner": is_owner,
            "show_body": show_body,
            "public_view": public_view,
            "base_template": base_template,
            "visibility_choices": ReviewVisibility.choices,
            "og_description": og_description,
            "canonical_url": request.build_absolute_uri(request.path),
            "og_image": og_image,
            "reviews_url": reverse("user_reviews", kwargs={"username": review["author_username"]}),
        },
    )


@login_not_required
@never_cache
@require_GET
def user_reviews(request, username):
    """Browse a profile's reviews: public ones, or all of your own."""
    profile_user = get_object_or_404(User, username=username)
    is_own_profile = request.user.is_authenticated and request.user == profile_user

    if is_own_profile:
        entries = review_service.reviews_for_user(profile_user)
    else:
        entries = review_service.reviews_for_user(
            profile_user, visibilities=[ReviewVisibility.PUBLIC]
        )
    presented = [review_service.review_context(entry) for entry in entries]

    media_type = request.GET.get("media_type", "all")
    sort = request.GET.get("sort", "newest")
    if sort not in review_service.SORT_CHOICES:
        sort = "newest"
    presented = review_service.apply_reviews_query(
        presented,
        query=request.GET.get("q", ""),
        media_type=media_type,
        sort=sort,
    )
    base_template, public_view = _base_template(request)
    return render(
        request,
        "app/reviews_list.html",
        {
            "user": request.user,
            "profile_user": profile_user,
            "reviews": presented,
            "is_own_profile": is_own_profile,
            "public_view": public_view,
            "base_template": base_template,
            "current_sort": sort,
            "current_media_type": media_type,
            "search_query": request.GET.get("q", ""),
            "media_types": sorted({r["media_type"] for r in presented} | {"all"}),
            "visibility_choices": dict(ReviewVisibility.choices),
        },
    )
