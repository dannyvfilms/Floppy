"""Editing a title someone made: its creator changes it, others change their view."""

import base64
from importlib import import_module
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.db.models import SET_NULL
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from app import local_covers
from app.models import (
    TV,
    BoardGame,
    Book,
    Comic,
    ComicIssue,
    Game,
    Item,
    Manga,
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
from integrations.imports.helpers import bulk_create_media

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
    def _shared(cls, media_type, model, media_id, title, source="manual", **kwargs):
        item = Item.objects.create(
            media_id=media_id, source=source, media_type=media_type,
            title=title, image="https://example.com/first.jpg",
            created_by=cls.maker if source == "manual" else None,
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

    def test_every_other_type_has_personal_edits_too(self):
        for media_type, model in (
            ("book", Book), ("manga", Manga), ("game", Game), ("comic", Comic),
            ("comicissue", ComicIssue), ("boardgame", BoardGame), ("music", Music),
        ):
            for source in ("manual", "openlibrary"):
                with self.subTest(media_type=media_type, source=source):
                    item = self._shared(
                        media_type, model, f"own-{media_type}", "First Name", source=source,
                    )
                    names = {f["name"]: f for f in self._api(self.visitor, item).json()["editor"]["fields"]}
                    date = next((n for n in names if n in ("release_date", "publish_date", "start_date")), None)
                    edit = {"title": "My Name", "synopsis": "My text.", "image_url": NEW_COVER}
                    if date:
                        edit[date] = "2001-02-03"
                    self._web_edit(self.visitor, item, **edit)
                    item.refresh_from_db()
                    self.assertEqual((item.title, item.image), ("First Name", "https://example.com/first.jpg"))
                    self.assertEqual(self._shown(self.visitor, item), ("My Name", "My text.", NEW_COVER))
                    self.assertEqual(self._shown(self.maker, item)[0], "First Name")
                    if date:
                        fields = self._api(self.visitor, item).json()["editor"]["fields"]
                        self.assertIn("2001-02-03", str([f for f in fields if f["name"] == date]))

    def _pages(self, person, item):
        """Return what this person's details page, library, table and app list show."""
        self.client.force_login(person)
        page = reverse("media_details", kwargs={
            "source": item.source, "media_type": item.media_type,
            "media_id": item.media_id, "title": "x",
        })
        library = reverse("medialist", args=[item.media_type])
        app = f"/api/v1/media/{item.media_type}/"
        return {
            "details": self.client.get(page, follow=True).content.decode(),
            "library": self.client.get(library).content.decode(),
            "table": self.client.get(library, {"layout": "table"}).content.decode(),
            "app details": self.client.get(f"{app}{item.source}/{item.media_id}/").content.decode(),
            "app detail page": self.client.get(f"{app}{item.source}/{item.media_id}/detail/").content.decode(),
            "app library": self.client.get(app).content.decode(),
        }

    def test_personal_names_and_covers_show_wherever_the_title_does(self):
        for item in (self.film, self.book):
            before = self._pages(self.maker, item)
            self._web_edit(self.visitor, item, title="Mine Alone", image_url=NEW_COVER)
            for name, html in self._pages(self.visitor, item).items():
                with self.subTest(item=item.title, page=name):
                    self.assertIn("Mine Alone", html)
                    self.assertIn("new-cover.jpg", html)
            for name, html in self._pages(self.maker, item).items():
                with self.subTest(item=item.title, page=name, person="maker"):
                    self.assertNotIn("Mine Alone", html)
                    self.assertNotIn("new-cover.jpg", html)
                    self.assertEqual(item.title in html, item.title in before[name])

    def test_a_library_page_reads_personal_values_once(self):
        def queries():
            self.client.force_login(self.visitor)
            with CaptureQueriesContext(connection) as seen:
                self.client.get("/api/v1/media/book/")
            return len([q for q in seen if "app_metadatafieldoverride" in q["sql"]])

        self._web_edit(self.visitor, self.book, title="Mine Alone")
        for number in range(4):
            item = self._shared("book", Book, f"many-{number}", f"Book {number}")
            self._web_edit(self.visitor, item, title=f"Mine {number}")
        self.assertEqual(queries(), 1)

    def test_an_old_shared_edit_stays_until_someone_unlocks_it(self):
        item = self._shared("book", Book, "old-edit", "Corrected Before", source="openlibrary")
        item.manual_metadata = {"title": "Corrected Before", "_locked_fields": ["title"]}
        item.save(update_fields=["manual_metadata"])
        self.assertEqual(self._shown(self.visitor, item)[0], "Corrected Before")
        self._web_edit(self.visitor, item, title="Mine Alone")
        item.refresh_from_db()
        self.assertEqual(item.title, "Corrected Before")
        self._web_edit(self.visitor, item, title="Mine Alone", locked_fields="")
        self.assertEqual(self._shown(self.visitor, item)[0], "Corrected Before")
        self._web_edit(self.visitor, item, title="Corrected Before", locked_fields="")
        item.refresh_from_db()
        self.assertNotIn("title", item.manual_metadata.get("_locked_fields", []))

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
                            self.assertNotEqual(mine, stored)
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

    def test_the_maker_stays_the_maker_after_removing_the_title(self):
        Movie.objects.filter(user=self.maker, item=self.film).delete()
        self.assertTrue(may_change_original(self.maker, self.film))
        self.assertFalse(may_change_original(self.visitor, self.film))

    def test_without_a_recorded_maker_the_first_holder_counts(self):
        # What an older title looks like, and one whose maker's account is gone.
        self.assertIs(Item._meta.get_field("created_by").remote_field.on_delete, SET_NULL)
        self.film.created_by = None
        self.assertTrue(may_change_original(self.maker, self.film))
        self.assertFalse(may_change_original(self.visitor, self.film))
        Movie.objects.filter(user=self.maker, item=self.film).delete()
        self.assertTrue(may_change_original(self.visitor, self.film))

    def test_every_way_to_make_a_title_records_the_maker(self):
        self.client.force_login(self.visitor)
        self.client.post(reverse("create_entry"), {
            "media_type": "book", "title": "Made On The Web", "status": "Planning", "progress": "0",
        })
        made = self.client.post(
            "/api/v1/media/book/", {"source": "manual", "title": "Made In The App", "progress": 0},
            content_type="application/json",
        )
        self.assertEqual(made.status_code, 201, made.content)
        imported = Item(media_id="made-import", source="manual", media_type="book", title="Made By Import")
        imported.save()
        bulk_create_media(
            {"book": [Book(user=self.visitor, item=imported, status="Planning")]}, self.visitor,
        )
        for title in ("Made On The Web", "Made In The App", "Made By Import"):
            with self.subTest(title=title):
                self.assertEqual(Item.objects.get(title=title).created_by, self.visitor)

    def test_the_upgrade_records_who_added_each_title_first(self):
        Item.objects.update(created_by=None)
        migration = import_module("app.migrations.0274_backfill_manual_title_creator")
        migration.backfill(apps, SimpleNamespace(connection=connection))
        for item in (self.film, self.book):
            item.refresh_from_db()
            self.assertEqual(item.created_by, self.maker)
        self.assertFalse(Item.objects.exclude(source="manual").exclude(created_by=None).exists())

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

    def test_provider_titles_share_only_the_other_fields(self):
        item = Item.objects.create(
            media_id="77", source="openlibrary", media_type="book", title="Provider Book",
        )
        for person in (self.maker, self.visitor):
            Book.objects.bulk_create([Book(user=person, item=item, status="Planning")])
        self._web_edit(self.visitor, item, title="My Book", genres="Drama")
        item.refresh_from_db()
        self.assertEqual((item.title, item.genres), ("Provider Book", ["Drama"]))
        self.assertIsNone(item.created_by)

    def test_a_song_keeps_its_name_and_each_person_their_own_album(self):
        item = self._shared(MediaTypes.MUSIC.value, Music, "edit-song", "Kettle Song")
        before = dict(item.manual_metadata)
        self._web_edit(self.visitor, item, title="Mine", artist_name="My Band", album_title="My Album")
        item.refresh_from_db()
        self.assertEqual(item.title, "Kettle Song")
        self.assertEqual(self._shown(self.visitor, item)[0], "Mine")
        self.assertEqual(item.manual_metadata, before)
        self.assertEqual(Music.objects.get(user=self.visitor, item=item).artist.name, "My Band")
        self.assertIsNone(Music.objects.get(user=self.maker, item=item).artist)
        fields = self._api(self.visitor, item).json()["editor"]["fields"]
        self.assertEqual(
            {f["name"] for f in fields},
            {"title", "image_url", "synopsis", "artist_name", "album_title", "track_number", "disc_number"},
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
