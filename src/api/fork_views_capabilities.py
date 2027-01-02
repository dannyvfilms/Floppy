# FORK: /api/v1/capabilities/ — a small, machine-readable manifest of what this
# instance supports. It answers "what can I write and import?" from the same
# definitions the endpoints enforce, instead of clients guessing from HTML,
# release numbers or failed mutations. URL wiring is in fork_urls.py.
from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import views as drf_views
from rest_framework.response import Response

from api import fork_views_sync_batch, helpers
from api.contract_serializers import CapabilitiesResponseSerializer
from api.fork_views_integrations import (
    _FILE_IMPORTS,
    _TOKEN_IMPORTS,
    _USERNAME_IMPORTS,
)
from api.schema_contract import CONTRACT_VERSION, VERIFIED_OPERATIONS
from api.scopes import SCOPE_DESCRIPTIONS
from app.models import MediaTypes, MoviePlay, PodcastPlay, VideoPlay
from integrations.imports.helpers import TRAKT_EXPORT_MODES

# Bump when the manifest itself changes shape, independently of the API contract.
MANIFEST_REVISION = 2

# Every importer handles these; the shared import runner scopes "watchlist" to
# planned rows when the importer does not read it itself.
BASE_IMPORT_MODES = ("new", "overwrite", "watchlist")

# Services whose import source is in the runner's COLLECTION_SOURCES set, so
# "update_collection" actually does collection work instead of being skipped.
COLLECTION_IMPORT_SERVICES = frozenset({"trakt-collection"})

# Media types whose exact-history entry is a play row rather than the tracker.
PLAY_MODELS = {
    MediaTypes.MOVIE.value: MoviePlay,
    MediaTypes.PODCAST.value: PodcastPlay,
    MediaTypes.VIDEO.value: VideoPlay,
}


def _writable_fields(media_type, record_model):
    """Return accepted update fields the concrete record can actually store."""
    accepted = helpers.MEDIA_MODIFIABLE_FIELDS.get(media_type, frozenset())
    return sorted(field for field in accepted if hasattr(record_model, field))


def _media_type_capabilities():
    """Describe writable fields per media type and, separately, per play row."""
    capabilities = {}
    for media_type in sorted(helpers.MEDIA_MODIFIABLE_FIELDS):
        record_model = helpers.MEDIA_TYPE_COMPLETE_MODEL_MAP.get(media_type)
        if record_model is None:
            continue
        entry = {
            "sources": list(helpers.VALID_SOURCES.get(media_type, ())),
            "writable_fields": _writable_fields(media_type, record_model),
        }
        play_model = PLAY_MODELS.get(media_type)
        if play_model is not None:
            entry["play_writable_fields"] = _writable_fields(
                media_type, play_model
            )
        capabilities[media_type] = entry
    return capabilities


def _import_modes(service):
    """Return the modes this service really executes, not every enum value."""
    if service == "trakt-export":
        return list(TRAKT_EXPORT_MODES)
    modes = list(BASE_IMPORT_MODES)
    if service in COLLECTION_IMPORT_SERVICES:
        modes.append("update_collection")
    return modes


def _import_capabilities():
    """Build import discovery from the dispatch maps the endpoint uses."""
    services = []
    for transport, mapping in (
        ("username", _USERNAME_IMPORTS),
        ("token", _TOKEN_IMPORTS),
        ("file", _FILE_IMPORTS),
    ):
        for service, (_task_export, credential) in sorted(mapping.items()):
            services.append(
                {
                    "service": service,
                    "transport": transport,
                    "credential": credential,
                    "modes": _import_modes(service),
                }
            )
    return {"services": services}


def build_capabilities():
    """Return the manifest without touching the database or a provider."""
    return {
        "application": {
            "version": settings.VERSION,
            "debug": bool(settings.DEBUG),
        },
        "api": {
            "version": CONTRACT_VERSION,
            "manifest_revision": MANIFEST_REVISION,
            "contract_url": "/api/openapi.yaml",
            "documentation_url": "/api/docs/",
            "operations": sorted(
                f"{method} {path}" for path, method in VERIFIED_OPERATIONS
            ),
        },
        "authentication": {
            "required": True,
            "any_scope": True,
            "schemes": ["bearer", "api_key", "session"],
            "note": (
                "Capabilities describe what the server supports, not what the "
                "caller may do. Each endpoint still enforces its scopes, "
                "account state and item ownership."
            ),
        },
        "scopes": dict(sorted(SCOPE_DESCRIPTIONS.items())),
        "media_types": _media_type_capabilities(),
        "batch": {
            "max_items": fork_views_sync_batch.max_items(),
            "routes": {
                "add_plays": "/api/v1/plays/batch/",
                "remove_plays": "/api/v1/plays/batch/remove/",
                "list_plays": "/api/v1/plays/",
                "collection": "/api/v1/collection/batch/",
                "ratings": "/api/v1/ratings/batch/",
                "list_items": "/api/v1/lists/{list_id}/items/batch/",
            },
        },
        "imports": _import_capabilities(),
    }


# /api/v1/capabilities/
class CapabilitiesView(drf_views.APIView):
    """Describe the API version, supported writes and import modes."""

    @extend_schema(
        operation_id="getCapabilities",
        responses={200: CapabilitiesResponseSerializer},
    )
    def get(self, request):
        """Return the capability manifest for any authenticated credential."""
        return Response(build_capabilities())
