"""Editing a title someone made: its creator changes it, others change their view."""

import base64
from io import BytesIO
from tempfile import TemporaryDirectory

from django.test import override_settings
from django.urls import reverse
from PIL import Image

from app import local_covers
from app.models import (
    TV,
    Book,
    Item,
    MediaTypes,
    MetadataFieldOverride,
    Movie,
    Music,
    PodcastEpisode,
    PodcastShow,
    PodcastShowTracker,
    Season,
    Sources,
    Status,
)
from app.services.manual_access import may_change_original
from app.tests.test_manual_title_access import TwoPeopleTestCase

NEW_COVER = "https://example.com/new-cover.jpg"


def _png(color):
    buffer = BytesIO()
    Image.new("RGB", (60, 90), color).save(buffer, "PNG")
    return buffer.getvalue()


class ManualTitleEditTests(TwoPeopleTestCase):
    """The maker made each title; the visitor added it to their library later."""

    @classmethod
    def setUpTestData(cls):
        """Give both people the same made-up titles, the maker first."""
        super().setUpTestData()
        cls.film = cls._shared(MediaTypes.MOVIE.value, Movie, "edit-film", "Paper Lantern Road")
        cls.book = cls._shared(MediaTypes.BOOK.value, Book, "edit-book", "The Tin Orchard")

    @classmethod
    def _shared(cls, media_type, model, media_id, title, **kwargs):
        item = Item.objects.create(
            media_id=media_id, source=Sources.MANUAL.value, media_type=media_type,
            title=title, image="https://example.com/first.jpg",
            manual_metadata={"title": title, "synopsis": "The first text.", "details": {}},
            **kwargs,
        )
        for person in (cls.maker, cls.visitor):
            model.objects.bulk_create([
                model(user=person, item=item, status=Status.PLANNING.value),
            ])
        return item

    def _web_edit(self, person, item, **fields):
        self.client.force_login(person)
        return self.client.post(
            reverse("update_manual_item_metadata", args=[item.id]),
            {f"metadata-{name}": value for name, value in fields.items()},
            follow=True,
        )

    def _api(self, person, item, method="get", suffix="", **data):
        self.client.force_login(person)
        call = getattr(self.client, method)
        url = f"/api/v1/metadata/items/{item.id}/{suffix}"
        return call(url, data, content_type="application/json") if data else call(url)

    def _shown(self, person, item):
        """Return the title, text and cover this person's details page shows."""
        fields = self._api(person, item).json()["fields"]
        return fields["title"], fields.get("synopsis"), fields.get("image")

    def test_the_maker_changes_the_title_for_everyone(self):
        self._web_edit(self.maker, self.film, title="Paper Lantern Street")
        self.film.refresh_from_db()
        self.assertEqual(self.film.title, "Paper Lantern Street")
        for person in (self.maker, self.visitor):
            self.assertEqual(self._shown(person, self.film)[0], "Paper Lantern Street")

    def test_another_persons_edit_is_only_theirs(self):
        self._web_edit(self.visitor, self.film, title="My Lantern", synopsis="My text.")
        self.film.refresh_from_db()
        self.assertEqual(self.film.title, "Paper Lantern Road")
        self.assertEqual(self.film.manual_metadata["synopsis"], "The first text.")
        self.assertEqual(self._shown(self.visitor, self.film)[:2], ("My Lantern", "My text."))
        self.assertEqual(
            self._shown(self.maker, self.film)[:2], ("Paper Lantern Road", "The first text."),
        )
        page = reverse("media_details", kwargs={
            "source": "manual", "media_type": "movie", "media_id": "edit-film", "title": "x",
        })
        self.client.force_login(self.visitor)
        self.assertContains(self.client.get(page, follow=True), "My Lantern")
        self.client.force_login(self.maker)
        self.assertNotContains(self.client.get(page, follow=True), "My Lantern")

    def test_the_api_follows_the_same_rule(self):
        response = self._api(self.visitor, self.film, "patch", title="My Lantern")
        self.assertEqual(response.status_code, 200)
        self.film.refresh_from_db()
        self.assertEqual(self.film.title, "Paper Lantern Road")
        self.assertEqual(self._shown(self.visitor, self.film)[0], "My Lantern")
        self._api(self.maker, self.film, "patch", title="Paper Lantern Street")
        self.film.refresh_from_db()
        self.assertEqual(self.film.title, "Paper Lantern Street")

    def test_later_changes_reach_the_fields_someone_left_alone(self):
        self._web_edit(self.visitor, self.film, title="My Lantern")
        self._web_edit(self.maker, self.film, title="Renamed", synopsis="Better text.")
        self.assertEqual(self._shown(self.visitor, self.film)[:2], ("My Lantern", "Better text."))

    def test_unlocking_a_field_returns_the_original(self):
        self._web_edit(self.visitor, self.film, title="My Lantern")
        editor = self._api(self.visitor, self.film).json()["editor"]
        self.assertTrue(editor["lockable"])
        self.assertEqual([f["name"] for f in editor["fields"] if f["locked"]], ["title"])
        self._web_edit(self.visitor, self.film, title="My Lantern", locked_fields="")
        self.assertEqual(self._shown(self.visitor, self.film)[0], "Paper Lantern Road")

    def test_the_editor_offers_others_only_what_can_be_personal(self):
        offered = {f["name"] for f in self._api(self.visitor, self.film).json()["editor"]["fields"]}
        self.assertEqual(offered, {"title", "image_url", "synopsis", "release_date"})
        self.assertIn(
            "genres", {f["name"] for f in self._api(self.maker, self.film).json()["editor"]["fields"]},
        )

    def test_a_shared_only_field_is_refused_to_others(self):
        response = self._api(self.visitor, self.film, "patch", genres="Drama")
        self.assertEqual(response.status_code, 400)
        self._web_edit(self.visitor, self.film, genres="Drama")
        self.film.refresh_from_db()
        self.assertEqual(self.film.genres, [])
        self.assertNotIn("genres", self.film.manual_metadata)

    def test_a_book_has_no_personal_edits_so_only_its_maker_changes_it(self):
        self._web_edit(self.visitor, self.book, title="My Orchard")
        self.assertEqual(
            self._api(self.visitor, self.book, "patch", title="My Orchard").status_code, 400,
        )
        self.book.refresh_from_db()
        self.assertEqual(self.book.title, "The Tin Orchard")
        self.assertEqual(self._api(self.visitor, self.book).json()["editor"]["fields"], [])
        self._web_edit(self.maker, self.book, title="The Tin Garden")
        self.book.refresh_from_db()
        self.assertEqual(self.book.title, "The Tin Garden")

    def _cover_routes(self, item):
        """Yield every way to change a cover: name, then a call that does it."""
        encoded = base64.b64encode(_png("red")).decode()
        media = f"/api/v1/media/{item.media_type}/manual/{item.media_id}/"
        yield "picker, app", lambda: self._api(
            self.person, item, "post", "cover/", cover_base64=encoded,
        )
        yield "picker, web", lambda: self.client.post(
            reverse("update_item_cover", args=[item.id]), {"cover_file": BytesIO(_png("red"))},
        )
        yield "image address, app", lambda: self._api(
            self.person, item, "patch", "image/", image_url=NEW_COVER,
        )
        yield "image address, web", lambda: self.client.post(
            reverse("update_item_image", args=[item.id]), {"image_url": NEW_COVER},
        )
        yield "tracking, app", lambda: self.client.patch(
            media, {"image_url": NEW_COVER}, content_type="application/json",
        )
        yield "tracking, web", lambda: self.client.post(reverse("media_save"), {
            "media_id": item.media_id, "source": "manual", "media_type": item.media_type,
            "status": "Planning", "progress": "0", "image_url": NEW_COVER,
        })

    def test_every_cover_route_keeps_other_peoples_covers(self):
        with TemporaryDirectory() as folder, override_settings(FLOPPY_DATA_DIR=folder):
            for person in (self.visitor, self.maker):
                self.person = person
                for item in (self.film, self.book):
                    for name, change in self._cover_routes(item):
                        with self.subTest(route=name, item=item.title, person=person.username):
                            Item.objects.filter(pk=item.pk).update(image="https://example.com/first.jpg")
                            MetadataFieldOverride.objects.all().delete()
                            self.client.force_login(person)
                            change()
                            stored = Item.objects.get(pk=item.pk).image
                            mine = self._shown(person, item)[2]
                            if person == self.maker:
                                self.assertNotEqual(stored, "https://example.com/first.jpg")
                                continue
                            self.assertEqual(stored, "https://example.com/first.jpg")
                            self.assertEqual(mine != stored, item == self.film)
                            self.assertEqual(self._shown(self.maker, item)[2], stored)

    def test_a_personal_upload_survives_and_is_cleaned_up_when_replaced(self):
        with TemporaryDirectory() as folder, override_settings(FLOPPY_DATA_DIR=folder):
            def upload(color):
                self._api(
                    self.visitor, self.film, "post", "cover/",
                    cover_base64=base64.b64encode(_png(color)).decode(),
                )
                return MetadataFieldOverride.objects.get(user=self.visitor, field="poster").value

            first = upload("red")
            local_covers.discard_if_unused(first)
            path = local_covers.path_for(first.rsplit("/", 1)[1])
            self.assertTrue(path.exists())
            self.assertNotEqual(upload("blue"), first)
            self.assertFalse(path.exists())

    def test_the_first_person_to_add_a_title_is_its_maker(self):
        self.assertTrue(may_change_original(self.maker, self.film))
        self.assertFalse(may_change_original(self.visitor, self.film))
        Movie.objects.filter(user=self.maker, item=self.film).delete()
        self.assertTrue(may_change_original(self.visitor, self.film))

    def test_a_season_follows_the_same_rule(self):
        show = Item.objects.create(
            media_id="edit-show", source="manual", media_type="tv", title="Gull Street",
        )
        item = Item.objects.create(
            media_id="edit-show", source="manual", media_type="season", title="Season 1",
            season_number=1,
        )
        for person in (self.maker, self.visitor):
            TV.objects.bulk_create([TV(user=person, item=show, status="Planning")])
            Season.objects.bulk_create([Season(
                user=person, item=item, status="Planning",
                related_tv=TV.objects.get(user=person, item=show),
            )])
        self._web_edit(self.visitor, item, season_title="My Season")
        item.refresh_from_db()
        self.assertEqual(item.title, "Season 1")
        self.assertEqual(self._shown(self.visitor, item)[0], "My Season")

    def test_provider_titles_are_untouched(self):
        item = Item.objects.create(
            media_id="77", source="openlibrary", media_type="book", title="Provider Book",
        )
        for person in (self.maker, self.visitor):
            Book.objects.bulk_create([Book(user=person, item=item, status="Planning")])
        self._web_edit(self.visitor, item, title="Corrected Book")
        item.refresh_from_db()
        self.assertEqual(item.title, "Corrected Book")

    def test_a_song_keeps_its_name_and_each_person_their_own_album(self):
        item = self._shared(MediaTypes.MUSIC.value, Music, "edit-song", "Kettle Song")
        self._web_edit(self.visitor, item, title="Mine", artist_name="My Band", album_title="My Album")
        item.refresh_from_db()
        before = dict(item.manual_metadata)
        self.assertEqual(item.title, "Kettle Song")
        self._web_edit(self.visitor, item, artist_name="My Band", album_title="My Album")
        item.refresh_from_db()
        self.assertEqual(item.manual_metadata, before)
        self.assertEqual(Music.objects.get(user=self.visitor, item=item).artist.name, "My Band")
        self.assertIsNone(Music.objects.get(user=self.maker, item=item).artist)
        fields = self._api(self.visitor, item).json()["editor"]["fields"]
        self.assertEqual(
            {f["name"] for f in fields},
            {"artist_name", "album_title", "track_number", "disc_number"},
        )

    def test_only_the_maker_manages_a_shows_episodes(self):
        show = PodcastShow.objects.create(podcast_uuid="edit-pod", source="manual", title="Bean Talk")
        for person in (self.maker, self.visitor):
            PodcastShowTracker.objects.create(user=person, show=show)
        episode = PodcastEpisode.objects.create(show=show, episode_uuid="edit-ep", title="One")
        for person, allowed in ((self.visitor, False), (self.maker, True)):
            self.client.force_login(person)
            with self.subTest(person=person.username):
                self.client.post(
                    reverse("podcast_episode_edit", args=[episode.id]), {"title": "Changed"},
                )
                episode.refresh_from_db()
                self.assertEqual(episode.title, "Changed" if allowed else "One")
                payload = self.client.get(f"/api/v1/podcasts/shows/{show.id}/").json()
                self.assertEqual(payload.get("can_manage_episodes"), allowed, payload)
