import secrets
from http import HTTPStatus

import requests
from django.conf import settings
from django.core.cache import cache
from django.db import models, transaction
from django.db.models import Count, F, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse

from app.models import Item, MediaTypes, Sources
from app.models.item import stored_bucket
from app.providers import credentials, services
from lists import smart_rules

# IGDB artwork_type values used to classify fetched artwork images.
# Verified by sampling artwork_type + image dimensions across titles already
# tracked on this instance (Hades, Big Walk, 007 First Light, and others):
# type=2 is the one that is consistently a clean widescreen promotional image.
# type=7 was tried previously on a guess, but its shape is inconsistent across
# titles (a wide banner for some, a square for others), so it does not hold up
# as Key Art.
IGDB_ARTWORK_TYPE_KEY_ART = 2
IGDB_CAROUSEL_FAILURE_TTL = 60 * 5

# Acceptable image aspect ratio range for list artwork: from 3:2 (1.5) up to
# 16:9 (1.777..., allowing a small rounding margin up to 1.778).
MIN_ARTWORK_ASPECT_RATIO = 1.5
MAX_ARTWORK_ASPECT_RATIO = 1.778

LINK_VISIBLE_VISIBILITIES = ("public", "unlisted")


def new_private_link():
    """Return a random address for an unlisted list, too long to guess."""
    # The leading letter keeps it from ever reading as a list number.
    return f"u{secrets.token_hex(16)}"


def list_membership_item_ids(item, viewer):
    """Return the item's viewer-scoped manual-list membership addresses."""
    from app.services.floppy_identity import identity_for_item, member_item_ids

    identity = identity_for_item(item)
    if identity and (identity.has_relationships or identity.shared_group_id):
        return member_item_ids(identity, viewer)
    return (item.pk,)


def _list_membership_query(item, viewer):
    return Q(item=item) | Q(
        custom_list__is_smart=False,
        item_id__in=list_membership_item_ids(item, viewer),
    )


class CustomListManager(models.Manager):
    """Manager for custom lists."""

    def get_user_lists(self, user, search=""):
        """Return the custom lists the user owns, collaborates on, or views."""
        queryset = self.filter(
            Q(owner=user) | Q(collaborators=user) | Q(viewers=user),
        )

        if search:
            queryset = queryset.filter(
                Q(name__folded__contains=search) | Q(description__folded__contains=search),
            )

        return (
            queryset.select_related("owner")
            .prefetch_related("collaborators", "viewers")
            .distinct()
        )

    def get_editable_lists(self, user, search=""):
        """Return the custom lists the user owns or can edit."""
        queryset = self.filter(Q(owner=user) | Q(collaborators=user))

        if search:
            queryset = queryset.filter(
                Q(name__folded__contains=search) | Q(description__folded__contains=search),
            )

        return (
            queryset.select_related("owner")
            .prefetch_related("collaborators")
            .distinct()
        )

    def get_user_lists_with_stats(self, user, search=""):
        """Return user lists annotated with items_count and latest_update."""
        return self.get_user_lists(user, search=search).annotate(
            items_count=Coalesce(
                Subquery(
                    CustomListItem.objects.filter(custom_list_id=OuterRef("pk"))
                    .order_by()
                    .values("custom_list_id")
                    .annotate(total=Count("pk"))
                    .values("total"),
                ),
                0,
            ),
            latest_update=Subquery(
                CustomListItem.objects.filter(
                    custom_list=OuterRef("pk"),
                )
                .order_by("-date_added")
                .values("date_added")[:1],
            ),
        )

    def get_user_lists_with_item(self, user, item):
        """Return user lists with item membership status."""
        return (
            self.filter(
                Q(owner=user) | Q(collaborators=user) | Q(viewers=user),
            )
            .annotate(
                has_item=models.Exists(
                    CustomListItem.objects.filter(
                        _list_membership_query(item, user),
                        custom_list_id=models.OuterRef("id"),
                    ),
                ),
            )
            .prefetch_related("collaborators", "viewers")
            .distinct()
            .order_by("name")
        )

    def get_editable_lists_with_item(self, user, item):
        """Return editable user lists with item membership status."""
        return (
            self.filter(Q(owner=user) | Q(collaborators=user))
            .annotate(
                has_item=models.Exists(
                    CustomListItem.objects.filter(
                        _list_membership_query(item, user),
                        custom_list_id=models.OuterRef("id"),
                    ),
                ),
            )
            .prefetch_related("collaborators")
            .distinct()
            .order_by("name")
        )

    def get_by_reference(self, list_reference):
        """Return a list by numeric ID or a link-accessible custom slug."""
        reference = str(list_reference or "").strip()
        if not reference:
            return None

        queryset = self.select_related("owner").prefetch_related(
            "collaborators",
            "viewers",
        )
        if reference.isdigit():
            return queryset.filter(id=int(reference)).first()
        custom_list = queryset.filter(
            public_slug=reference,
            visibility__in=LINK_VISIBLE_VISIBILITIES,
        ).first()
        if custom_list is not None:
            custom_list.opened_by_link = True
        return custom_list

    def get_public_list(self, list_reference):
        """Return a list anyone may open with this reference, else None.

        A public list opens by number or slug, an unlisted one by slug only.
        """
        custom_list = self.get_by_reference(list_reference)
        if custom_list is not None and custom_list.user_can_view(None):
            return custom_list
        return None


class CustomList(models.Model):
    """Model for custom lists."""

    SOURCE_CHOICES = [
        ("local", "Local"),
        ("trakt", "Trakt"),
        ("mdblist", "MDBList"),
        ("wetrakr", "WeTrakr"),
        ("letterboxd", "Letterboxd"),
        ("audiobookshelf", "Audiobookshelf"),
        ("tmdb_director", "TMDB director"),
    ]

    VISIBILITY_CHOICES = [
        ("public", "Public"),
        ("unlisted", "Unlisted"),
        ("private", "Private"),
    ]

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(
        blank=True,
        default=list,
        help_text="Optional tags used to group public lists.",
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    collaborators = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="collaborated_lists",
        blank=True,
    )
    viewers = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name="viewable_lists",
        blank=True,
        help_text="Users who can read this list without changing it.",
    )
    items = models.ManyToManyField(
        Item,
        related_name="custom_lists",
        blank=True,
        through="CustomListItem",
    )
    visibility = models.CharField(
        max_length=10,
        choices=VISIBILITY_CHOICES,
        default="private",
    )
    public_slug = models.SlugField(max_length=255, blank=True, default="")
    allow_recommendations = models.BooleanField(
        default=False,
        help_text="Allow anyone to recommend items to add to this list (only for public lists)",
    )
    include_notes = models.BooleanField(
        default=False,
        help_text="Show the owner's notes on public list pages",
    )
    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default="local",
    )
    source_id = models.CharField(max_length=100, blank=True, default="")
    is_smart = models.BooleanField(default=False)
    smart_media_types = models.JSONField(
        blank=True,
        default=list,
        help_text="Media types included in this smart list.",
    )
    smart_excluded_media_types = models.JSONField(
        blank=True,
        default=list,
        help_text="Media types excluded from this smart list.",
    )
    smart_filters = models.JSONField(
        blank=True,
        default=dict,
        help_text="Saved filter criteria for smart lists.",
    )
    cover_image = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Local cover chosen for this list; empty shows its first item.",
    )
    tiers = models.JSONField(
        blank=True,
        default=list,
        help_text="Tier names and colours for the Tiers view; empty uses the defaults.",
    )

    objects = CustomListManager()

    # Set by ``get_by_reference`` when the request named the list by its slug.
    opened_by_link = False

    class Meta:
        """Meta options for the model."""

        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["public_slug"],
                condition=~Q(public_slug=""),
                name="lists_customlist_public_slug_unique",
            ),
        ]

    def __str__(self):
        """Return the name of the custom list."""
        return self.name

    def save(self, *args, **kwargs):
        """Keep public-only and link-only settings consistent with visibility."""
        if not self.is_public:
            self.allow_recommendations = False
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {
                    "allow_recommendations",
                }
        if not self.is_viewable_by_link:
            self.include_notes = False
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"include_notes"}
        if self.is_unlisted and not self.public_slug:
            # Its link is all that opens an unlisted list to other people.
            self.public_slug = new_private_link()
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"public_slug"}
        return super().save(*args, **kwargs)

    def get_absolute_url(self):
        """Return the preferred detail URL for this list."""
        return reverse("list_detail", args=[self.public_reference])

    def user_can_view(self, user):
        """Check if the user can view the list.

        Anyone may view a public list, and an unlisted one they opened by its
        link. An unlisted list found by number is private to its own people.
        """
        if self.is_public or (self.is_unlisted and self.opened_by_link):
            return True
        if not user or not user.is_authenticated:
            return False
        # Otherwise only the owner, editors and viewers.
        return (
            self.owner == user
            or user in self.collaborators.all()
            or user in self.viewers.all()
        )

    def user_can_edit(self, user):
        """Check if the user can edit the list."""
        if not user or not user.is_authenticated:
            return False
        return self.owner == user or user in self.collaborators.all()

    def user_can_delete(self, user):
        """Check if the user can delete the list."""
        if not user or not user.is_authenticated:
            return False
        return self.owner == user

    def user_role(self, user):
        """Return the user's role on this list, or an empty string."""
        if not user or not user.is_authenticated:
            return ""
        if self.owner == user:
            return "Owner"
        if user in self.collaborators.all():
            return "Collaborator"
        if user in self.viewers.all():
            return "Viewer"
        return ""

    def get_list_item(self, list_item_id, *, include_item=False):
        """Return a list item by list-scoped id for this custom list."""
        queryset = CustomListItem.objects.filter(custom_list=self)
        if include_item:
            queryset = queryset.select_related("item")
        return queryset.get(list_item_id=list_item_id)

    def get_list_item_by_media(
        self,
        media_id,
        source,
        media_type,
        season_number=None,
        episode_number=None,
        library_media_type=None,
        *,
        viewer=None,
    ):
        """Return a list item for this custom list matched by media identifiers.

        Raises ``MultipleObjectsReturned`` for multiple exact matches and
        ``AmbiguousLinkedListItems`` for multiple linked matches.
        """
        filters = {
            "custom_list": self,
            "item__media_id": media_id,
            "item__source": source,
            "item__media_type": media_type,
        }
        if library_media_type:
            filters["item__library_media_type"] = stored_bucket(
                media_type, library_media_type
            )

        if season_number is not None:
            filters["item__season_number"] = season_number

        if episode_number is not None:
            filters["item__episode_number"] = episode_number

        matching = CustomListItem.objects.filter(custom_list=self).select_related("item")
        try:
            return matching.get(**filters)
        except CustomListItem.DoesNotExist:
            if viewer is None or self.is_smart:
                raise
        from app.services.floppy_identity import items_with_linked_peers

        addressed = Item.objects.filter(**{
            key.removeprefix("item__"): value
            for key, value in filters.items()
            if key.startswith("item__")
        })
        try:
            return matching.get(item__in=items_with_linked_peers(addressed, viewer))
        except CustomListItem.MultipleObjectsReturned as error:
            raise AmbiguousLinkedListItems from error

    @property
    def is_public(self):
        """Return whether the list is publicly listed."""
        return self.visibility == "public"

    @property
    def is_unlisted(self):
        """Return whether the list is reachable only by its link."""
        return self.visibility == "unlisted"

    @property
    def is_viewable_by_link(self):
        """Return whether anyone with the link can view the list."""
        return self.visibility in LINK_VISIBLE_VISIBILITIES

    @property
    def public_reference(self):
        """Return the shareable list reference."""
        if self.is_viewable_by_link and self.public_slug:
            return self.public_slug
        return str(self.id)

    def can_recommend(self):
        """Check if recommendations are allowed for this list."""
        return self.visibility == "public" and self.allow_recommendations

    def get_smart_items_queryset(self):
        """Build a queryset of items that match this smart list definition."""
        if not self.is_smart:
            return Item.objects.none()
        normalized_rules = smart_rules.normalize_list_rules(self)

        matched_item_ids = smart_rules.collect_matching_item_ids(
            self.owner, normalized_rules
        )
        return Item.objects.filter(id__in=matched_item_ids)

    def sync_smart_items(self):
        """Synchronize list membership for smart lists."""
        if not self.is_smart:
            return

        target_item_ids = set(
            self.get_smart_items_queryset().values_list("id", flat=True)
        )
        existing_item_ids = set(
            CustomListItem.objects.filter(custom_list=self).values_list(
                "item_id", flat=True
            ),
        )

        to_remove = existing_item_ids - target_item_ids
        to_add = target_item_ids - existing_item_ids

        if to_remove:
            CustomListItem.objects.filter(
                custom_list=self, item_id__in=to_remove
            ).delete()
        if to_add:
            CustomListItem.objects.bulk_create(
                [
                    CustomListItem(
                        custom_list=self, item_id=item_id, added_by=self.owner
                    )
                    for item_id in to_add
                ],
            )

    @property
    def picker_cover(self):
        """Return the cover to show as current in the cover picker, without a provider call."""
        if self.cover_image:
            return self.cover_image
        membership = (
            self.customlistitem_set.select_related("item")
            .order_by("date_added", "pk")
            .first()
        )
        return membership.item.image if membership else settings.IMG_NONE

    @property
    def image(self):
        """Return the chosen cover, else the image of the first item in the list.

        For TMDB movies and TV shows, prefer horizontal backdrop image
        over the 2:3 poster for better display in list cards.
        For IGDB games, prefer widescreen screenshots or artworks over cover art.
        """
        if self.cover_image:
            return self.cover_image
        first_item = None
        prefetched_list_items = getattr(self, "_prefetched_objects_cache", {}).get(
            "customlistitem_set",
        )
        if prefetched_list_items:
            first_item = prefetched_list_items[0].item
        if first_item is None:
            membership = (
                self.customlistitem_set.select_related("item")
                .order_by("date_added", "pk")
                .first()
            )
            first_item = membership.item if membership else None
        if not first_item:
            return settings.IMG_NONE

        # For TMDB movies and TV shows, try to get backdrop image
        if first_item.source == Sources.TMDB.value and first_item.media_type in (
            MediaTypes.MOVIE.value,
            MediaTypes.TV.value,
        ):
            try:
                backdrop_url = self._get_tmdb_backdrop(
                    first_item.media_type,
                    first_item.media_id,
                )
                if backdrop_url and backdrop_url != settings.IMG_NONE:
                    return backdrop_url
            except Exception:  # noqa: S110  # deliberate best-effort; failure is non-fatal here
                # If anything fails, fall back to regular poster
                pass

        # For IGDB games, try to get widescreen artwork or screenshot
        if (
            first_item.source == Sources.IGDB.value
            and first_item.media_type == MediaTypes.GAME.value
        ):
            try:
                import logging

                logger = logging.getLogger(__name__)
                logger.debug(
                    "Attempting to get IGDB backdrop for list cover: game_id=%s, item_id=%s",
                    first_item.media_id,
                    first_item.id,
                )
                backdrop_url = self._get_igdb_backdrop(first_item.media_id)
                if backdrop_url and backdrop_url != settings.IMG_NONE:
                    logger.debug(
                        "Using IGDB backdrop for list cover: %s",
                        backdrop_url,
                    )
                    return backdrop_url
                logger.debug(
                    "No IGDB backdrop found, falling back to cover art for game %s",
                    first_item.media_id,
                )
            except Exception as exc:
                import logging

                logger = logging.getLogger(__name__)
                logger.warning(
                    "Error getting IGDB backdrop for list cover: %s",
                    exc,
                    exc_info=True,
                )
                # If anything fails, fall back to regular cover

        # Fall back to regular poster image
        return first_item.image

    def _get_tmdb_backdrop(self, media_type, media_id):
        """Delegate shared TMDB artwork fetching outside list persistence."""
        from app.backdrops import get_tmdb_backdrop

        return get_tmdb_backdrop(media_type, media_id)

    def _get_igdb_backdrop(self, media_id):
        """Get widescreen backdrop image URL from IGDB for games.

        Prefers artworks (promotional images, typically widescreen) over screenshots.
        Uses caching to avoid repeated API calls for the same item.

        First tries to extract from the raw API response used by igdb.game(),
        then falls back to a lightweight API call if needed.
        """
        import logging

        logger = logging.getLogger(__name__)

        cache_key = f"igdb_backdrop_{media_id}"
        cached_backdrop = cache.get(cache_key)
        if cached_backdrop is not None:
            if cached_backdrop == settings.IMG_NONE:
                logger.debug(
                    "IGDB backdrop cache hit (no backdrop): game_id=%s, cache_key=%s",
                    media_id,
                    cache_key,
                )
            else:
                logger.debug(
                    "IGDB backdrop cache hit: game_id=%s, url=%s",
                    media_id,
                    cached_backdrop,
                )
            return cached_backdrop

        # Try to get artworks/screenshots from a fresh API call
        # We make our own call because igdb.game() caches processed data, not raw response
        try:
            import requests

            from app.providers import igdb, services

            logger.debug(
                "IGDB backdrop cache miss for game_id=%s, making API request", media_id
            )

            # Make a lightweight request to get artwork image_ids and screenshot image_ids
            # We request both artworks.image_id (to get image_ids) and artworks (to get artwork IDs for fetching image_type)
            # Note: IGDB API doesn't support artworks.image_type as nested field,
            # so we'll fetch artworks separately to get image_type
            # Key Art is identified by artwork_type=2 in the artworks endpoint, not a separate field
            access_token = igdb.get_access_token()
            url = "https://api.igdb.com/v4/games"
            data = (
                "fields artworks,artworks.image_id,screenshots,screenshots.image_id;"
                f"where id = {media_id};"
            )
            headers = {
                "Client-ID": credentials.get("igdb", "client_id"),
                "Authorization": f"Bearer {access_token}",
            }

            logger.debug(
                "Making IGDB API request for game %s: url=%s, fields=artworks,screenshots",
                media_id,
                url,
            )

            try:
                response = services.api_request(
                    Sources.IGDB.value,
                    "POST",
                    url,
                    data=data,
                    headers=headers,
                )
            except requests.exceptions.HTTPError as error:
                # Handle token refresh like igdb.game() does
                from app.providers.igdb import handle_error

                error_resp = handle_error(error)
                if error_resp and error_resp.get("retry"):
                    logger.debug(
                        "Retrying IGDB API request with new access token for game %s",
                        media_id,
                    )
                    headers["Authorization"] = f"Bearer {igdb.get_access_token()}"
                    response = services.api_request(
                        Sources.IGDB.value,
                        "POST",
                        url,
                        data=data,
                        headers=headers,
                    )
                else:
                    raise

            logger.debug(
                "IGDB API response for game %s: type=%s, length=%s",
                media_id,
                type(response),
                len(response) if response else 0,
            )

            if response and len(response) > 0:
                game_response = response[0]
                logger.debug(
                    "IGDB game response for %s - keys: %s",
                    media_id,
                    list(game_response.keys())
                    if isinstance(game_response, dict)
                    else None,
                )

                # Get artwork and screenshot data
                # When requesting artworks.image_id, IGDB returns a list of dicts with image_id
                # When requesting just artworks, IGDB returns a list of artwork IDs
                artworks_raw = game_response.get("artworks") or []
                screenshots_raw = game_response.get("screenshots") or []

                # Extract artwork IDs and image_ids
                artwork_ids = []  # Artwork record IDs for fetching details to get image_type
                artwork_image_ids = []  # Direct image_ids from nested field

                # Process artworks - check if we got nested data or just IDs
                if artworks_raw:
                    if isinstance(artworks_raw[0], dict):
                        # We got nested data with image_id (from artworks.image_id request)
                        for artwork in artworks_raw:
                            image_id = artwork.get("image_id")
                            artwork_id = artwork.get("id")
                            if image_id:
                                artwork_image_ids.append(image_id)
                            if artwork_id:
                                artwork_ids.append(artwork_id)
                    else:
                        # Just a list of artwork IDs (from artworks request)
                        artwork_ids = artworks_raw

                # Extract screenshot image_ids
                screenshot_ids = []
                if screenshots_raw:
                    if isinstance(screenshots_raw[0], dict):
                        screenshot_ids = [
                            s.get("image_id")
                            for s in screenshots_raw
                            if s.get("image_id")
                        ]
                    else:
                        screenshot_ids = screenshots_raw

                logger.debug(
                    "IGDB artwork data for game %s: raw_count=%s, artwork_ids=%s, artwork_image_ids=%s",
                    media_id,
                    len(artworks_raw),
                    artwork_ids,
                    artwork_image_ids,
                )
                logger.debug(
                    "IGDB screenshot IDs for game %s: count=%s, data=%s",
                    media_id,
                    len(screenshot_ids),
                    screenshot_ids,
                )

                # Fetch artwork details to get image_type (to identify Key Art)
                # Key Art is identified by artwork_type=2 in the artworks endpoint
                key_arts = []
                other_artworks = []

                # Fetch artwork details to get image_type (to identify Key Art)
                # Even if we have image_ids, we still need image_type to prioritize Key Art
                if artwork_ids:
                    # Fetch artwork details with image_type
                    # IGDB API uses "in" operator for multiple IDs: where id = (1,2,3);
                    artworks_url = "https://api.igdb.com/v4/artworks"

                    # Process artworks in batches to avoid query length issues
                    batch_size = 50
                    all_artwork_details = []

                    logger.debug(
                        "Fetching artwork details for game %s: %s artworks",
                        media_id,
                        len(artwork_ids),
                    )

                    try:
                        for i in range(0, len(artwork_ids), batch_size):
                            batch_ids = artwork_ids[i : i + batch_size]
                            artwork_id_list = ",".join(str(aid) for aid in batch_ids)
                            # Key Art is artwork_type=2, verified against sampled images
                            artworks_data = (
                                f"fields image_id,artwork_type;"
                                f"where id = ({artwork_id_list});"
                            )

                            logger.debug(
                                "Fetching artwork details batch %s-%s for game %s",
                                i + 1,
                                min(i + batch_size, len(artwork_ids)),
                                media_id,
                            )

                            try:
                                artworks_response = services.api_request(
                                    Sources.IGDB.value,
                                    "POST",
                                    artworks_url,
                                    data=artworks_data,
                                    headers=headers,
                                )
                                if artworks_response:
                                    all_artwork_details.extend(artworks_response)
                            except requests.exceptions.HTTPError as error:
                                # Log the actual error response for debugging
                                try:
                                    error_json = error.response.json()
                                    logger.warning(
                                        "IGDB artworks API error for game %s batch: %s",
                                        media_id,
                                        error_json,
                                    )
                                except Exception:
                                    logger.warning(
                                        "IGDB artworks API error for game %s batch: %s",
                                        media_id,
                                        error,
                                    )
                                # Continue with other batches even if one fails
                                continue

                        if all_artwork_details:
                            # Log all artwork types to help identify which is Key Art
                            artwork_types_found = {}
                            for artwork in all_artwork_details:
                                artwork_type = artwork.get("artwork_type")
                                if artwork_type is not None:
                                    artwork_types_found[artwork_type] = (
                                        artwork_types_found.get(artwork_type, 0) + 1
                                    )
                            logger.debug(
                                "Artwork types found for game %s: %s",
                                media_id,
                                artwork_types_found,
                            )

                            for artwork in all_artwork_details:
                                image_id = artwork.get("image_id")
                                artwork_type = artwork.get("artwork_type")
                                if image_id:
                                    if artwork_type == IGDB_ARTWORK_TYPE_KEY_ART:
                                        key_arts.append(image_id)
                                        logger.debug(
                                            "Identified Key Art for game %s: image_id=%s, artwork_type=%s",
                                            media_id,
                                            image_id,
                                            artwork_type,
                                        )
                                    else:
                                        other_artworks.append(image_id)
                                        logger.debug(
                                            "Other artwork for game %s: image_id=%s, artwork_type=%s",
                                            media_id,
                                            image_id,
                                            artwork_type,
                                        )

                            logger.debug(
                                "Separated artworks for game %s: Key Arts=%s, Other artworks=%s",
                                media_id,
                                len(key_arts),
                                len(other_artworks),
                            )
                        else:
                            logger.warning(
                                "No artwork details returned for game %s", media_id
                            )
                            # Fallback to using all artwork image_ids
                            if artwork_image_ids:
                                other_artworks = artwork_image_ids
                                logger.debug(
                                    "Using artwork image_ids as fallback (no artwork details returned) for game %s",
                                    media_id,
                                )
                    except Exception as exc:
                        logger.warning(
                            "Failed to fetch artwork details for game %s: %s. Will try all artworks without filtering by type.",
                            media_id,
                            exc,
                            exc_info=True,
                        )
                        # Fallback: if we have image_ids but artwork details fetch failed,
                        # use them without type filtering (will still filter by aspect ratio)
                        if artwork_image_ids:
                            other_artworks = artwork_image_ids
                            logger.debug(
                                "Using artwork image_ids as fallback (artwork details fetch failed) for game %s",
                                media_id,
                            )
                        else:
                            # No image_ids available, skip artworks
                            logger.debug(
                                "Skipping artworks for game %s due to failed artwork details fetch",
                                media_id,
                            )
                elif artwork_image_ids:
                    # We have image_ids but no artwork IDs to fetch details
                    # This shouldn't happen if we requested both, but handle it gracefully
                    other_artworks = artwork_image_ids
                    logger.debug(
                        "Using artwork image_ids directly (no artwork IDs to fetch details) for game %s",
                        media_id,
                    )

                # Process artworks with priority: Key Art first (no aspect ratio check), then filter other artworks by aspect ratio
                # First priority: Try Key Art (use directly without aspect ratio check)
                if key_arts:
                    logger.debug(
                        "Trying %s Key Art images for game %s", len(key_arts), media_id
                    )
                    # Use first Key Art image directly - Key Art is designed to be widescreen
                    key_art_id = key_arts[0]
                    backdrop_url = (
                        f"https://images.igdb.com/igdb/image/upload/"
                        f"t_screenshot_big_2x/{key_art_id}.jpg"
                    )
                    logger.info(
                        "Found IGDB Key Art backdrop for game %s: %s",
                        media_id,
                        backdrop_url,
                    )
                    cache.set(cache_key, backdrop_url, 60 * 60 * 24 * 7)
                    return backdrop_url

                # Second priority: Try other artworks, filtering by aspect ratio
                if other_artworks:
                    logger.debug(
                        "Trying %s other artwork images for game %s",
                        len(other_artworks),
                        media_id,
                    )
                    for artwork_id in other_artworks:
                        backdrop_url = self._check_igdb_image_aspect_ratio(
                            artwork_id, media_id, "artwork"
                        )
                        if backdrop_url:
                            # backdrop_url from _check_igdb_image_aspect_ratio is already the full URL
                            logger.info(
                                "Found IGDB artwork backdrop for game %s: %s",
                                media_id,
                                backdrop_url,
                            )
                            cache.set(cache_key, backdrop_url, 60 * 60 * 24 * 7)
                            return backdrop_url
                        logger.debug(
                            "Artwork image_id=%s failed aspect ratio check for game %s",
                            artwork_id,
                            media_id,
                        )

                if key_arts or other_artworks:
                    logger.debug(
                        "No suitable artworks found (after aspect ratio filtering) for game %s. Key Arts tried: %s, Other artworks tried: %s",
                        media_id,
                        len(key_arts),
                        len(other_artworks),
                    )

                # Third priority: Fall back to screenshots only if no suitable artworks found
                if screenshot_ids and len(screenshot_ids) > 0:
                    # Handle both list of dicts and list of image_ids
                    screenshot_image_id = None
                    if isinstance(screenshot_ids[0], dict):
                        screenshot_image_id = screenshot_ids[0].get("image_id")
                    else:
                        # If screenshots is a list of image_ids directly
                        screenshot_image_id = screenshot_ids[0]

                    if screenshot_image_id:
                        # Use screenshot_big_2x size for widescreen background (high quality)
                        # Screenshots don't need aspect ratio filtering per user requirements
                        backdrop_url = (
                            f"https://images.igdb.com/igdb/image/upload/"
                            f"t_screenshot_big_2x/{screenshot_image_id}.jpg"
                        )
                        logger.info(
                            "Found IGDB screenshot backdrop for game %s: %s",
                            media_id,
                            backdrop_url,
                        )
                        # Cache for 7 days
                        cache.set(cache_key, backdrop_url, 60 * 60 * 24 * 7)
                        return backdrop_url
                    logger.debug(
                        "First screenshot in list has no image_id for game %s",
                        media_id,
                    )
                else:
                    logger.debug("No screenshots found for game %s", media_id)

                logger.warning(
                    "No artworks or screenshots found for IGDB game %s. Response keys: %s",
                    media_id,
                    list(game_response.keys())
                    if isinstance(game_response, dict)
                    else None,
                )
            else:
                logger.warning("Empty response from IGDB API for game %s", media_id)
        except Exception as exc:
            logger.warning(
                "Failed to fetch IGDB backdrop for game %s: %s",
                media_id,
                exc,
                exc_info=True,
            )

        # Cache the absence of backdrop to avoid repeated failed calls
        logger.debug("Caching IMG_NONE for game %s (no backdrop found)", media_id)
        cache.set(cache_key, settings.IMG_NONE, 60 * 60 * 24)
        return settings.IMG_NONE

    def _get_igdb_carousel_media(self, media_id):
        """Return the game's video, photo image ids, and hero image id.

        Reuses the same games/artworks lookup as ``_get_igdb_backdrop`` but
        returns every usable image (Key Art first, then other artworks, then
        screenshots) instead of stopping at the first hit, plus the game's
        first IGDB video (a YouTube video id) if one exists. Callers build
        display URLs from the raw image ids so they can pick an
        aspect-ratio-preserving size (IGDB's ``t_screenshot_big_2x`` and
        similar named transforms crop to a fixed canvas -- fine for a
        cropped thumbnail strip, wrong for a lightbox).

        Unlike a single card backdrop, a carousel crops thumbnails with
        object-cover, so the per-image aspect-ratio network check
        ``_get_igdb_backdrop`` uses isn't applied here -- it would mean a
        synchronous download per photo.
        """
        import logging

        logger = logging.getLogger(__name__)

        cache_key = f"igdb_carousel_v4_{media_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        photos = []
        video = None
        # A failed lookup is cached only briefly: an IGDB error says nothing
        # about whether the game has screenshots and a trailer.
        failed = False
        try:
            from app.providers import igdb

            access_token = igdb.get_access_token()
            url = "https://api.igdb.com/v4/games"
            data = (
                "fields artworks,artworks.image_id,screenshots,screenshots.image_id;"
                f"where id = {media_id};"
            )
            headers = {
                "Client-ID": credentials.get("igdb", "client_id"),
                "Authorization": f"Bearer {access_token}",
            }

            try:
                response = services.api_request(
                    Sources.IGDB.value, "POST", url, data=data, headers=headers
                )
            except requests.exceptions.HTTPError as error:
                from app.providers.igdb import handle_error

                error_resp = handle_error(error)
                if not (error_resp and error_resp.get("retry")):
                    raise
                headers["Authorization"] = f"Bearer {igdb.get_access_token()}"
                response = services.api_request(
                    Sources.IGDB.value, "POST", url, data=data, headers=headers
                )

            try:
                videos_response = services.api_request(
                    Sources.IGDB.value,
                    "POST",
                    "https://api.igdb.com/v4/game_videos",
                    data=f"fields name,video_id;where game = {media_id};",
                    headers=headers,
                )
            except requests.exceptions.HTTPError as error:
                logger.warning(
                    "IGDB game_videos lookup failed for game %s: %s", media_id, error
                )
                failed = True
                videos_response = []
            videos = [v for v in (videos_response or []) if v.get("video_id")]
            best_video = next(
                (v for v in videos if "trailer" in (v.get("name") or "").lower()),
                next(iter(videos), None),
            )
            if best_video:
                video = {
                    "key": best_video["video_id"],
                    "name": best_video.get("name", ""),
                }

            game_response = response[0] if response else {}
            artworks_raw = game_response.get("artworks") or []
            screenshots_raw = game_response.get("screenshots") or []

            artwork_ids = [a["id"] for a in artworks_raw if a.get("id")]
            artwork_image_ids = {
                a["id"]: a["image_id"] for a in artworks_raw if a.get("image_id")
            }
            screenshot_image_ids = [
                s["image_id"] for s in screenshots_raw if s.get("image_id")
            ]

            key_art_image_ids = []
            other_artwork_image_ids = []
            if artwork_ids:
                artwork_types = {}
                artworks_url = "https://api.igdb.com/v4/artworks"
                batch_size = 50
                for i in range(0, len(artwork_ids), batch_size):
                    batch = artwork_ids[i : i + batch_size]
                    id_list = ",".join(str(aid) for aid in batch)
                    try:
                        details = services.api_request(
                            Sources.IGDB.value,
                            "POST",
                            artworks_url,
                            data=(
                                f"fields image_id,artwork_type;where id = ({id_list});"
                            ),
                            headers=headers,
                        )
                    except requests.exceptions.HTTPError as error:
                        logger.warning(
                            "IGDB artworks lookup failed for game %s batch: %s",
                            media_id,
                            error,
                        )
                        failed = True
                        continue
                    for artwork in details or []:
                        if artwork.get("image_id"):
                            artwork_types[artwork["id"]] = artwork["artwork_type"]

                for artwork_id, image_id in artwork_image_ids.items():
                    if artwork_types.get(artwork_id) == IGDB_ARTWORK_TYPE_KEY_ART:
                        key_art_image_ids.append(image_id)
                    else:
                        other_artwork_image_ids.append(image_id)

            photos.extend(
                (
                    *key_art_image_ids,
                    *other_artwork_image_ids,
                    *screenshot_image_ids,
                )
            )
        except Exception:
            failed = True
            logger.warning(
                "Failed to fetch IGDB carousel media for game %s",
                media_id,
                exc_info=True,
            )

        data = {
            "video": video,
            "photos": photos,
            "hero_image_id": next(iter(photos), None),
        }
        if failed:
            ttl = IGDB_CAROUSEL_FAILURE_TTL
        elif video or photos:
            ttl = 60 * 60 * 24 * 7
        else:
            ttl = 60 * 60 * 24
        cache.set(cache_key, data, ttl)
        return data

    def _check_igdb_image_aspect_ratio(self, image_id, media_id, image_type_label):
        """Check if an IGDB image has a suitable aspect ratio for list covers.

        Prefers 16:9 or closer to 3:2 (aspect ratio between 1.5 and 1.777).
        Skips images wider than 16:9 (aspect ratio > 1.777).

        Returns the backdrop URL if suitable, None otherwise.
        """
        import logging
        from io import BytesIO

        from PIL import Image

        logger = logging.getLogger(__name__)

        try:
            # Fetch a small version of the image to check dimensions
            # For artworks, use t_cover_big_2x; for screenshots, use t_thumb
            # But since we don't know the type here, try t_cover_big_2x first (works for artworks)
            # If that fails, we'll catch the exception and return None
            image_url = f"https://images.igdb.com/igdb/image/upload/t_cover_big_2x/{image_id}.jpg"

            logger.debug(
                "Checking aspect ratio for %s image_id=%s: fetching %s",
                image_type_label,
                image_id,
                image_url,
            )

            # Fetch image with timeout
            response = requests.get(image_url, timeout=5, stream=True)
            if response.status_code == HTTPStatus.NOT_FOUND:
                # Try t_thumb as fallback (for screenshots)
                image_url = (
                    f"https://images.igdb.com/igdb/image/upload/t_thumb/{image_id}.jpg"
                )
                response = requests.get(image_url, timeout=5, stream=True)
            response.raise_for_status()

            # Read image and check dimensions
            img_data = BytesIO(response.content)
            img = Image.open(img_data)
            width, height = img.size

            if width == 0 or height == 0:
                logger.debug(
                    "Invalid image dimensions for %s image_id=%s: %sx%s",
                    image_type_label,
                    image_id,
                    width,
                    height,
                )
                return None

            aspect_ratio = width / height
            logger.debug(
                "Image dimensions for %s image_id=%s: %sx%s, aspect_ratio=%.3f",
                image_type_label,
                image_id,
                width,
                height,
                aspect_ratio,
            )

            # Prefer 16:9 (1.777...) or closer to 3:2 (1.5)
            # Skip if wider than 16:9 (aspect_ratio > 1.778, allowing small rounding)
            # Accept if between 1.5 and 1.778 (inclusive)
            # 16:9 = 1.777777..., so we allow up to 1.778 to account for rounding
            if aspect_ratio > MAX_ARTWORK_ASPECT_RATIO:
                logger.debug(
                    "Skipping %s image_id=%s: aspect ratio %.3f is wider than 16:9",
                    image_type_label,
                    image_id,
                    aspect_ratio,
                )
                return None

            if aspect_ratio < MIN_ARTWORK_ASPECT_RATIO:
                logger.debug(
                    "Skipping %s image_id=%s: aspect ratio %.3f is narrower than 3:2",
                    image_type_label,
                    image_id,
                    aspect_ratio,
                )
                return None

            # Aspect ratio is suitable (between 1.5 and 1.777)
            # Use screenshot_big_2x for artworks (widescreen, high quality)
            # This size exists for both artworks and screenshots
            backdrop_url = (
                f"https://images.igdb.com/igdb/image/upload/"
                f"t_screenshot_big_2x/{image_id}.jpg"
            )
            logger.debug(
                "Accepting %s image_id=%s: aspect ratio %.3f is suitable (16:9 or closer to 3:2)",
                image_type_label,
                image_id,
                aspect_ratio,
            )

        except Exception as exc:
            logger.debug(
                "Failed to check aspect ratio for %s image_id=%s: %s",
                image_type_label,
                image_id,
                exc,
            )
            # If we can't check aspect ratio, skip this image
            return None
        else:
            return backdrop_url


class CustomListItemManager(models.Manager):
    """Manager for custom list items."""

    def lock_custom_lists(self, custom_list_ids):
        """Serialize position changes for the supplied lists in stable order."""
        list_ids = sorted(
            {
                custom_list_id
                for custom_list_id in custom_list_ids
                if custom_list_id is not None
            },
        )
        if not list_ids:
            return

        # Every position-changing path locks the parent row before reading or
        # writing positions. Stable ordering also prevents bulk operations on
        # overlapping list sets from deadlocking each other.
        list(
            CustomList.objects.select_for_update()
            .filter(id__in=list_ids)
            .order_by("id")
            .values_list("id", flat=True),
        )

    def get_user_item_lists(self, user, item):
        """Return list membership for a single item for a user."""
        if item is None:
            return []

        return self.get_user_item_lists_map(user, [item.id]).get(item.id, [])

    def get_user_item_lists_map(self, user, item_ids):
        """Return a dictionary mapping item ids to their list memberships for a user."""
        if user is None:
            return {}

        item_ids = list(dict.fromkeys(item_id for item_id in item_ids if item_id is not None))
        if not item_ids:
            return {}

        from app.services.floppy_identity import linked_item_groups

        related = Item.objects.filter(pk__in=item_ids).filter(
            Q(floppy_identity__has_relationships=True)
            | Q(floppy_identity__shared_group_id__isnull=False),
        ).select_related("floppy_identity").only("floppy_identity")
        groups = linked_item_groups(related, user)
        candidate_ids = set(item_ids).union(*(groups.values()))
        list_items = (
            self.filter(item_id__in=candidate_ids)
            .filter(
                Q(custom_list__owner=user) | Q(custom_list__collaborators=user),
            )
            .order_by("item_id", "custom_list_id", "list_item_id")
            .values_list("item_id", "custom_list_id", "list_item_id", "custom_list__is_smart")
            .distinct()
        )

        memberships = {}
        for item_id, list_id, list_item_id, is_smart in list_items:
            memberships.setdefault(item_id, []).append((list_id, list_item_id, is_smart))
        results = {}
        for item_id in item_ids:
            by_list = {
                list_id: list_item_id
                for list_id, list_item_id, _is_smart in memberships.get(item_id, ())
            }
            for peer_id in sorted(set(groups.get(item_id, ())) - {item_id}):
                for list_id, list_item_id, is_smart in memberships.get(peer_id, ()):
                    if not is_smart:
                        by_list.setdefault(list_id, list_item_id)
            if by_list:
                results[item_id] = [
                    {"list_id": list_id, "list_item_id": by_list[list_id]}
                    for list_id in sorted(by_list)
                ]
        return results

    def get_next_list_item_id(self, custom_list_id):
        """Return the next sequential id for an item within a custom list."""
        current_max = (
            self.filter(custom_list_id=custom_list_id)
            .aggregate(max_id=Max("list_item_id"))
            .get("max_id")
        )
        return 0 if current_max is None else current_max + 1

    def bulk_create(self, objs, **kwargs):
        """Assign per-list sequential IDs before creating items in bulk."""
        # FORK: materialize first — fork callers (e.g. lists/imports/mdblist.py)
        # pass generators, which the id-assignment loop below would exhaust
        # before super().bulk_create() ever saw them.
        objs = list(objs)
        if not objs:
            return super().bulk_create(objs, **kwargs)

        pending_per_list = {}
        for obj in objs:
            if obj.list_item_id is not None:
                continue

            custom_list_id = obj.custom_list_id
            if custom_list_id not in pending_per_list:
                pending_per_list[custom_list_id] = []
            pending_per_list[custom_list_id].append(obj)

        with transaction.atomic():
            self.lock_custom_lists(obj.custom_list_id for obj in objs)
            if pending_per_list:
                for custom_list_id, group in pending_per_list.items():
                    base_id = self.get_next_list_item_id(custom_list_id)
                    for index, obj in enumerate(group):
                        obj.list_item_id = base_id + index

            return super().bulk_create(objs, **kwargs)

    def get_last_added_date(self, custom_list):
        """Return the last time an item was added to a specific list."""
        try:
            return self.filter(custom_list=custom_list).latest("date_added").date_added
        except self.model.DoesNotExist:
            return None


class CustomListItem(models.Model):
    """Model for items in custom lists."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    custom_list = models.ForeignKey(CustomList, on_delete=models.CASCADE)
    list_item_id = models.PositiveIntegerField(null=True, blank=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="The user who added this item to the list",
    )
    date_added = models.DateTimeField(auto_now_add=True)
    tier = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Id of the tier this item is placed in; blank means Unranked.",
    )
    rank = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Position of this item in an outside ranking, such as #81 of 100.",
    )

    objects = CustomListItemManager()

    class Meta:
        """Meta options for the model."""

        ordering = ["date_added"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "custom_list"],
                name="%(app_label)s_customlistitem_unique_item_list",
            ),
            models.UniqueConstraint(
                fields=["custom_list", "list_item_id"],
                name="%(app_label)s_customlistitem_unique_list_item_id",
            ),
        ]

    def __str__(self):
        """Return the name of the list item."""
        return self.item.title

    def save(self, *args, **kwargs):
        """Save the list item assigning a sequential list-scoped id on create."""
        with transaction.atomic():
            CustomListItem.objects.lock_custom_lists([self.custom_list_id])
            if self._state.adding and self.list_item_id is None:
                self.list_item_id = CustomListItem.objects.get_next_list_item_id(
                    self.custom_list_id,
                )

            return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Delete item and renumber following list items to close numbering gaps."""
        custom_list_id = self.custom_list_id

        with transaction.atomic():
            CustomListItem.objects.lock_custom_lists([custom_list_id])
            # The instance may have been loaded before another transaction
            # renumbered this list. Refresh the position only after acquiring
            # the list lock so gap-closing never uses a stale snapshot.
            removed_list_item_id = (
                CustomListItem.objects.filter(pk=self.pk)
                .values_list("list_item_id", flat=True)
                .first()
            )
            result = super().delete(*args, **kwargs)

            if removed_list_item_id is not None:
                following_items = CustomListItem.objects.filter(
                    custom_list_id=custom_list_id,
                    list_item_id__gt=removed_list_item_id,
                )
                max_list_item_id = following_items.aggregate(
                    max_id=Max("list_item_id"),
                )["max_id"]
                if max_list_item_id is not None:
                    # Move rows out of the occupied range before closing the gap.
                    # This keeps the immediate unique constraint valid on every
                    # supported database, including PostgreSQL and SQLite.
                    shift = max_list_item_id + 1
                    following_items.update(list_item_id=F("list_item_id") + shift)
                    following_items.update(
                        list_item_id=F("list_item_id") - (shift + 1),
                    )

        return result


class AmbiguousLinkedListItems(CustomListItem.MultipleObjectsReturned):
    """Several linked list entries match the requested media address."""


class CustomListPerson(models.Model):
    """A cast or crew member saved on a custom list, beside its media items."""

    custom_list = models.ForeignKey(
        CustomList,
        on_delete=models.CASCADE,
        related_name="list_people",
    )
    person = models.ForeignKey(
        "app.Person",
        on_delete=models.CASCADE,
        related_name="list_memberships",
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    date_added = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["date_added", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["custom_list", "person"],
                name="%(app_label)s_customlistperson_unique_person_list",
            ),
        ]

    def __str__(self):
        """Return the person's name."""
        return self.person.name


class ListRecommendation(models.Model):
    """Model for item recommendations to custom lists."""

    custom_list = models.ForeignKey(
        CustomList,
        on_delete=models.CASCADE,
        related_name="recommendations",
    )
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    recommended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="The user who recommended this item (null if anonymous)",
    )
    anonymous_name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Display name for anonymous recommenders",
    )
    note = models.TextField(
        blank=True,
        default="",
        help_text="Optional note from the recommender explaining their recommendation",
    )
    date_recommended = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["-date_recommended"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "custom_list"],
                name="%(app_label)s_listrecommendation_unique_item_list",
            ),
        ]

    def __str__(self):
        """Return a string representation of the recommendation."""
        return f"{self.item.title} recommended for {self.custom_list.name}"

    @property
    def recommender_display_name(self):
        """Return the display name of the recommender."""
        if self.recommended_by:
            return self.recommended_by.username
        return self.anonymous_name or "Anonymous"


class ListActivityType(models.TextChoices):
    """Choices for list activity types."""

    ITEM_ADDED = "item_added", "Item Added"
    ITEM_REMOVED = "item_removed", "Item Removed"
    RECOMMENDATION_APPROVED = "recommendation_approved", "Recommendation Approved"
    RECOMMENDATION_DENIED = "recommendation_denied", "Recommendation Denied"
    LIST_CREATED = "list_created", "List Created"
    LIST_EDITED = "list_edited", "List Edited"
    COLLABORATOR_ADDED = "collaborator_added", "Collaborator Added"
    COLLABORATOR_REMOVED = "collaborator_removed", "Collaborator Removed"


class ListActivity(models.Model):
    """Model for tracking list activity history."""

    custom_list = models.ForeignKey(
        CustomList,
        on_delete=models.CASCADE,
        related_name="activities",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="The user who performed this action",
    )
    activity_type = models.CharField(
        max_length=30,
        choices=ListActivityType.choices,
    )
    item = models.ForeignKey(
        Item,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="The item involved in this activity (if applicable)",
    )
    details = models.TextField(
        blank=True,
        default="",
        help_text="Additional details about the activity",
    )
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["-timestamp"]
        verbose_name_plural = "List activities"

    def __str__(self):
        """Return a string representation of the activity."""
        return f"{self.get_activity_type_display()} - {self.custom_list.name}"

    @property
    def description(self):
        """Return a human-readable description of the activity."""
        user_name = self.user.username if self.user else "Someone"
        item_title = self.item.title if self.item else "an item"

        descriptions = {
            ListActivityType.ITEM_ADDED: f"{user_name} added {item_title}",
            ListActivityType.ITEM_REMOVED: f"{user_name} removed {item_title}",
            ListActivityType.RECOMMENDATION_APPROVED: f"{user_name} approved {item_title}",
            ListActivityType.RECOMMENDATION_DENIED: f"{user_name} denied {item_title}",
            ListActivityType.LIST_CREATED: f"{user_name} created the list",
            ListActivityType.LIST_EDITED: f"{user_name} edited the list",
            ListActivityType.COLLABORATOR_ADDED: f"{user_name} added a collaborator",
            ListActivityType.COLLABORATOR_REMOVED: f"{user_name} removed a collaborator",
        }
        base_desc = descriptions.get(self.activity_type, "Unknown activity")
        if self.details:
            return f"{base_desc}: {self.details}"
        return base_desc
