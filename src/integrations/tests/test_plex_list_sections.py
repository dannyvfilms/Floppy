from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import CollectionEntry, Item, MediaTypes, Sources
from integrations import plex
from integrations.models import PlexAccount


class ListSectionsTimeBudgetTests(TestCase):
    """list_sections() must bound total time spent probing connections."""

    def _server(self, name, connection_uris):
        return {
            "name": name,
            "machine_identifier": name,
            "access_token": "token",
            "connections": [{"uri": uri} for uri in connection_uris],
        }

    @patch("integrations.plex._fetch_sections_from_connection")
    @patch("integrations.plex.list_resources")
    def test_all_connections_tried_within_budget(
        self,
        mock_list_resources,
        mock_fetch,
    ):
        mock_list_resources.return_value = [
            self._server("server-1", ["https://a.example"]),
        ]
        mock_fetch.return_value = [{"id": "1", "title": "Movies"}]

        sections = plex.list_sections("token")

        self.assertEqual(sections, [{"id": "1", "title": "Movies"}])
        mock_fetch.assert_called_once()

    @patch("integrations.plex.time.monotonic")
    @patch("integrations.plex._fetch_sections_from_connection")
    @patch("integrations.plex.list_resources")
    def test_stops_early_once_time_budget_is_exceeded(
        self,
        mock_list_resources,
        mock_fetch,
        mock_monotonic,
    ):
        mock_list_resources.return_value = [
            self._server("server-1", ["https://a.example"]),
            self._server("server-2", ["https://b.example"]),
        ]
        mock_fetch.side_effect = plex.PlexClientError("unreachable")
        # deadline computed once, the first server's check and wait are in
        # budget, then the second server's check reports it is spent.
        mock_monotonic.side_effect = [0, 0, 0, 999]

        sections = plex.list_sections("token")

        self.assertEqual(sections, [])
        mock_fetch.assert_called_once()

LOCAL = {"uri": "https://192-168-1-2.hash.plex.direct:32400", "local": "1"}
REMOTE = {"uri": "https://203-0-113-5.hash.plex.direct:32400", "local": "0"}
RELAY = {
    "uri": "https://198-51-100-7.hash.plex.direct:8443",
    "local": "0",
    "relay": "1",
}


def _server(connections):
    return {
        "name": "Home",
        "machine_identifier": "home",
        "access_token": "token",
        "connections": connections,
    }


def _fetch_from(*reachable):
    def fetch(connection, server, token):
        if connection["uri"] not in reachable:
            msg = "unreachable"
            raise plex.PlexClientError(msg)
        return [
            {
                "id": "1",
                "machine_identifier": server["machine_identifier"],
                "uri": connection["uri"],
            },
        ]

    return fetch


@patch("integrations.plex.list_resources", return_value=[])
@patch("integrations.plex._fetch_sections_from_connection")
class ConnectionPreferenceTests(TestCase):
    """The most direct connection that answers is the one kept (#2609)."""

    def _listed_uri(self, mock_fetch, mock_resources, *reachable):
        mock_resources.return_value = [_server([RELAY, REMOTE, LOCAL])]
        mock_fetch.side_effect = _fetch_from(*reachable)
        return [section["uri"] for section in plex.list_sections("token")]

    def test_local_wins_when_everything_answers(self, mock_fetch, mock_resources):
        uris = self._listed_uri(
            mock_fetch,
            mock_resources,
            LOCAL["uri"],
            REMOTE["uri"],
            RELAY["uri"],
        )
        self.assertEqual(uris, [LOCAL["uri"]])

    def test_remote_before_relay(self, mock_fetch, mock_resources):
        uris = self._listed_uri(
            mock_fetch,
            mock_resources,
            REMOTE["uri"],
            RELAY["uri"],
        )
        self.assertEqual(uris, [REMOTE["uri"]])

    def test_relay_when_nothing_else_answers(self, mock_fetch, mock_resources):
        uris = self._listed_uri(mock_fetch, mock_resources, RELAY["uri"])
        self.assertEqual(uris, [RELAY["uri"]])


class UseDirectConnectionsTests(TestCase):
    """An account stored on a relay address moves off it."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="plex")
        self.account = PlexAccount.objects.create(
            user=self.user,
            plex_token="token",
            plex_username="plex",
            sections=[
                {"id": "1", "machine_identifier": "home", "uri": RELAY["uri"]},
            ],
        )
        item = Item.objects.create(
            media_id="1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Movie",
            image="https://example.com/i.jpg",
        )
        self.entry = CollectionEntry.objects.create(
            user=self.user,
            item=item,
            plex_rating_key="10",
            plex_uri=RELAY["uri"],
        )
        self.resources = [_server([RELAY, LOCAL])]

    def _run(self, *reachable):
        with (
            patch(
                "integrations.plex.list_resources",
                return_value=self.resources,
            ),
            patch(
                "integrations.plex._fetch_sections_from_connection",
                side_effect=_fetch_from(*reachable),
            ),
        ):
            sections = plex.use_direct_connections(self.account, self.resources)
        self.account.refresh_from_db()
        self.entry.refresh_from_db()
        return sections

    def test_moves_sections_and_cached_copies_to_local(self):
        sections = self._run(LOCAL["uri"], RELAY["uri"])

        self.assertEqual(sections[0]["uri"], LOCAL["uri"])
        self.assertEqual(self.account.sections[0]["uri"], LOCAL["uri"])
        self.assertEqual(self.entry.plex_uri, LOCAL["uri"])

    def test_stays_on_relay_when_local_is_unreachable(self):
        self._run(RELAY["uri"])

        self.assertEqual(self.account.sections[0]["uri"], RELAY["uri"])
        self.assertEqual(self.entry.plex_uri, RELAY["uri"])

    def test_keeps_cache_when_no_server_answers(self):
        self._run()

        self.assertEqual(self.account.sections[0]["uri"], RELAY["uri"])

    def test_does_not_probe_when_already_direct(self):
        self.account.sections[0]["uri"] = LOCAL["uri"]

        with patch("integrations.plex.list_sections") as mock_list:
            plex.use_direct_connections(self.account, self.resources)

        mock_list.assert_not_called()
