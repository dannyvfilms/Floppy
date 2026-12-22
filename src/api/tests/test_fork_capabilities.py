# FORK: capability manifest contract (#1894). The manifest must describe what
# the endpoints actually accept, not a separate hand-maintained inventory.
from django.conf import settings

from api import helpers
from api.fork_views_integrations import (
    _FILE_IMPORTS,
    _TOKEN_IMPORTS,
    _USERNAME_IMPORTS,
)
from api.schema_contract import CONTRACT_VERSION, VERIFIED_OPERATIONS
from app.models import MediaTypes, MoviePlay
from integrations.imports.helpers import TRAKT_EXPORT_MODES
from integrations.models import IntegrationToken
from integrations.tasks._media_imports import COLLECTION_SOURCES

from .base import FloppyApiTestCase


class CapabilitiesTests(FloppyApiTestCase):
    """GET /api/v1/capabilities/ discovery contract."""

    def _manifest(self, headers=None):
        response = self.call_api(
            "get",
            "api_capabilities",
            headers=headers or self.auth_headers,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_requires_authentication(self):
        """Anonymous and invalid credentials are refused explicitly."""
        anonymous = self.call_api("get", "api_capabilities")
        self.assertEqual(anonymous.status_code, 403)

        invalid = self.call_api(
            "get",
            "api_capabilities",
            headers=self.invalid_auth_headers,
        )
        self.assertEqual(invalid.status_code, 403)

    def test_any_scope_token_reads_the_manifest(self):
        """A narrow token can discover capabilities without wider access."""
        _token, raw = IntegrationToken.generate(
            user=self.user1,
            name="progress only",
            scopes=["progress:read"],
        )
        data = self._manifest(headers={"HTTP_X_API_KEY": raw})
        self.assertTrue(data["authentication"]["any_scope"])

    def test_two_users_see_the_same_server_manifest(self):
        """The manifest carries no user-specific data."""
        self.assertEqual(self._manifest(), self._manifest(self.auth_headers2))

    def test_versions_are_reported_separately(self):
        """Application release, API contract and manifest revision are distinct."""
        data = self._manifest()

        self.assertEqual(data["application"]["version"], settings.VERSION)
        self.assertEqual(data["api"]["version"], CONTRACT_VERSION)
        self.assertIsInstance(data["api"]["manifest_revision"], int)
        self.assertGreaterEqual(data["api"]["manifest_revision"], 1)

    def test_operations_match_the_reviewed_contract(self):
        """Supported operations come from the reviewed contract set."""
        data = self._manifest()

        expected = sorted(
            f"{method} {path}" for path, method in VERIFIED_OPERATIONS
        )
        self.assertEqual(data["api"]["operations"], expected)
        self.assertIn("GET /api/v1/info/", data["api"]["operations"])

    def test_writable_fields_match_validators_and_concrete_records(self):
        """Every advertised field is accepted and stored by the named record."""
        data = self._manifest()

        for media_type, entry in data["media_types"].items():
            accepted = helpers.MEDIA_MODIFIABLE_FIELDS[media_type]
            model = helpers.MEDIA_TYPE_COMPLETE_MODEL_MAP[media_type]
            with self.subTest(media_type=media_type, record="tracker"):
                self.assertEqual(
                    entry["writable_fields"],
                    sorted(field for field in accepted if hasattr(model, field)),
                )
                self.assertTrue(set(entry["writable_fields"]) <= accepted)

    def test_movie_play_fields_are_row_specific(self):
        """A play omits fields only its parent tracker stores."""
        data = self._manifest()
        movie = data["media_types"][MediaTypes.MOVIE.value]

        self.assertEqual(
            movie["play_writable_fields"],
            sorted(
                field
                for field in helpers.MEDIA_MODIFIABLE_FIELDS[MediaTypes.MOVIE.value]
                if hasattr(MoviePlay, field)
            ),
        )
        self.assertIn("score", movie["writable_fields"])
        self.assertIn("notes", movie["writable_fields"])
        self.assertNotIn("score", movie["play_writable_fields"])
        self.assertNotIn("notes", movie["play_writable_fields"])

    def test_import_services_and_modes_match_dispatch(self):
        """Import discovery is built from the dispatch maps, not a new list."""
        data = self._manifest()
        services = {
            entry["service"]: entry for entry in data["imports"]["services"]
        }

        expected_transports = {}
        for transport, mapping in (
            ("username", _USERNAME_IMPORTS),
            ("token", _TOKEN_IMPORTS),
            ("file", _FILE_IMPORTS),
        ):
            expected_transports.update(dict.fromkeys(mapping, transport))
        self.assertEqual(
            {service: entry["transport"] for service, entry in services.items()},
            expected_transports,
        )

        self.assertEqual(
            services["trakt-export"]["modes"], list(TRAKT_EXPORT_MODES)
        )
        self.assertIn("trakt_collection", COLLECTION_SOURCES)
        self.assertIn(
            "update_collection", services["trakt-collection"]["modes"]
        )
        for service, entry in services.items():
            self.assertIn("new", entry["modes"])
            self.assertIn("overwrite", entry["modes"])
            if service != "trakt-export":
                self.assertIn("watchlist", entry["modes"])

    def test_advertised_trakt_modes_match_actual_rejection(self):
        """A refused selective mode fails before any import is queued."""
        response = self.call_api(
            "post",
            "api_import_dispatch",
            args=("trakt-export",),
            payload={"mode": "watchlist"},
            headers=self.auth_headers,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("new", response.json()["detail"])

    def test_manifest_does_not_leak_credentials(self):
        """Service discovery keeps identifiers and labels, never secrets."""
        response = self.call_api(
            "get",
            "api_capabilities",
            headers=self.auth_headers,
        )
        text = response.content.decode()
        self.assertNotIn(self.user1.token, text)
        if settings.SECRET_KEY:
            self.assertNotIn(settings.SECRET_KEY, text)

        for entry in response.json()["imports"]["services"]:
            self.assertEqual(
                set(entry),
                {"service", "transport", "credential", "modes"},
            )
