from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.urls import reverse

from api.tests.base import FloppyApiTestCase
from app import reconcile_state
from app.models import Anime, Episode, Item, Movie, MoviePlay, PlaybackProgress
from app.services.floppy_identity import identity_for_item
from app.tasks_watch_state import REPAIR_KEY, REPAIR_VERSION
from integrations.models import IntegrationToken, OutboundStateDelivery
from lists.models import CustomList, CustomListItem


class FloppyIdentityApiTests(FloppyApiTestCase):
    def setUp(self):
        super().setUp()
        self.left, self.right = [
            identity_for_item(item) for item in self.items_by_type["movie"][:2]
        ]

    def route(self, identity, action=""):
        return (
            reverse("api_floppy_identity", args=[identity.kind, identity.pk]) + action
        )

    def relation(
        self,
        first,
        second,
        *,
        family="title",
        scope="personal",
        operation="link",
        headers=None,
    ):
        return self.client.post(
            self.route(first, operation + "/"),
            {"target": str(second.pk), "scope": scope, "relationship": family},
            format="json",
            **(headers or self.auth_headers),
        )

    def watch(self, identity, data=None, headers=None):
        return self.client.post(
            self.route(identity, "watch/"),
            data or {},
            format="json",
            **(headers or self.auth_headers),
        )

    def test_published_stored_titles_open_without_querying_a_different_provider(self):
        self._metadata_patcher.stop()
        self.client.force_login(self.user1)
        for source, media_type, kind in (
            ("imdb", "movie", "movie"),
            ("imdb", "tv", "show"),
            ("tvdb", "movie", "movie"),
        ):
            with self.subTest(source=source, kind=kind):
                item = Item.objects.create(
                    source=source,
                    media_type=media_type,
                    media_id="tt0773501" if source == "imdb" else "773501",
                    title=f"Stored {source} {kind}",
                )
                identity = identity_for_item(item)
                keyed = reverse(
                    "api_media_detail_page", args=[media_type, source, item.media_id]
                )
                self.assertEqual(self.client.get(keyed).status_code, 400)
                with (
                    patch(
                        "app.providers.tmdb.movie",
                        return_value={"title": "Wrong catalog"},
                    ) as movie,
                    patch(
                        "app.providers.tvdb.tv", return_value={"title": "Wrong catalog"}
                    ) as show,
                ):
                    response = self.client.get(self.route(identity))
                    self.assertEqual(response.status_code, 200, response.content[:800])
                    self.assertEqual(response.data["title"], item.title)
                    self.assertEqual(response.data["floppy_kind"], kind)
                    self.assertEqual(response.data["floppy_id"], str(identity.pk))
                    self.assertFalse(response.data["capabilities"]["can_track"])
                    web = reverse("floppy_identity_detail", args=[kind, identity.pk])
                    self.assertContains(self.client.get(web), item.title)
                    movie.assert_not_called()
                    show.assert_not_called()

    def test_private_stored_title_only_opens_for_its_owner(self):
        self._metadata_patcher.stop()
        item = Item.objects.create(
            source="plex",
            media_type="movie",
            media_id="local-773501",
            title="Private movie",
        )
        Movie.objects.bulk_create(
            [Movie(item=item, user=self.user1, status="Planning")]
        )
        url = self.route(identity_for_item(item))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(url, **self.auth_headers2).status_code, 404)
        response = self.client.get(url, **self.auth_headers)
        self.assertEqual(response.status_code, 200, response.content[:800])
        self.assertEqual(response.data["title"], item.title)
        self.assertFalse(response.data["capabilities"]["can_update"])

    def test_grouped_anime_show_season_and_episode_open_in_the_anime_library(self):
        self._metadata_patcher.stop()
        for source in ("tmdb", "tvdb"):
            with self.subTest(source=source):
                catalog = {"source": source, "media_id": "773502"}
                show = Item.objects.create(
                    **catalog,
                    media_type="tv",
                    library_media_type="anime",
                    title="Grouped show",
                )
                empty = self.client.get(
                    self.route(identity_for_item(show)), **self.auth_headers
                )
                self.assertEqual(empty.status_code, 200, empty.content[:800])
                self.assertEqual(empty.data["children"]["seasons"], [])
                self.assertTrue(empty.data["children"].get("grouped_anime"))
                summary = self.client.get(
                    self.route(identity_for_item(show)),
                    {"youtube_watch": "only"},
                    **self.auth_headers,
                )
                self.assertEqual(summary.status_code, 200, summary.content[:800])
                self.assertEqual(summary.data["media_type"], "anime")
                season = Item.objects.create(
                    **catalog,
                    media_type="season",
                    library_media_type="anime",
                    season_number=1,
                    title="Anime season",
                )
                episode = Item.objects.create(
                    **catalog,
                    media_type="episode",
                    library_media_type="anime",
                    season_number=1,
                    episode_number=1,
                    title="Anime episode",
                )
                Item.objects.create(
                    **catalog, media_type="season", season_number=9, title="TV season"
                )
                with patch("app.providers.services.session.get") as outbound:
                    response = self.client.get(
                        self.route(identity_for_item(show)), **self.auth_headers
                    )
                    self.assertEqual(response.status_code, 200, response.content[:800])
                    body = response.json()
                    self.assertEqual(
                        (body["media_type"], body["identity"]["media_type"]),
                        ("anime", "anime"),
                    )
                    for section, item in (("seasons", season), ("episodes", episode)):
                        (child,) = body["children"][section]
                        child_id = child["identity"]
                        self.assertEqual(child_id["mediaType"], "anime")
                        self.assertEqual(
                            child_id["floppy_id"], str(item.floppy_identity.pk)
                        )
                        url = reverse(
                            "api_floppy_identity",
                            args=[child_id["floppy_kind"], child_id["floppy_id"]],
                        )
                        response = self.client.get(url, **self.auth_headers)
                        self.assertEqual(
                            response.status_code, 200, response.content[:800]
                        )
                        body = response.json()
                        self.assertEqual(
                            body["identity"]["media_type"], item.media_type
                        )
                        self.assertEqual(body["identity"]["parent_media_type"], "anime")
                    outbound.assert_not_called()

    def test_read_and_write_scopes_are_independent_of_catalog_permission(self):
        _, token = IntegrationToken.generate(
            user=self.user1, name="reader", scopes=["watchlist:read"]
        )
        read = {"HTTP_X_API_KEY": token}
        response = self.client.get(self.route(self.left), **read)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(any(response.data["identity_actions"].values()))
        self.assertIsNone(response.data["watch_operation_id"])
        self.assertEqual(self.watch(self.left, headers=read).status_code, 403)
        self.assertEqual(
            self.relation(self.left, self.right, headers=read).status_code, 403
        )
        _, token = IntegrationToken.generate(
            user=self.user2, name="catalog", scopes=["metadata:write"]
        )
        headers = {"HTTP_X_API_KEY": token}
        self.assertEqual(
            self.client.get(self.route(self.left), **headers).status_code, 403
        )
        self.assertEqual(
            self.relation(
                self.left, self.right, scope="shared", headers=headers
            ).status_code,
            403,
        )
        self.assertEqual(
            self.relation(self.left, self.right, headers=headers).status_code, 403
        )
        self.user2.user_permissions.add(
            Permission.objects.get(codename="manage_floppy_catalog")
        )
        self.assertTrue(
            self.relation(self.left, self.right, scope="shared", headers=headers).data[
                "changed"
            ]
        )
        self.assertFalse(
            self.relation(self.left, self.right, scope="shared", headers=headers).data[
                "changed"
            ]
        )
        public = self.client.get(self.route(self.left)).data
        self.assertFalse(any(public["identity_actions"].values()))
        self.assertNotIn("watches", public)

    def test_public_list_grants_only_its_exact_private_item_and_public_tombstone_stays_archived(
        self,
    ):
        private = Item.objects.create(
            source="manual",
            media_type="movie",
            media_id="local-12",
            title="Private movie",
        )
        private_id = identity_for_item(private)
        legacy = reverse(
            "api_media_detail_page", args=["movie", "manual", private.media_id]
        )
        self.assertEqual(self.client.get(legacy).status_code, 404)
        self.assertEqual(self.client.get(legacy, **self.auth_headers2).status_code, 404)
        self.assertEqual(self.client.get(self.route(private_id)).status_code, 404)
        lst = CustomList.objects.create(
            owner=self.user1, name="Shared selection", visibility="public"
        )
        CustomListItem.objects.create(custom_list=lst, item=private)
        self.assertEqual(self.client.get(legacy).status_code, 404)
        self.assertEqual(
            self.client.get(legacy, {"public_list": lst.public_reference}).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(legacy, {"public_list": "missing"}).status_code, 404
        )
        self.assertEqual(self.client.get(legacy, **self.auth_headers).status_code, 200)

        granted = self.client.get(
            self.route(private_id), {"public_list": lst.public_reference}
        )
        self.assertEqual(granted.status_code, 200, granted.data)
        self.assertFalse(any(granted.data["identity_actions"].values()))
        public = identity_for_item(
            Item.objects.create(
                source="tmdb",
                media_type="movie",
                media_id="87881",
                title="Original public title",
            )
        )
        self.user1.user_permissions.add(
            Permission.objects.get(codename="manage_floppy_catalog")
        )
        self.assertEqual(
            self.relation(public, private_id, scope="shared").status_code, 403
        )
        public.item.delete()
        archived = self.client.get(self.route(public))
        self.assertEqual(archived.status_code, 200, archived.data)
        self.assertFalse(archived.data["source_available"])
        self.assertEqual(archived.data["title"], "Original public title")
        self.assertNotIn(private.title, str(archived.data))

    def test_archived_watch_address_retains_only_the_viewers_original_play(self):
        anchor = identity_for_item(
            Item.objects.create(
                source="tmdb",
                media_type="movie",
                media_id="archived-80",
                title="Archived",
            )
        )
        play = MoviePlay.objects.create(
            movie=self.movie_medias[0],
            end_date=self.movie_medias[0].end_date,
            addressed_identity=anchor,
            selected_edition=self.left,
        )
        anchor.item.delete()
        self.assertNotIn("watches", self.client.get(self.route(anchor)).data)
        other = self.client.get(self.route(anchor), **self.auth_headers2)
        self.assertEqual(other.data["watch_count"], 0)
        mine = self.client.get(self.route(anchor), **self.auth_headers)
        self.assertFalse(mine.data["source_available"])
        self.assertEqual(mine.data["title"], "Archived")
        self.assertEqual([row["play_id"] for row in mine.data["watches"]], [play.pk])
        self.assertEqual(mine.data["watches"][0]["addressed_identity"], anchor.pk)

    def test_manual_edition_choice_replays_across_split_and_only_its_owner_edits_the_play(
        self,
    ):
        self.assertEqual(
            self.relation(self.left, self.right, family="edition").status_code, 200
        )
        before = MoviePlay.objects.count()
        ambiguous = self.watch(self.left)
        self.assertEqual(
            (ambiguous.status_code, ambiguous.data["code"]), (409, "edition_required")
        )
        self.assertEqual(before, MoviePlay.objects.count())
        data = {
            "edition": str(self.right.pk),
            "operation_id": str(uuid4()),
            "played_at": "2024-02-12",
        }
        response = self.watch(self.left, data)
        self.assertEqual(response.status_code, 201, response.data)
        play = MoviePlay.objects.get(pk=response.data["play_id"])
        self.assertEqual(
            (play.movie.item_id, play.movie.user_id, play.addressed_identity_id),
            (self.right.item_id, self.user1.pk, self.left.pk),
        )
        self.assertEqual(
            self.relation(
                self.left, self.right, family="edition", operation="unlink"
            ).status_code,
            200,
        )
        self.assertFalse(self.watch(self.left, data).data["created"])
        url = response.data["play_url"]
        self.assertEqual(self.client.delete(url, **self.auth_headers2).status_code, 404)
        self.assertEqual(
            self.client.patch(
                url, {"played_at": "2024-02-14"}, format="json", **self.auth_headers
            ).status_code,
            200,
        )
        views = self.client.get(self.route(self.left), **self.auth_headers).data
        self.assertIn(play.pk, [watch["play_id"] for watch in views["watches"]])
        self.assertEqual(self.client.delete(url, **self.auth_headers).status_code, 204)
        self.assertFalse(MoviePlay.objects.filter(pk=play.pk).exists())

    def test_correction_of_movie_tracker_keeps_explicit_edition_and_original_replay(
        self,
    ):
        from integrations.match_corrections import (
            apply_match_correction,
            preview_match_correction,
        )

        self.assertEqual(
            self.relation(self.left, self.right, family="edition").status_code, 200
        )
        third = identity_for_item(
            Item.objects.create(
                source="tmdb", media_type="movie", media_id="909081", title="New match"
            )
        )
        data = {"edition": str(self.right.pk), "operation_id": str(uuid4())}
        created = self.watch(self.left, data)
        self.assertEqual(created.status_code, 201, created.data)
        preview = preview_match_correction(self.user1, self.right.item, third.item)
        apply_match_correction(
            self.user1, self.right.item_id, third.item_id, preview["token"]
        )
        actual = MoviePlay.objects.get(pk=created.data["play_id"])
        self.assertEqual(
            (
                actual.movie.item_id,
                actual.addressed_identity_id,
                actual.selected_edition_id,
            ),
            (third.item_id, self.left.pk, self.right.pk),
        )
        replay = self.watch(self.left, data)
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data["play_id"], created.data["play_id"])

    def test_episode_watch_count_and_last_date_match_on_both_detail_routes(self):
        first, second = self.items_by_type["episode"][:2]
        anchor, other = identity_for_item(first), identity_for_item(second)
        self.assertEqual(self.relation(anchor, other).status_code, 200)
        expected = datetime(2024, 1, 3, tzinfo=UTC)
        Episode.objects.filter(item=second).update(end_date=expected)
        Episode.objects.bulk_create(
            [
                Episode(
                    item=first,
                    related_season=self.season_medias[0],
                    status="Dropped",
                    dropped=True,
                    end_date=datetime(2024, 2, 1, tzinfo=UTC),
                ),
            ]
        )
        physical = reverse(
            "api_media_detail_page", args=["tv", first.source, first.media_id]
        )
        for url, params in (
            (self.route(anchor), {}),
            (
                physical,
                {"detail_type": "episode", "season_number": 1, "episode_number": 1},
            ),
        ):
            response = self.client.get(url, params, **self.auth_headers)
            self.assertEqual(response.status_code, 200, response.content[:500])
            self.assertEqual(response.data["watch_count"], 2)
            self.assertTrue(
                str(response.data["activity_subtitle"]["date_end"]).startswith(
                    "2024-01-03"
                )
            )
        self.assertEqual(
            self.client.get(self.route(anchor), **self.auth_headers2).data[
                "watch_count"
            ],
            0,
        )

    def test_episode_activity_calendar_uses_the_addresses_current_group_and_owner(self):
        first, second = self.items_by_type["episode"][:2]
        anchor, other = identity_for_item(first), identity_for_item(second)
        self.assertEqual(self.relation(anchor, other).status_code, 200)
        one = Episode.objects.get(item=first, related_season__user=self.user1)
        two = Episode.objects.get(item=second, related_season__user=self.user1)
        for day, play in [(1, one), (3, two)]:
            Episode.objects.filter(pk=play.pk).update(
                end_date=datetime(2026, 1, day, 15, tzinfo=UTC),
                notes=f"day {day}",
            )
        three = Episode.objects.bulk_create(
            [
                Episode(
                    item=first,
                    related_season=one.related_season,
                    status="Completed",
                    notes="day 2",
                    end_date=datetime(2026, 1, 2, 15, tzinfo=UTC),
                )
            ]
        )[0]
        api = reverse("api_history_sessions")
        typed = {"floppy_id": str(anchor.pk), "floppy_kind": "episode"}
        legacy = {
            "source": first.source,
            "media_type": "tv",
            "media_id": first.media_id,
            "season_number": first.season_number,
            "episode_number": first.episode_number,
        }

        def check(response, dates):
            self.assertEqual(response.status_code, 200, response.content[:300])
            self.assertEqual(
                [row["date"] for row in response.json()["sessions"]], dates
            )

        dates = ["2026-01-03", "2026-01-02", "2026-01-01"]
        check(self.client.get(api, typed, **self.auth_headers), dates)
        self.assertEqual(
            [
                r["instance_id"]
                for r in self.client.get(api, typed, **self.auth_headers).data[
                    "sessions"
                ]
            ],
            [two.pk, three.pk, one.pk],
        )
        check(self.client.get(api, legacy, **self.auth_headers), dates)
        check(self.client.get(api, typed, **self.auth_headers2), [])
        self.assertEqual(
            self.client.get(
                api,
                {**legacy, "floppy_kind": "episode", "floppy_id": "invalid"},
                **self.auth_headers,
            ).status_code,
            404,
        )
        self.client.force_login(self.user1)
        web = self.client.get(reverse("activity_sessions_modal"), typed)
        self.assertEqual(web.status_code, 200)
        self.assertEqual(web.context["visible_marker_days"], sorted(dates))
        rows = [row for day in web.context["history_days"] for row in day["entries"]]
        self.assertEqual(
            [(r["instance_id"], r["notes"]) for r in rows],
            [(two.pk, "day 3"), (three.pk, "day 2"), (one.pk, "day 1")],
        )
        self.assertEqual(
            self.relation(anchor, other, operation="unlink").status_code, 200
        )
        check(self.client.get(api, typed, **self.auth_headers), dates[1:])

    def test_episode_calendar_keeps_archived_address_and_excludes_a_detached_server_record(
        self,
    ):
        from integrations.models import ExternalReference, SourcePlaybackEvent

        fields = {
            "source": "tvdb",
            "media_type": "episode",
            "media_id": "771033",
            "season_number": 0,
            "episode_number": 0,
            "title": "Archive",
        }
        removed = Item.objects.create(**fields)
        archive = identity_for_item(removed)
        removed.delete()
        current = identity_for_item(Item.objects.create(**fields))
        local = self.items_by_type["episode"][0]
        aired = datetime(2026, 1, 1, 15, tzinfo=UTC)
        physical = Episode.objects.bulk_create(
            [
                Episode(
                    item=local,
                    related_season=self.season_medias[0],
                    status="Completed",
                    end_date=aired,
                    addressed_identity=archive,
                )
            ]
        )[0]
        self.assertNotEqual(archive.pk, current.pk)
        api = reverse("api_history_sessions")
        legacy = {
            "media_type": "tv",
            "source": "tvdb",
            "media_id": "771033",
            "season_number": 0,
            "episode_number": 0,
        }
        self.assertEqual(
            self.client.get(api, legacy, **self.auth_headers).status_code, 409
        )
        typed = {"floppy_kind": "episode", "floppy_id": str(archive.pk)}
        rows = self.client.get(api, typed, **self.auth_headers).data["sessions"]
        self.assertEqual(
            [(row["key"], row["date"]) for row in rows],
            [(str(physical.pk), "2026-01-01")],
        )
        retained = Episode.objects.filter(item=local, addressed_identity=None).first()
        ref = ExternalReference.objects.create(
            user=self.user1,
            integration="jellyfin",
            source_account="catalog",
            external_namespace="episode",
            external_identity="unlinked",
            media_type="episode",
            matched_item=local,
            review_status="ignored",
        )
        SourcePlaybackEvent.objects.create(
            user=self.user1,
            provider="jellyfin",
            account_key="viewer",
            server_key="server",
            event_id="detached",
            reference=ref,
            episode_play=retained,
            source_item=local,
            status="applied",
        )
        typed["floppy_id"] = str(identity_for_item(local).pk)
        rows = self.client.get(api, typed, **self.auth_headers).data["sessions"]
        self.assertNotIn(str(retained.pk), [row["key"] for row in rows])

    def test_first_episode_watch_selects_local_bucket_and_projects_only_after_commit(
        self,
    ):
        episode = Item.objects.create(
            source="tmdb",
            media_id="55692",
            media_type="episode",
            season_number=1,
            episode_number=2,
            series_name="Local series",
            title="Chapter",
            library_media_type="anime",
            provider_episode_id="937541",
        )
        sibling = Item.objects.create(
            source="tmdb",
            media_id="55692",
            media_type="tv",
            title="Other bucket",
            library_media_type="tv",
        )
        identity = identity_for_item(episode)
        operation = str(uuid4())
        with patch("app.providers.services.get_media_metadata") as provider:
            provider.return_value = {"season/1": {"episodes": [{}, {}, {}]}}
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                response = self.watch(identity, {"operation_id": operation})
                self.assertEqual(response.status_code, 201, response.data)
                replay = self.watch(identity, {"operation_id": operation})
                self.assertEqual(replay.status_code, 200, replay.data)
                provider.assert_not_called()
            play = Episode.objects.get(pk=response.data["play_id"])
            self.assertEqual(play.related_season.item.library_media_type, "anime")
            self.assertNotEqual(play.related_season.related_tv.item_id, sibling.pk)
            with patch.object(
                Episode,
                "_project_committed_watch",
                wraps=Episode._project_committed_watch,
            ) as projection:
                for callback in callbacks:
                    callback()
                projection.assert_called_once_with(play.pk, self.user1.pk)
            self.assertTrue(provider.called)
            self.assertEqual(
                Item.objects.get(pk=play.related_season.item_id).provider_episode_count,
                3,
            )

    def test_an_undated_watch_is_for_episodes_and_stores_no_date(self):
        """"Don't remember" saves no date; leaving the date out still means now."""
        episode = identity_for_item(self.items_by_type["episode"][0])
        undated = self.watch(episode, {"undated": True})
        self.assertEqual(undated.status_code, 201, undated.data)
        self.assertIsNone(Episode.objects.get(pk=undated.data["play_id"]).end_date)
        dated = self.watch(episode)
        self.assertIsNotNone(Episode.objects.get(pk=dated.data["play_id"]).end_date)

        both = self.watch(episode, {"undated": True, "played_at": "2024-02-12"})
        self.assertEqual(both.status_code, 400, both.data)
        plays = MoviePlay.objects.count()
        movie = self.watch(self.left, {"undated": True, "edition": str(self.right.pk)})
        self.assertEqual(movie.status_code, 400, movie.data)
        self.assertEqual(MoviePlay.objects.count(), plays)

    def test_episode_watch_retry_finds_the_same_play_after_order_archive(self):
        identity = identity_for_item(self.items_by_type["episode"][0])
        request = {"operation_id": str(uuid4())}
        first = self.watch(identity, request)
        self.assertEqual(first.status_code, 201, first.data)
        Episode.all_objects.filter(pk=first.data["play_id"]).update(order_archived=True)
        self.assertFalse(Episode.objects.filter(pk=first.data["play_id"]).exists())

        retry = self.watch(identity, request)
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["play_id"], first.data["play_id"])
        self.assertFalse(retry.data["created"])
        self.assertEqual(
            Episode.all_objects.filter(watch_operation_id=request["operation_id"]).count(), 1,
        )
        self.assertEqual(self.watch(identity, request, self.auth_headers2).status_code, 409)

    def test_demo_cannot_apply_a_catalog_link(self):
        self.user1.is_demo = True
        self.user1.save(update_fields=["is_demo"])
        self.user1.user_permissions.add(Permission.objects.get(codename="manage_floppy_catalog"))

        self.client.force_login(self.user1)
        response = self.relation(self.left, self.right, scope="shared", headers={"HTTP_ACCEPT": "application/json"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get(self.route(self.left)).status_code, 200)
        self.assertEqual(self.watch(self.left, headers={"HTTP_ACCEPT": "application/json"}).status_code, 201)

    def test_rolled_back_episode_watch_never_starts_catalog_projection(self):
        from django.db import transaction

        from app.services.identity_watches import record_addressed_watch

        identity = identity_for_item(self.items_by_type["episode"][0])
        operation = uuid4()
        with (
            patch("app.providers.services.get_media_metadata") as provider,
            self.captureOnCommitCallbacks(execute=True),
        ):
            with self.assertRaises(ValueError), transaction.atomic():
                record_addressed_watch(self.user1, identity, operation_id=operation)
                raise ValueError("abort")
            self.assertFalse(
                Episode.objects.filter(watch_operation_id=operation).exists()
            )
        provider.assert_not_called()

    def test_episode_and_flat_anime_movie_use_their_existing_consumption_types(self):
        epi = identity_for_item(self.items_by_type["episode"][0])
        watch = self.watch(epi, {"operation_id": str(uuid4())})
        self.assertEqual(watch.status_code, 201, watch.data)
        self.assertEqual(
            Episode.objects.get(pk=watch.data["play_id"]).addressed_identity_id, epi.pk
        )
        self.assertEqual(watch.data["play_type"], "episode")
        detail = self.client.get(self.route(epi), **self.auth_headers)
        self.assertEqual(detail.status_code, 200, detail.content[:800])
        self.assertIn(
            watch.data["play_id"], [r["id"] for r in detail.data["tracking_entries"]]
        )
        self.assertIn(
            watch.data["play_id"], [r["play_id"] for r in detail.data["watches"]]
        )
        item = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="6228",
            format="Movie",
            title="Film",
        )
        film = identity_for_item(item)
        self.assertEqual(film.kind, "movie")
        detail = self.client.get(self.route(film), **self.auth_headers)
        self.assertIs(detail.data["children"]["grouped_anime"], False)
        self.user1.group_scrobbled_anime = True
        self.user1.save(update_fields=["group_scrobbled_anime"])
        data = {"operation_id": str(uuid4())}
        first = self.watch(film, data)
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data["play_type"], "anime")
        self.assertFalse(self.watch(film, data).data["created"])
        self.assertFalse(Movie.objects.filter(item=item).exists())
        self.assertEqual(
            Anime.objects.get(item=item, user=self.user1).addressed_identity_id, film.pk
        )
        self.assertEqual(
            self.client.delete(
                first.data["play_url"].replace("/anime/", "/movieplay/"),
                **self.auth_headers,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(first.data["play_url"], **self.auth_headers).status_code,
            204,
        )

    def test_manual_form_entries_preserve_score_notes_and_retry_without_overwriting(
        self,
    ):
        before = Movie.objects.filter(user=self.user1, item=self.left.item).count()
        data = {
            "played_at": "2024-03-04",
            "operation_id": str(uuid4()),
            "entry": {
                "start_date": "2024-03-02",
                "score": 8,
                "notes": "cinema",
                "entry_source": "ticket",
            },
        }
        response = self.watch(self.left, data)
        self.assertEqual(response.status_code, 201, response.data)
        play = MoviePlay.objects.select_related("movie").get(
            pk=response.data["play_id"]
        )
        self.assertEqual(
            (
                play.movie.notes,
                play.movie.score,
                str(play.movie.start_date.date()),
                play.entry_source,
            ),
            ("cinema", 8, "2024-03-02", "ticket"),
        )
        data["entry"]["notes"] = "retry"
        self.assertEqual(self.watch(self.left, data).status_code, 200)
        play.movie.refresh_from_db()
        self.assertEqual(play.movie.notes, "cinema")
        self.assertEqual(
            Movie.objects.filter(user=self.user1, item=self.left.item).count(),
            before + 1,
        )
        self.assertEqual(
            self.watch(self.left, {"entry": {"score": 11}}).status_code, 400
        )
        self.assertEqual(
            self.watch(self.left, {"entry": {"criteria": {"unknown": 10}}}).status_code,
            400,
        )

    def test_flat_movie_server_watch_uses_the_viewers_current_typed_catalog_binding(
        self,
    ):
        from django.utils import timezone

        from integrations.models import ExternalReference, SourcePlaybackEvent

        item = Item.objects.create(
            source="mal",
            media_type="anime",
            media_id="81",
            format="Movie",
            title="Feature",
        )
        film = identity_for_item(item)
        play = Anime.objects.create(
            user=self.user1, item=item, status="Completed", end_date=timezone.now()
        )
        ref = ExternalReference.objects.create(
            user=self.user1,
            integration="jellyfin",
            source_account="srv",
            external_namespace="movie",
            external_identity="movie:81",
            media_type="movie",
            matched_item=item,
        )
        SourcePlaybackEvent.objects.create(
            user=self.user1,
            provider="jellyfin",
            account_key="acct",
            server_key="srv",
            event_id="watch:81",
            reference=ref,
            source_item=item,
            anime_play=play,
            status="applied",
            occurred_at=play.end_date,
        )

        def watches(identity, headers):
            response = self.client.get(self.route(identity), **headers)
            self.assertEqual(response.status_code, 200, response.content[:250])
            return {
                (row["play_type"], row["play_id"]) for row in response.data["watches"]
            }

        watch = ("anime", play.pk)
        self.assertIn(watch, watches(film, self.auth_headers))
        ref.corrected_item = self.right.item
        ref.review_status = "corrected"
        ref.save(update_fields=["corrected_item", "review_status"])
        self.assertNotIn(watch, watches(film, self.auth_headers))
        self.assertIn(watch, watches(self.right, self.auth_headers))
        self.assertNotIn(watch, watches(self.right, self.auth_headers2))
        ref.review_status = "ignored"
        ref.save(update_fields=["review_status"])
        self.assertNotIn(watch, watches(self.right, self.auth_headers))

    def test_personal_source_detach_and_retarget_require_ownership_and_exact_address(
        self,
    ):
        from django.utils import timezone

        from integrations.models import ExternalReference, SourcePlaybackEvent

        ref = ExternalReference.objects.create(
            user=self.user1,
            integration="jellyfin",
            source_account="server:a",
            external_namespace="movie",
            external_identity="provider-object",
            media_type="movie",
            matched_item=self.left.item,
        )
        SourcePlaybackEvent.objects.create(
            user=self.user1,
            provider="jellyfin",
            account_key="viewer-a",
            server_key="server-a",
            event_id="123",
            reference=ref,
            source_item=self.left.item,
            occurred_at=timezone.now(),
        )
        payload = {
            "relationship": "source",
            "scope": "personal",
            "source_reference_id": ref.pk,
        }

        def apply(identity, operation, headers):
            return self.client.post(
                self.route(identity, operation + "/"), payload, format="json", **headers
            )

        self.assertEqual(
            apply(self.left, "unlink", self.auth_headers2).status_code, 404
        )
        self.assertEqual(
            apply(self.right, "unlink", self.auth_headers).status_code, 404
        )
        self.assertTrue(apply(self.left, "unlink", self.auth_headers).data["changed"])
        self.assertFalse(apply(self.left, "unlink", self.auth_headers).data["changed"])
        self.assertTrue(apply(self.right, "link", self.auth_headers).data["changed"])
        ref.refresh_from_db()
        self.assertEqual(ref.corrected_item_id, self.right.item_id)

    def test_edition_choice_applies_to_each_equivalent_title(self):
        third = identity_for_item(self.items_by_type["movie"][2])
        self.assertEqual(self.relation(self.left, self.right).status_code, 200)
        self.assertEqual(
            self.relation(self.right, third, family="edition").status_code, 200
        )
        before = MoviePlay.objects.count()
        for identity in (self.left, self.right):
            held = self.watch(identity)
            self.assertEqual(
                (held.status_code, held.data["code"]), (409, "edition_required")
            )
        self.assertEqual(MoviePlay.objects.count(), before)

    def test_progress_only_and_retained_delete_viewers_reset_without_play_delivery(
        self,
    ):
        a = identity_for_item(
            Item.objects.create(
                media_type="movie", source="tmdb", media_id="80020", title="First"
            )
        )
        b = identity_for_item(
            Item.objects.create(
                media_type="movie", source="tvdb", media_id="80021", title="Second"
            )
        )
        for user in (self.user1, self.user2):
            key = f"{REPAIR_KEY}_user_{user.pk}"
            reconcile_state.get_state(key, REPAIR_VERSION)
            reconcile_state.mark_complete(key, REPAIR_VERSION)
        self.user1.user_permissions.add(
            Permission.objects.get(codename="manage_floppy_catalog")
        )
        PlaybackProgress.objects.create(
            user=self.user1, item=b.item, position_seconds=42
        )
        retired = PlaybackProgress.objects.create(
            user=self.user2, item=b.item, position_seconds=17
        )
        ctx = self.client.post("/api/v1/sync/bootstrap/", **self.auth_headers).data
        old_other = self.client.post(
            "/api/v1/sync/bootstrap/", **self.auth_headers2
        ).data
        retired.delete()
        cursor = self.client.get(
            "/api/v1/sync/progress-changes/", **self.auth_headers
        ).data["next_cursor"]
        deliveries = OutboundStateDelivery.objects.count()
        with (
            patch("app.cache_utils.clear_library_view_caches") as clear,
            self.captureOnCommitCallbacks(execute=True),
        ):
            result = self.relation(a, b, scope="shared")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertSetEqual(
            {call.args[0] for call in clear.call_args_list},
            {self.user1.pk, self.user2.pk},
        )
        for headers, old in ((self.auth_headers, ctx), (self.auth_headers2, old_other)):
            signed = self.client.get(
                "/api/v1/sync/snapshot/",
                {"context": old["context"], "resource": "progress"},
                **headers,
            )
            self.assertEqual(signed.status_code, 409, signed.data)
        changes = self.client.get(
            "/api/v1/sync/progress-changes/", {"cursor": cursor}, **self.auth_headers
        ).data["results"]
        self.assertEqual(
            [
                (r["floppy_id"], r["group_id"], r["position_seconds"], r["origin_key"])
                for r in changes
            ],
            [(str(b.pk), str(a.pk), 42, "floppy:identity")],
        )
        self.assertEqual(OutboundStateDelivery.objects.count(), deliveries)
