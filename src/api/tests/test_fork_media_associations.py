"""Personal media associations: a tracked video linked to titles and people."""

from django.urls import reverse

from app.models import (
    TV,
    Episode,
    Item,
    ItemPersonCredit,
    MediaAssociation,
    MediaTypes,
    Person,
    Season,
    Video,
    VideoGameLink,
)
from app.services import media_associations as service
from integrations.models import IntegrationToken

from .base import FloppyApiTestCase


class MediaAssociationApiTests(FloppyApiTestCase):
    """Owner-only associations from a tracked video to a show and an actor."""

    def setUp(self):
        super().setUp()
        self.show = self.items_by_type[MediaTypes.TV.value][0]
        self.actor = Person.objects.create(
            source="tmdb", source_person_id="42", name="Ada Actor"
        )
        self.video_url = reverse(
            "api_video_associations",
            kwargs={"source": "youtube", "media_id": "dQw4w9WgXcQ"},
        )
        response = self.client.post(
            reverse(
                "api_video_play",
                kwargs={"source": "youtube", "media_id": "dQw4w9WgXcQ"},
            ),
            {
                "title": "Cast Interview",
                "lengthSeconds": 1000,
                "progressSeconds": 600,
                "externalId": "youtube:dQw4w9WgXcQ:2026-10-02",
            },
            format="json",
            **self.auth_headers,
        )
        self.assertEqual(response.status_code, 201, response.data)

    def _associate_show(self, headers=None):
        return self.client.post(
            self.video_url,
            {
                "target_type": "item",
                "target_source": self.show.source,
                "target_media_id": self.show.media_id,
                "target_media_type": self.show.media_type,
            },
            format="json",
            **(headers or self.auth_headers),
        )

    def _associate_actor(self, headers=None):
        return self.client.post(
            self.video_url,
            {
                "target_type": "person",
                "person_source": self.actor.source,
                "person_id": self.actor.source_person_id,
            },
            format="json",
            **(headers or self.auth_headers),
        )

    def test_detail_hides_personal_links_from_public_and_read_only_views(self):
        """Neither source controls nor reverse links appear in read-only detail."""
        self.assertEqual(self._associate_show().status_code, 201)
        _, raw = IntegrationToken.generate(user=self.user1, name="reader", scopes=["watchlist:read"])
        for media_type, source, media_id, field, empty in (
            ("video", "youtube", "dQw4w9WgXcQ", "related_media", None),
            (self.show.media_type, self.show.source, self.show.media_id, "personal_media", []),
        ):
            url = reverse("api_media_detail_page", kwargs={
                "media_type": media_type, "source": source, "media_id": media_id,
            })
            owner = self.client.get(url, **self.auth_headers)
            self.assertTrue(owner.data["secondary"][field])
            for response in (self.client.get(url + "?public_view=1", **self.auth_headers),
                             self.client.get(url, HTTP_X_API_KEY=raw)):
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["secondary"][field], empty)

    def test_associate_video_with_show_and_actor_then_remove_one(self):
        """Both targets link; removing the actor leaves the show link intact."""
        show_response = self._associate_show()
        self.assertEqual(show_response.status_code, 201, show_response.data)
        self.assertEqual(show_response.data["target_item"]["title"], self.show.title)
        actor_response = self._associate_actor()
        self.assertEqual(actor_response.status_code, 201, actor_response.data)
        self.assertEqual(actor_response.data["target_person"]["name"], "Ada Actor")

        listing = self.client.get(self.video_url, **self.auth_headers)
        self.assertEqual(len(listing.data["results"]), 2)

        remove_url = reverse(
            "api_video_association_detail",
            kwargs={
                "source": "youtube",
                "media_id": "dQw4w9WgXcQ",
                "association_id": actor_response.data["id"],
            },
        )
        self.assertEqual(
            self.client.delete(remove_url, **self.auth_headers).status_code, 204
        )
        remaining = self.client.get(self.video_url, **self.auth_headers).data["results"]
        self.assertEqual([row["target_type"] for row in remaining], ["item"])
        # Personal links never become shared credits or game attribution.
        self.assertEqual(ItemPersonCredit.objects.count(), 0)
        self.assertEqual(VideoGameLink.objects.count(), 0)

    def test_duplicate_unknown_and_invalid_targets_are_rejected(self):
        self.assertEqual(self._associate_show().status_code, 201)
        self.assertEqual(self._associate_show().status_code, 409)
        unknown = self.client.post(
            self.video_url,
            {"target_type": "item", "target_source": "tmdb", "target_media_id": "nope"},
            format="json",
            **self.auth_headers,
        )
        self.assertEqual(unknown.status_code, 404)
        invalid = self.client.post(
            self.video_url,
            {"target_type": "studio"},
            format="json",
            **self.auth_headers,
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(MediaAssociation.objects.count(), 1)

    def test_other_viewer_cannot_read_write_or_see_reverse_links(self):
        self.assertEqual(self._associate_show().status_code, 201)
        self.assertEqual(
            self.client.get(self.video_url, **self.auth_headers2).status_code, 404
        )
        self.assertEqual(self._associate_actor(self.auth_headers2).status_code, 404)

        personal_url = reverse("api_association_personal_media")
        own = self.client.get(
            personal_url,
            {
                "target_type": "item",
                "source": self.show.source,
                "media_id": self.show.media_id,
                "media_type": self.show.media_type,
            },
            **self.auth_headers,
        )
        self.assertEqual([row["title"] for row in own.data["results"]], ["Cast Interview"])
        other = self.client.get(
            personal_url,
            {
                "target_type": "item",
                "source": self.show.source,
                "media_id": self.show.media_id,
                "media_type": self.show.media_type,
            },
            **self.auth_headers2,
        )
        self.assertEqual(other.data["results"], [])

    def test_reverse_lookup_for_person(self):
        self.assertEqual(self._associate_actor().status_code, 201)
        response = self.client.get(
            reverse("api_association_personal_media"),
            {
                "target_type": "person",
                "source": self.actor.source,
                "person_id": self.actor.source_person_id,
            },
            **self.auth_headers,
        )
        self.assertEqual([row["media_id"] for row in response.data["results"]], ["dQw4w9WgXcQ"])

    def test_candidates_search_known_titles_and_people(self):
        items = self.client.get(
            reverse("api_association_candidates"),
            {"target_type": "item", "q": "TV Show 1"},
            **self.auth_headers,
        )
        self.assertEqual(items.data["results"][0]["target_item"]["media_id"], "1001")
        people = self.client.get(
            reverse("api_association_candidates"),
            {"target_type": "person", "q": "Ada"},
            **self.auth_headers,
        )
        self.assertEqual(people.data["results"][0]["target_person"]["name"], "Ada Actor")

    def test_self_association_is_rejected_by_the_service(self):
        movie_item = self.movie_medias[0].item
        with self.assertRaises(service.AssociationError):
            service.add_association(
                self.user1,
                movie_item,
                MediaAssociation.TargetKind.ITEM,
                target_item=movie_item,
            )

    def test_tracked_title_associations_use_the_same_owner_boundary(self):
        """A movie can link to a person, but only its tracker can manage the link."""
        movie = self.movie_medias[0].item
        url = reverse("api_media_associations", kwargs={
            "media_type": movie.media_type, "source": movie.source, "media_id": movie.media_id,
        })
        body = {"target_type": "person", "target_source": self.actor.source,
                "target_media_id": self.actor.source_person_id}
        self.assertEqual(self.client.post(url, body, format="json", **self.auth_headers2).status_code, 404)
        created = self.client.post(url, body, format="json", **self.auth_headers)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self.client.get(url, **self.auth_headers2).status_code, 404)
        detail = reverse("api_media_association_detail", kwargs={
            "media_type": movie.media_type, "source": movie.source, "media_id": movie.media_id,
            "association_id": created.data["id"],
        })
        self.assertEqual(self.client.delete(detail, **self.auth_headers).status_code, 204)

    def test_manual_targets_are_visible_only_to_their_tracker(self):
        """A private manual title is neither searchable nor linkable by another viewer."""
        item = Item.objects.create(source="manual", media_id="private-1", media_type="movie", title="Private Title")
        from app.models import Movie

        Movie.objects.create(item=item, user=self.user1)
        self.assertEqual(service.candidate_items("Private Title", user=self.user2), [])
        self.assertEqual(service.candidate_items("Private Title", user=self.user1)[0]["target_item"]["media_id"], "private-1")
        self.assertIsNone(service.find_item("manual", "private-1", "movie", user=self.user2))


class MediaAssociationWebTests(FloppyApiTestCase):
    """The Metadata panel's server-rendered association controls."""

    def setUp(self):
        super().setUp()
        self.show = self.items_by_type[MediaTypes.TV.value][0]
        video_item = Item.objects.create(
            media_id="vid1",
            source="youtube",
            media_type=MediaTypes.VIDEO.value,
            title="Interview Clip",
        )
        self.video = Video.objects.create(item=video_item, user=self.user1, channel="Channel")

    def test_personal_media_section_renders_linked_video(self):
        from django.template.loader import render_to_string

        service.add_association(
            self.user1,
            self.video.item,
            MediaAssociation.TargetKind.ITEM,
            target_item=self.show,
        )
        payloads = service.personal_media_payloads(
            service.associations_for_target_item(self.user1, self.show), self.user1
        )
        html = render_to_string(
            "app/components/personal_media_section.html", {"personal_media": payloads}
        )
        self.assertIn("Personal Media", html)
        self.assertIn("Interview Clip", html)
        empty = render_to_string(
            "app/components/personal_media_section.html", {"personal_media": []}
        )
        self.assertNotIn("Interview Clip", empty)


class SeasonAndEpisodeSourceTests(FloppyApiTestCase):
    """Seasons and episodes of one show share its id (issue #1978)."""

    def setUp(self):
        super().setUp()
        self.actor = Person.objects.create(source="tmdb", source_person_id="42", name="Ada Actor")
        base = {"media_id": "999001", "source": "tmdb", "image": "x", "title": "Show"}
        # bulk_create skips the provider lookups that saving a tracker triggers.
        tv = TV(user=self.user1, item=Item.objects.create(media_type="tv", **base), status="In progress")
        TV.objects.bulk_create([tv])
        self.items = {}
        for number in (1, 2):
            item = Item.objects.create(media_type="season", season_number=number, **base)
            season = Season(user=self.user1, item=item, related_tv=tv, status="In progress")
            Season.objects.bulk_create([season])
            self.items["season", number] = item
            for episode in (1, 2):
                item = Item.objects.create(
                    media_type="episode", season_number=number, episode_number=episode, **base
                )
                Episode.objects.bulk_create([Episode(item=item, related_season=season)])
                self.items["episode", number, episode] = item

    def _url(self, media_type, **kwargs):
        name = "api_media_association_detail" if "association_id" in kwargs else "api_media_associations"
        return reverse(name, kwargs={
            "media_type": media_type, "source": "tmdb", "media_id": "999001", **kwargs,
        })

    def _link(self, media_type, query):
        return self.client.post(
            self._url(media_type) + query,
            {"target_type": "person", "person_source": "tmdb", "person_id": "42"},
            format="json",
            **self.auth_headers,
        )

    def test_link_list_and_remove_act_on_the_named_season_and_episode(self):
        for media_type, query, key in (
            ("season", "?season_number=2", ("season", 2)),
            ("episode", "?season_number=2&episode_number=2", ("episode", 2, 2)),
        ):
            with self.subTest(media_type=media_type):
                created = self._link(media_type, query)
                self.assertEqual(created.status_code, 201, created.data)
                row = MediaAssociation.objects.get(pk=created.data["id"])
                self.assertEqual(row.source_item, self.items[key])
                listed = self.client.get(self._url(media_type) + query, **self.auth_headers)
                self.assertEqual([r["id"] for r in listed.data["results"]], [row.pk])
                other = self.client.get(
                    self._url(media_type) + query.replace("season_number=2", "season_number=1"),
                    **self.auth_headers,
                )
                self.assertEqual(other.data["results"], [])
                removed = self.client.delete(
                    self._url(media_type, association_id=row.pk) + query, **self.auth_headers
                )
                self.assertEqual(removed.status_code, 204)

    def test_missing_numbers_are_refused_instead_of_guessed(self):
        for media_type, query in (("season", ""), ("episode", "?season_number=2")):
            with self.subTest(media_type=media_type):
                self.assertEqual(self._link(media_type, query).status_code, 404)
        self.assertFalse(MediaAssociation.objects.exists())

    def test_payloads_name_the_season_and_episode_and_link_to_its_page(self):
        for key, suffix in ((("season", 2), "/season/2"), (("episode", 2, 1), "/season/2/episode/1")):
            with self.subTest(key=key):
                item = self.items[key]
                row = service.add_association(self.user1, item, "person", target_person=self.actor)
                source = service.related_media_detail(self.user1, item)["source"]
                self.assertEqual(source["season_number"], 2)
                self.assertEqual(source.get("episode_number"), item.episode_number)
                self.assertTrue(service.source_media_payload(row)["href"].endswith(suffix))

    def test_owner_can_link_a_self_made_season_and_episode(self):
        for media_type, query, key in (
            ("season", "?season_number=2", ("season", 2)),
            ("episode", "?season_number=2&episode_number=1", ("episode", 2, 1)),
        ):
            with self.subTest(media_type=media_type):
                item = self.items[key]
                Item.objects.filter(pk=item.pk).update(source="manual")
                url = reverse("api_media_associations", kwargs={
                    "media_type": media_type, "source": "manual", "media_id": "999001",
                })
                created = self.client.post(
                    url + query,
                    {"target_type": "person", "person_source": "tmdb", "person_id": "42"},
                    format="json",
                    **self.auth_headers,
                )
                self.assertEqual(created.status_code, 201, created.data)
