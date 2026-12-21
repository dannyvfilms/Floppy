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
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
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
        # The page saves in place and asks for JSON; a plain form post redirects.
        wants_json = request.headers.get("Accept") == "application/json"
        if request.POST.get("action", "save") == "delete":
            review_service.remove_review(entry)
            messages.success(request, _("Review removed. Your private note is kept."))
            profile = reverse("user_profile", args=[request.user.username])
            return (
                JsonResponse({"redirect": profile}) if wants_json else redirect(profile)
            )
        try:
            review_service.set_review_publication(
                entry,
                request.POST.get("review_visibility", ReviewVisibility.PRIVATE),
                bool(request.POST.get("review_contains_spoilers")),
            )
        except ValueError:
            if wants_json:
                return JsonResponse({"error": "invalid"}, status=400)
            messages.error(request, _("Those review settings could not be saved."))
        else:
            if wants_json:
                return JsonResponse({"url": review_service.review_path(entry)})
            messages.success(request, _("Review settings saved."))
        return redirect("review_detail", review_uuid=entry.review_uuid)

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
            "panel_props": {
                "url": review_service.review_path(entry),
                "owner": (
                    {
                        "visibility": review["visibility"],
                        "spoilers": review["contains_spoilers"],
                    }
                    if is_owner
                    else None
                ),
                "csrfToken": get_token(request) if is_owner else "",
                "labels": {
                    "share": review_service.form_labels(),
                    "remove": _("Remove review"),
                    "more": _("More"),
                    "removeTitle": _("Remove this review?"),
                    "removeMessage": _(
                        "Your note stays private in your library. "
                        "Links you shared stop working."
                    ),
                    "cancel": _("Cancel"),
                    "saveFailed": _("Those review settings could not be saved."),
                },
            },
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
    presented = review_service.apply_reviews_query(
        [review_service.review_context(entry) for entry in entries]
    )
    base_template, public_view = _base_template(request)
    return render(
        request,
        "app/reviews_list.html",
        {
            "user": request.user,
            "profile_user": profile_user,
            "public_view": public_view,
            "base_template": base_template,
            "list_props": {
                "reviews": review_service.list_props(
                    presented, request.user, show_visibility=is_own_profile
                ),
                "toolbar": True,
                "labels": review_service.list_labels(),
                "emptyTitle": _("No reviews"),
                "emptyText": (
                    _("Set a note to Public or Unlisted and it appears here.")
                    if is_own_profile
                    else _("This user hasn't published any reviews yet.")
                ),
            },
        },
    )
