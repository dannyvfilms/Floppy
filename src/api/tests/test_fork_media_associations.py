"""Personal media associations: a tracked video linked to titles and people."""

from django.urls import reverse

from app.models import (
    Item,
    ItemPersonCredit,
    MediaAssociation,
    MediaTypes,
    Person,
    Video,
    VideoGameLink,
)
from app.services import media_associations as service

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

    def test_web_add_candidates_and_owner_only_remove(self):
        self.client.force_login(self.user1)
        add_url = reverse("association_add", args=[self.video.item_id])
        response = self.client.post(
            add_url,
            {
                "target_type": "item",
                "target_source": self.show.source,
                "target_media_id": self.show.media_id,
                "target_media_type": self.show.media_type,
                "return_url": "/",
            },
        )
        self.assertEqual(response.status_code, 302)
        association = MediaAssociation.objects.get(user=self.user1)
        self.assertEqual(association.target_item, self.show)

        candidates = self.client.get(
            reverse("association_candidates", args=[self.video.item_id]),
            {"q": "TV Show 1"},
        )
        self.assertContains(candidates, "TV Show 1")

        self.client.force_login(self.user2)
        self.client.post(
            reverse("association_remove", args=[association.pk]), {"return_url": "/"}
        )
        self.assertTrue(MediaAssociation.objects.filter(pk=association.pk).exists())

        self.client.force_login(self.user1)
        self.client.post(
            reverse("association_remove", args=[association.pk]), {"return_url": "/"}
        )
        self.assertFalse(MediaAssociation.objects.filter(pk=association.pk).exists())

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
