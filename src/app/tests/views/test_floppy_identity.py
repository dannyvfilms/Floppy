from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.http import HttpResponse
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from app.media_details_views import media_details
from app.models import TV, Anime, Episode, Item, Movie, MoviePlay, Season
from app.services.floppy_identity import (
    edition_identities,
    identity_controls,
    identity_for_item,
    member_item_ids,
    record_key,
)
from app.services.metadata_fields import write_metadata_override
from integrations.models import ExternalReference, SourcePlaybackEvent
from lists.models import CustomList, CustomListItem
from users.templatetags.user_tags import user_datetime_format


class CanonicalDetailsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="library-keeper")
        self.other = get_user_model().objects.create_user(username="other-viewer")
        self.source = Item.objects.create(
            source="tmdb", media_id="100", media_type="movie", title="First catalog"
        )
        self.peer = Item.objects.create(
            source="tvdb", media_id="200", media_type="movie", title="Other edition"
        )
        self.identity = identity_for_item(self.source)
        self.edition = identity_for_item(self.peer)
        self.detail = reverse(
            "floppy_identity_detail", args=["movie", self.identity.pk]
        )
        self.action = reverse(
            "floppy_identity_action", args=["movie", self.identity.pk]
        )
        self.enterContext(
            patch(
                "app.floppy_identity_views.views.media_details",
                side_effect=lambda request, **kwargs: HttpResponse(
                    request.floppy_identity.original_title
                ),
            )
        )

    def _track(self, viewer):
        for item in (self.source, self.peer):
            Movie.objects.create(user=viewer, item=item, status="Planning")

    def _post(self, client, **payload):
        props = client.get(self.detail).wsgi_request.floppy_controls
        return client.post(self.action, {"intent": props["token"], **payload})

    def test_controls_are_matched_to_the_records_own_track_window(self):
        self.client.force_login(self.user)
        episode = Item.objects.create(
            source="tmdb",
            media_id="10",
            media_type="episode",
            title="Pilot",
            season_number=1,
            episode_number=2,
        )
        url = reverse(
            "floppy_identity_detail", args=["episode", identity_for_item(episode).pk]
        )
        with patch(
            "app.floppy_identity_views.views.episode_details",
            return_value=HttpResponse("ok"),
        ):
            props = self.client.get(url).wsgi_request.floppy_controls
        self.assertEqual(props["record"], "tmdb:episode:10:1:2")
        self.assertEqual(record_key("tmdb", "episode", "10", 1, 2), props["record"])
        self.assertEqual(record_key("tmdb", "anime", "10"), "tmdb:show:10::")

    def test_public_metadata_and_permanent_legacy_bookmarks_for_all_four_kinds(self):
        cases = [
            (
                self.source,
                "movie",
                "media_details",
                ["tmdb", "movie", "100", "old-name"],
            ),
            (
                Item.objects.create(
                    source="tmdb", media_id="10", media_type="tv", title="Show"
                ),
                "show",
                "media_details",
                ["tmdb", "tv", "10", "old-show"],
            ),
            (
                Item.objects.create(
                    source="tmdb",
                    media_id="10",
                    media_type="season",
                    season_number=0,
                    title="Specials",
                ),
                "season",
                "season_details",
                ["tmdb", "10", "show", 0],
            ),
            (
                Item.objects.create(
                    source="tmdb",
                    media_id="10",
                    media_type="episode",
                    season_number=0,
                    episode_number=1,
                    title="Special",
                ),
                "episode",
                "episode_details",
                ["tmdb", "10", "show", 0, 1],
            ),
        ]
        for item, kind, name, args in cases:
            with self.subTest(kind=kind):
                raw = reverse(name, args=args) + "?public_view=1&tag=a&tag=b"
                response = self.client.get(raw)
                target = reverse(
                    "floppy_identity_detail", args=[kind, identity_for_item(item).pk]
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    response["Location"], target + "?public_view=1&tag=a&tag=b"
                )
                self.assertIn("no-store", response["Cache-Control"])
        response = self.client.get(self.detail)
        self.assertContains(response, "First catalog")
        props = response.wsgi_request.floppy_controls
        self.assertFalse(any(props["model"]["identity_actions"].values()))
        self.assertNotIn("token", props)
        wrong = reverse("floppy_identity_detail", args=["show", self.identity.pk])
        self.assertEqual(self.client.get(wrong).status_code, 404)

    @patch("app.floppy_identity_views.views.season_details", return_value=HttpResponse())
    def test_signed_watch_on_show_or_season_is_rejected(self, _season_detail):
        self.user.user_permissions.add(Permission.objects.get(codename="manage_floppy_catalog"))
        self.client.force_login(self.user)
        for media_type, kind in (("tv", "show"), ("season", "season")):
            with self.subTest(kind=kind):
                item = Item.objects.create(
                    source="tmdb", media_type=media_type, media_id="77", title="Show",
                    season_number=1 if kind == "season" else None,
                )
                args = [kind, identity_for_item(item).pk]
                url = reverse("floppy_identity_detail", args=args)
                props = self.client.get(url).wsgi_request.floppy_controls
                self.assertIsNone(props["model"]["watch_operation_id"])
                response = self.client.post(
                    reverse("floppy_identity_action", args=args),
                    {"intent": props["token"], "action": "watch"},
                )
                self.assertRedirects(response, url, fetch_redirect_response=False)
                self.assertFalse(MoviePlay.objects.exists())
                self.assertFalse(Episode.all_objects.exists())

    def test_demo_can_record_watches_but_cannot_change_links(self):
        self.user.is_demo = True
        self.user.save(update_fields=["is_demo"])
        self._track(self.user)
        self.client.force_login(self.user)
        model = self.client.get(self.detail).wsgi_request.floppy_controls["model"]
        self.assertIsNone(model["identity_actions"]["personal_link"])
        self.assertTrue(model["identity_actions"]["watch"])
        response = self._post(
            self.client, action="link", relationship="title", scope="personal",
            target=self.edition.pk,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._post(self.client, action="watch").status_code, 302)
        self.assertEqual(MoviePlay.objects.filter(movie__user=self.user).count(), 1)

    def test_removed_and_reused_source_address_shows_both_independent_bookmarks(self):
        old_url = reverse("media_details", args=["tmdb", "movie", "100", "old-title"])
        original = str(self.identity.pk)
        self.source.delete()
        self.assertContains(self.client.get(self.detail), "original catalog record")
        replacement = Item.objects.create(
            source="tmdb", media_type="movie", media_id="100", title="Reused catalog ID"
        )
        response = self.client.get(old_url + "?public_view=1")
        self.assertContains(response, "Choose a record")
        choices = response.wsgi_request.floppy_controls["model"]["record_choices"]
        self.assertEqual(
            [row["floppy_id"] for row in choices],
            [original, str(identity_for_item(replacement).pk)],
        )
        self.assertTrue(all(row["url"].endswith("?public_view=1") for row in choices))
        self.assertIn("no-store", response["Cache-Control"])

    def _anime_show_with_deleted_season(self):
        """Grouped anime whose first Season 1 was deleted, then tracked again (#2711).

        The live season and episodes sit in the TV child buckets, so only the
        deleted record still answers to the anime address.
        """
        rows = {"source": "tvdb", "media_id": "478752", "title": "Overgeared"}
        season_rows = {**rows, "media_type": "season", "season_number": 1}
        episode_rows = {
            **rows, "media_type": "episode", "season_number": 1, "episode_number": 1,
        }
        retired = []
        for fields in (season_rows, episode_rows):
            old = Item.objects.create(**fields, library_media_type="anime")
            retired.append(identity_for_item(old))
            old.delete()
        show = Item.objects.create(**rows, media_type="tv", library_media_type="anime")
        season = Item.objects.create(**season_rows)
        episode = Item.objects.create(**episode_rows)
        [tv] = TV.objects.bulk_create(
            [TV(item=show, user=self.user, status="In progress")]
        )
        Season.objects.bulk_create(
            [Season(item=season, user=self.user, related_tv=tv, status="Completed")]
        )
        self.assertEqual(
            {identity.library_media_type for identity in retired}, {"anime"}
        )
        return (
            (
                reverse("anime_season_details", args=["tvdb", "478752", "x", 1]),
                "season",
                retired[0],
                identity_for_item(season),
            ),
            (
                reverse("anime_episode_details", args=["tvdb", "478752", "x", 1, 1]),
                "episode",
                retired[1],
                identity_for_item(episode),
            ),
        )

    def test_anime_address_follows_the_tracked_season_past_a_deleted_record(self):
        cases = self._anime_show_with_deleted_season()
        self.client.force_login(self.user)
        for url, kind, retired, live in cases:
            with self.subTest(kind=kind):
                self.assertRedirects(
                    self.client.get(url),
                    reverse("floppy_identity_detail", args=[kind, live.pk]),
                    fetch_redirect_response=False,
                )
                # The deleted record keeps its own permanent address.
                self.assertContains(
                    self.client.get(
                        reverse("floppy_identity_detail", args=[kind, retired.pk])
                    ),
                    "original catalog record",
                )

    def test_anime_address_of_someone_elses_season_is_not_followed(self):
        cases = self._anime_show_with_deleted_season()
        self.client.force_login(self.other)
        for url, kind, retired, _live in cases:
            with self.subTest(kind=kind):
                self.assertRedirects(
                    self.client.get(url),
                    reverse("floppy_identity_detail", args=[kind, retired.pk]),
                    fetch_redirect_response=False,
                )

    def test_partial_reads_keep_the_exact_visible_legacy_item(self):
        old_url = reverse("media_details", args=["tmdb", "movie", "100", "old-title"])
        response = self.client.get(old_url, {"fragment": "secondary"})
        self.assertContains(response, self.source.title)
        self.assertEqual(response.wsgi_request.floppy_identity, self.identity)

    def test_flat_anime_and_grouped_anime_keep_their_physical_bookmarks(self):
        for provider, physical_type, media_id, media_format, kind in [
            ("mal", "anime", "1000", "Movie", "movie"),
            ("mal", "anime", "1001", "TV", "show"),
            ("tmdb", "tv", "1002", "TV", "show"),
        ]:
            with self.subTest(provider=provider, media_format=media_format):
                item = Item.objects.create(
                    source=provider,
                    media_id=media_id,
                    media_type=physical_type,
                    library_media_type="anime",
                    title="Anime title",
                    format=media_format,
                )
                legacy = reverse(
                    "media_details", args=[provider, "anime", media_id, "old-title"]
                )
                target = reverse(
                    "floppy_identity_detail", args=[kind, identity_for_item(item).pk]
                )
                self.assertRedirects(
                    self.client.get(legacy), target, fetch_redirect_response=False
                )
                self.assertContains(self.client.get(target), item.title)

    def test_manual_item_requires_owner_or_visible_list_and_public_view_removes_actions(
        self,
    ):
        item = Item.objects.create(
            source="manual", media_id="789", media_type="movie", title="Local recording"
        )
        Movie.objects.create(user=self.user, item=item, status="Planning")
        url = reverse(
            "floppy_identity_detail", args=["movie", identity_for_item(item).pk]
        )
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 200)
        shared = CustomList.objects.create(
            owner=self.user, name="Visible", visibility="public"
        )
        CustomListItem.objects.create(custom_list=shared, item=item)
        response = self.client.get(
            url, {"public_view": "1", "public_list": str(shared.pk)}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            any(
                response.wsgi_request.floppy_controls["model"][
                    "identity_actions"
                ].values()
            )
        )

    def test_untyped_private_anime_bookmark_requires_exact_item_access(self):
        item = Item.objects.create(
            source="manual",
            media_id="421",
            media_type="anime",
            library_media_type="anime",
            title="Recording",
        )
        Anime.objects.create(user=self.user, item=item, status="Planning")
        self.assertIsNone(identity_for_item(item))
        url = reverse("media_details", args=["manual", "anime", "421", "recording"])
        shared = CustomList.objects.create(
            owner=self.user, name="Shared", visibility="public"
        )
        with patch("app.floppy_identity_views.views.media_details", media_details):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.client.force_login(self.other)
            self.assertEqual(self.client.get(url, {"fragment": "1"}).status_code, 404)
            self.client.force_login(self.user)
            owned = self.client.get(url)
            self.assertContains(owned, item.title)
            self.assertEqual(owned.wsgi_request.floppy_unpublished_item.pk, item.pk)
            self.assertEqual(
                self.client.get(url, {"public_view": "1"}).status_code, 404
            )
            self.client.logout()
            context = {"public_view": "1", "public_list": str(shared.pk)}
            self.assertEqual(self.client.get(url, context).status_code, 404)
            CustomListItem.objects.create(custom_list=shared, item=item)
            self.assertContains(self.client.get(url, context), item.title)

    def test_known_tracker_only_authorizes_its_own_user_and_exact_item(self):
        tracker = Movie.objects.create(
            user=self.user, item=self.source, status="Planning"
        )
        for viewer, identity, allowed in (
            (self.user, self.identity, True),
            (self.other, self.identity, False),
            (self.user, self.edition, False),
        ):
            with self.subTest(viewer=viewer.pk, item=identity.item_id):
                actions = identity_controls(identity, viewer, owned_tracker=tracker)[
                    "identity_actions"
                ]
                self.assertEqual(bool(actions["personal_link"]), allowed)

    def test_personal_link_and_unlink_preserve_original_typed_bookmarks(self):
        self._track(self.user)
        self.client.force_login(self.user)
        self._post(
            self.client,
            action="link",
            relationship="title",
            scope="personal",
            target=self.edition.pk,
        )
        self.assertEqual(
            set(member_item_ids(self.identity, self.user)),
            {self.source.pk, self.peer.pk},
        )
        self.assertEqual(
            set(member_item_ids(self.identity, self.other)), {self.source.pk}
        )
        self._post(
            self.client,
            action="unlink",
            relationship="title",
            scope="personal",
            target=self.edition.pk,
        )
        self.assertEqual(
            set(member_item_ids(self.identity, self.user)), {self.source.pk}
        )
        for identity in (self.identity, self.edition):
            self.assertEqual(
                self.client.get(
                    reverse("floppy_identity_detail", args=["movie", identity.pk])
                ).status_code,
                200,
            )

    def test_signed_forms_enforce_actor_shared_permission_and_csrf(self):
        self._track(self.user)
        self._track(self.other)
        self.client.force_login(self.user)
        fields = {
            "action": "link",
            "relationship": "title",
            "scope": "shared",
            "target": self.edition.pk,
        }
        self.assertEqual(self._post(self.client, **fields).status_code, 403)
        token = self.client.get(self.detail).wsgi_request.floppy_controls["token"]
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.post(self.action, {"intent": token, **fields}).status_code, 403
        )
        self.assertEqual(
            self.client.post(self.action, {"intent": "invalid", **fields}).status_code,
            400,
        )
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.other)
        with patch("app.floppy_identity_views.set_relationship") as write:
            self.assertEqual(self._post(csrf, **fields).status_code, 302)
            write.assert_not_called()
        self.user.user_permissions.add(
            Permission.objects.get(codename="manage_floppy_catalog")
        )
        self.client.force_login(self.user)
        self._post(self.client, **fields)
        self.assertEqual(
            set(member_item_ids(self.identity, self.other)),
            {self.source.pk, self.peer.pk},
        )

    def test_private_removed_bookmark_remains_visible_to_its_play_owner(self):
        local = Item.objects.create(
            source="manual", media_id="449", media_type="movie", title="Private cut"
        )
        original = identity_for_item(local)
        surviving = Movie.objects.create(
            user=self.user, item=self.peer, status="Planning"
        )
        play, _ = surviving.watch(
            timezone.now(), addressed_identity=original, selected_edition=self.edition
        )
        local.delete()
        url = reverse("floppy_identity_detail", args=["movie", original.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.user)
        with patch("app.providers.services.get_media_metadata") as provider:
            response = self.client.get(url)
        provider.assert_not_called()
        self.assertContains(response, "Private cut")
        self.assertContains(response, "Your watches (1)")
        self.assertContains(response, f"Watch #{play.pk}")
        model = response.wsgi_request.floppy_controls["model"]
        self.assertEqual(
            model["watches"],
            [
                {
                    "play_type": "movieplay",
                    "play_id": play.pk,
                    "date_label": user_datetime_format(play.end_date, self.user),
                }
            ],
        )
        self.assertFalse(any(model["identity_actions"].values()))
        self.assertEqual(self.client.get(url, {"public_view": "1"}).status_code, 404)

    def test_removed_public_bookmark_shows_only_the_viewers_watches(self):
        for owner in (self.user, self.other):
            tracker = Movie.objects.create(
                user=owner, item=self.peer, status="Planning"
            )
            tracker.watch(
                timezone.now(),
                addressed_identity=self.identity,
                selected_edition=self.edition,
            )
        self.source.delete()
        for owner in (self.user, self.other):
            self.client.force_login(owner)
            response = self.client.get(self.detail)
            self.assertContains(response, "Your watches (1)")
            watch = MoviePlay.objects.get(movie__user=owner)
            self.assertEqual(
                [
                    row["play_id"]
                    for row in response.wsgi_request.floppy_controls["model"]["watches"]
                ],
                [watch.pk],
            )
        for client, query in [(self.client, {"public_view": "1"}), (Client(), {})]:
            response = client.get(self.detail, query)
            self.assertContains(response, "First catalog")
            self.assertNotContains(response, "Your watches")
            self.assertNotIn("watches", response.wsgi_request.floppy_controls["model"])

    def test_archived_override_only_grants_csrf_to_the_owner(self):
        self._track(self.user)
        write_metadata_override(self.identity, self.user, "title", "")
        self.source.delete()
        owner = Client(enforce_csrf_checks=True)
        owner.force_login(self.user)
        props = owner.get(self.detail).wsgi_request.floppy_controls
        self.assertNotIn("action", props)
        field = props["model"]["metadata_field_url_template"].replace("{field}", "title")
        self.assertEqual(owner.delete(field).status_code, 403)
        self.assertEqual(owner.delete(field, HTTP_X_CSRFTOKEN=props["csrf"]).status_code, 200)
        self.assertNotIn("csrf", owner.get(self.detail).wsgi_request.floppy_controls)
        self.client.force_login(self.other)
        self.assertNotIn("csrf", self.client.get(self.detail).wsgi_request.floppy_controls)

    def test_private_server_reference_correction_moves_only_the_owned_source(self):
        def reference(viewer):
            row = ExternalReference.objects.create(
                user=viewer,
                integration="jellyfin",
                external_namespace="movie",
                external_identity="same-on-two-servers",
                media_type="movie",
                matched_item=self.peer,
            )
            SourcePlaybackEvent.objects.create(
                user=viewer,
                provider="jellyfin",
                account_key="profile",
                server_key="server",
                event_id="one",
                reference=row,
                source_item=self.peer,
                occurred_at=timezone.now(),
            )
            return row

        mine, other = reference(self.user), reference(self.other)
        self.client.force_login(self.user)
        props = self.client.get(self.detail).wsgi_request.floppy_controls["model"]
        self.assertTrue(props["identity_actions"]["source_link"])
        self.assertFalse(props["identity_actions"]["personal_link"])
        self.assertEqual(props["source_records"], [])
        anime_movie = Item.objects.create(
            source="mal",
            media_id="301",
            media_type="anime",
            library_media_type="anime",
            format="Movie",
            title="Anime film",
        )
        film_url = reverse(
            "floppy_identity_detail", args=["movie", identity_for_item(anime_movie).pk]
        )
        film_controls = self.client.get(film_url).wsgi_request.floppy_controls["model"]
        self.assertTrue(film_controls["identity_actions"]["source_link"])
        self.assertEqual(film_controls["source_records"], [])
        self._post(
            self.client,
            action="link",
            relationship="source",
            scope="personal",
            source_reference_id=mine.pk,
        )
        mine.refresh_from_db()
        self.assertEqual(mine.corrected_item_id, self.source.pk)
        self.assertEqual(
            self._post(
                self.client,
                action="unlink",
                relationship="source",
                scope="personal",
                source_reference_id=other.pk,
            ).status_code,
            404,
        )
        props = self.client.get(self.detail).wsgi_request.floppy_controls["model"]
        self.assertEqual([row["id"] for row in props["source_records"]], [mine.pk])
        self._post(
            self.client,
            action="unlink",
            relationship="source",
            scope="personal",
            source_reference_id=mine.pk,
        )
        mine.refresh_from_db()
        self.assertEqual(mine.review_status, "ignored")
        other.refresh_from_db()
        self.assertEqual(other.review_status, "resolved")
        self.assertFalse(
            self.client.get(
                self.detail, {"public_view": "1"}
            ).wsgi_request.floppy_controls["model"]["source_records"]
        )

    @patch("app.providers.services.get_media_metadata")
    def test_ordinary_episode_track_adds_an_addressed_special_only_once(self, metadata):
        common = {"source": "tmdb", "media_id": "700"}
        show = Item.objects.create(**common, media_type="tv", title="Show")
        season = Item.objects.create(
            **common, media_type="season", title="Specials", season_number=0
        )
        episode = Item.objects.create(
            **common,
            media_type="episode",
            title="Pilot special",
            season_number=0,
            episode_number=1,
        )
        tracked = TV.objects.create(user=self.user, item=show)
        Season.objects.create(user=self.user, item=season, related_tv=tracked)
        metadata.return_value = {
            **common,
            "media_type": "episode",
            "title": "Show",
            "episode_title": episode.title,
            "image": "",
            "details": {},
        }
        self.client.force_login(self.user)
        address = identity_for_item(episode)
        detail = reverse("floppy_identity_detail", args=["episode", address.pk])
        modal = reverse(
            "track_modal",
            kwargs={**common, "media_type": "episode", "season_number": 0},
        )
        form = self.client.get(
            modal, {"return_url": detail, "episode_number": 1, "is_create": "1"}
        ).context["track_form_presentation"]["model"]
        payload = {
            **form["hidden"],
            "end_date": "2026-02-01",
            "status": "Completed",
            "score": "8",
            "notes": "First screening",
        }
        for _ in range(2):
            result = self.client.post(form["action"], payload)
            self.assertRedirects(result, detail, fetch_redirect_response=False)
        watch = Episode.objects.get(related_season__user=self.user, item=episode)
        self.assertEqual(watch.addressed_identity_id, address.pk)
        self.assertEqual(watch.selected_edition_id, address.pk)
        self.assertEqual((watch.score, watch.notes), (8, "First screening"))

    def test_ordinary_track_form_preserves_new_edition_entry_and_ignores_an_edit(self):
        self._track(self.user)
        self.client.force_login(self.user)
        self._post(
            self.client,
            action="link",
            relationship="edition",
            scope="personal",
            target=self.edition.pk,
        )
        url = reverse("track_modal", args=["tmdb", "movie", "100"])
        rendered = self.client.get(url, {"return_url": self.detail})
        form = rendered.context["track_form_presentation"]["model"]
        self.assertIn("floppy_edition", [field["name"] for field in form["fields"]])
        post = {
            "source": "tmdb",
            "media_type": "movie",
            "media_id": "100",
            "status": "Completed",
            "end_date": "2026-01-01",
            "score": "7",
            "notes": "The late screening",
            "floppy_watch_intent": form["hidden"]["floppy_watch_intent"],
        }
        self.assertEqual(self.client.post(form["action"], post).status_code, 409)
        self.assertFalse(MoviePlay.objects.exists())
        for _ in range(2):
            response = self.client.post(
                form["action"], {**post, "floppy_edition": self.edition.pk}
            )
            self.assertRedirects(response, self.detail, fetch_redirect_response=False)
        play = MoviePlay.objects.get()
        self.assertEqual(play.addressed_identity_id, self.identity.pk)
        self.assertEqual(play.movie.item_id, self.peer.pk)
        self.assertEqual(play.movie.notes, post["notes"])
        self.assertEqual(play.movie.score, 7)
        original = Movie.objects.get(item=self.source, user=self.user)
        self.assertFalse(original.notes)
        self.client.post(
            form["action"],
            {
                **post,
                "instance_id": original.pk,
                "status": "Planning",
                "notes": "Planning note",
            },
        )
        original.refresh_from_db()
        self.assertEqual(original.notes, "Planning note")
        self.assertEqual(MoviePlay.objects.count(), 1)

    def test_edition_specific_watch_is_idempotent_and_retains_address_after_split(self):
        self._track(self.user)
        self.client.force_login(self.user)
        self._post(
            self.client,
            action="link",
            relationship="edition",
            scope="personal",
            target=self.edition.pk,
        )
        self.assertEqual(
            set(edition_identities(self.identity, self.user)),
            {self.identity, self.edition},
        )
        self._post(self.client, action="watch")
        self.assertFalse(MoviePlay.objects.exists())
        token = self.client.get(self.detail).wsgi_request.floppy_controls["token"]
        for _ in range(2):
            self.client.post(
                self.action,
                {"intent": token, "action": "watch", "edition": self.edition.pk},
            )
        self._post(
            self.client,
            action="unlink",
            relationship="edition",
            scope="personal",
            target=self.edition.pk,
        )
        event = MoviePlay.objects.get()
        self.assertEqual(
            (event.movie.user_id, event.movie.item_id, event.addressed_identity_id),
            (self.user.pk, self.peer.pk, self.identity.pk),
        )
