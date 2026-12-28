"""Two people on one server: a self-made title belongs to whoever made it.

``docs/architecture/manual-title-access.md`` is the rule these tests hold.
"""

import json
import re
import uuid
from io import BytesIO
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.test import TestCase
from django.urls import URLResolver, get_resolver, reverse

from app.models import (
    TV,
    Album,
    AlbumTracker,
    Artist,
    ArtistTracker,
    Book,
    CollectionEntry,
    Episode,
    Item,
    Movie,
    Music,
    Podcast,
    PodcastEpisode,
    PodcastShow,
    PodcastShowTracker,
    Season,
    SharedWatch,
    Tag,
    Track,
)
from app.services import manual_access
from integrations.imports.yamtrack import YamtrackImporter
from lists.models import CustomList, CustomListItem

SECRET = "Quillfeather"
UNKNOWN_ID = 987654
ADDRESS_NAMES = {
    "media_id", "item_id", "season_item_id", "show_id", "episode_id",
    "artist_id", "album_id", "track_id", "music_id", "public_id",
}


class TwoPeopleTestCase(TestCase):
    """``maker`` made the titles; ``visitor`` has no claim to any of them."""

    @classmethod
    def setUpTestData(cls):
        with patch("app.models.Item.fetch_releases", return_value=None):
            cls._create_titles()

    @classmethod
    def _create_titles(cls):
        users = get_user_model().objects
        cls.maker = users.create_user(username="maker", password="x")
        cls.visitor = users.create_user(username="visitor", password="x")

        def item(media_type, media_id, **extra):
            return Item.objects.create(
                source="manual",
                media_type=media_type,
                media_id=media_id,
                title=f"{SECRET} {media_type}",
                image=f"https://example.com/{SECRET}.jpg",
                manual_metadata={"synopsis": f"{SECRET} synopsis"},
                **extra,
            )

        cls.items = {
            "movie": item("movie", "m-movie"),
            "book": item("book", "m-book"),
            "tv": item("tv", "m-show"),
            "season": item("season", "m-show", season_number=1),
            "episode": item("episode", "m-show", season_number=1, episode_number=1),
            "music": item("music", "m-track"),
            "podcast": item("podcast", "m-podcast-episode"),
        }
        entry = {"user": cls.maker, "status": "Completed", "notes": f"{SECRET} notes"}
        cls.movie = Movie.objects.create(item=cls.items["movie"], **entry)
        cls.book = Book.objects.create(item=cls.items["book"], **entry)
        # Completing a show would add its seasons by itself.
        started = {**entry, "status": "In progress"}
        cls.tv = TV.objects.create(item=cls.items["tv"], **started)
        cls.season = Season.objects.create(
            item=cls.items["season"], related_tv=cls.tv, **started,
        )
        cls.episode = Episode.objects.create(
            item=cls.items["episode"], related_season=cls.season,
        )

        owned = {"source": "manual", "owner": cls.maker}
        cls.artist = Artist.objects.create(name=f"{SECRET} artist", **owned)
        cls.album = Album.objects.create(title=f"{SECRET} album", artist=cls.artist, **owned)
        cls.track = Track.objects.create(
            title=f"{SECRET} track", album=cls.album, artist=cls.artist, track_number=1, **owned,
        )
        ArtistTracker.objects.create(user=cls.maker, artist=cls.artist)
        AlbumTracker.objects.create(user=cls.maker, album=cls.album)
        cls.music = Music.objects.create(
            item=cls.items["music"], artist=cls.artist, album=cls.album, track=cls.track, **entry,
        )

        cls.show = PodcastShow.objects.create(
            podcast_uuid="m-podcast-show", source="manual", title=f"{SECRET} show",
        )
        cls.podcast_episode = PodcastEpisode.objects.create(
            show=cls.show, episode_uuid="m-podcast-episode", title=f"{SECRET} talk", duration=600,
        )
        PodcastShowTracker.objects.create(user=cls.maker, show=cls.show)
        cls.podcast = Podcast.objects.create(
            item=cls.items["podcast"], show=cls.show, episode=cls.podcast_episode, **entry,
        )
        cls.visitor_list = CustomList.objects.create(name="Shelf", owner=cls.visitor)
        cls.visitor_tag = Tag.objects.create(name="cosy", user=cls.visitor)

    def setUp(self):
        cache.clear()
        releases = patch("app.models.Item.fetch_releases", return_value=None)
        releases.start()
        self.addCleanup(releases.stop)
        self.client.force_login(self.visitor)

    def links(self):
        """Count every stored row that points at one of the maker's titles."""
        targets = {
            Item: [item.pk for item in self.items.values()],
            Artist: [self.artist.pk],
            Album: [self.album.pk],
            Track: [self.track.pk],
            PodcastShow: [self.show.pk],
            PodcastEpisode: [self.podcast_episode.pk],
        }
        counts = {}
        for model in apps.get_models():
            for field in model._meta.fields:
                if field.related_model in targets:
                    counts[f"{model._meta.label}.{field.name}"] = model._default_manager.filter(
                        **{f"{field.name}__in": targets[field.related_model]},
                    ).count()
        for model, ids in targets.items():
            counts[model.__name__] = list(
                model._default_manager.filter(pk__in=ids).order_by("pk").values_list(
                    "pk", "title" if model is not Artist else "name", "image",
                ) if model not in (Track, PodcastEpisode)
                else model._default_manager.filter(pk__in=ids).values_list("pk", "title"),
            )
        return counts


def _routes(patterns, prefix=""):
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            if "admin" not in route:
                yield from _routes(pattern.url_patterns, route)
        else:
            yield route, pattern


def _fill(route, values):
    """Turn a URL pattern into a path, by name, for path() and re_path() routes."""
    route = re.sub(
        r"\(\?P<(\w+)>(?:\[[^\]]*\]|[^()])*\)", lambda match: str(values.get(match[1], 1)), route,
    )
    route = re.sub(r"<(?:\w+:)?(\w+)>", lambda match: str(values.get(match[1], 1)), route)
    return "/" + route.replace("/?$", "/").translate(str.maketrans("", "", "^$\\"))


class EveryAddressedRouteTests(TwoPeopleTestCase):
    """No route that takes a title's id may say or change anything for the visitor.

    Routes come from the URL configuration, so a new one is covered the day it
    is added.
    """

    def _addresses(self, names):
        shared = {
            "source": "manual", "slug": "x", "list_id": self.visitor_list.pk,
            "show_id": self.show.pk, "episode_id": self.podcast_episode.pk,
            "artist_id": self.artist.pk, "album_id": self.album.pk, "track_id": self.track.pk,
            "music_id": self.music.pk, "tag_id": self.visitor_tag.pk,
            "season_number": 1, "episode_number": 1,
        }
        if not names & {"media_id", "item_id", "season_item_id", "public_id"}:
            return [shared]
        entries = {
            "movie": self.movie, "book": self.book, "tv": self.tv, "season": self.season,
            "episode": self.episode, "music": self.music, "podcast": self.podcast,
        }
        return [
            {
                **shared,
                "media_type": media_type,
                "media_id": item.media_id,
                "item_id": item.pk,
                "season_item_id": item.pk,
                "instance_id": entries[media_type].pk,
                "consumption_id": entries[media_type].pk,
                "kind": getattr(getattr(item, "floppy_identity", None), "kind", "movie"),
                "public_id": getattr(getattr(item, "floppy_identity", None), "pk", uuid.uuid4()),
            }
            for media_type, item in self.items.items()
        ]

    def test_no_route_reveals_or_links_a_title(self):
        before = self.links()
        self.client.raise_request_exception = False
        requests = 0
        for route, pattern in _routes(get_resolver().url_patterns):
            names = set(pattern.pattern.regex.groupindex)
            if not names & ADDRESS_NAMES:
                continue
            is_api = route.startswith("api/")
            view = getattr(pattern.callback, "view_class", None) or getattr(
                pattern.callback, "cls", None,
            )
            methods = ["get", "post", "put", "patch", "delete"] if is_api else ["get", "post"]
            for values in self._addresses(names):
                path = _fill(route, values)
                for method in methods:
                    if view and not hasattr(view, method):
                        continue
                    requests += 1
                    with self.subTest(method=method, path=path):
                        self._assert_nothing_happens(method, path, values, before, is_api=is_api)
        # Guards the sweep itself: an empty walk would pass.
        self.assertGreater(requests, 500)

    def _assert_nothing_happens(self, method, path, values, before, *, is_api):
        body = {
            "status": "Completed", "score": "5", "notes": "n", "title": "Changed",
            "source": "manual", "media_type": values.get("media_type", ""),
            "media_id": values.get("media_id", ""), "item_id": values.get("item_id", ""),
        }
        savepoint = transaction.savepoint()
        try:
            if method == "get":
                response = self.client.get(path)
            elif is_api:
                response = self.client.generic(
                    method.upper(), path, json.dumps(body), content_type="application/json",
                )
            else:
                response = self.client.post(path, body)
            said = "" if response.streaming else response.content.decode(errors="replace")
            said += " ".join(response.headers.values())
            self.assertNotIn(SECRET.lower(), said.lower())
            if method != "get" and response.status_code < 400:
                self.assertEqual(self.links(), before)
        finally:
            transaction.savepoint_rollback(savepoint)
            cache.clear()


class IdsInsideRequestsTests(TwoPeopleTestCase):
    """The same promise for ids sent in a form, a query or a JSON body."""

    def _forms(self):
        lst, tag = self.visitor_list.pk, self.visitor_tag.pk
        for media_type, item in self.items.items():
            address = {
                "source": "manual", "media_type": media_type, "media_id": item.media_id,
                **({"season_number": 1} if item.season_number else {}),
                **({"episode_number": 1} if item.episode_number else {}),
            }
            yield "media_save", {**address, "status": "Completed"}
            yield "episode_save", {**address, "season_number": 1, "episode_number": 1}
            yield "episode_drop", {**address, "season_number": 1, "episode_number": 1}
            yield "collection_add", {**address, "item_id": item.pk}
            yield "bulk_collection_quick_add", {"item_ids": [item.pk]}
            yield "bulk_status_update", {"item_ids": [item.pk], "status": "Completed"}
            yield "bulk_list_add", {"item_ids": [item.pk], "list_ids": [lst], "custom_list_id": lst}
            yield "list_item_toggle", {"item_id": item.pk, "custom_list_id": lst}
            yield "favorite_toggle", {"item_id": item.pk}
            yield "tag_item_toggle", {"item_id": item.pk, "tag_id": tag}
            yield "tag_create", {"item_id": item.pk, "name": "new"}
            yield "tag_delete", {"item_id": item.pk, "tag_id": tag}
            yield "exclude_notification_item", {"item_id": item.pk}
        yield "podcast_save", {
            "show_id": self.show.pk, "episode_id": self.podcast_episode.pk,
            "episode_uuid": "m-podcast-episode", "status": "Completed",
        }
        yield "podcast_show_save", {"show_id": self.show.pk, "status": "In progress"}
        yield "podcast_show_delete", {"show_id": self.show.pk}

    def _assert_quiet(self, response, before):
        said = response.content.decode(errors="replace") + " ".join(response.headers.values())
        said += " ".join(str(message) for message in response.wsgi_request._messages)
        self.assertNotIn(SECRET.lower(), said.lower())
        self.assertEqual(self.links(), before)

    def test_web_forms(self):
        before = self.links()
        self.client.raise_request_exception = False
        for name, data in self._forms():
            with self.subTest(form=name, data=data):
                self._assert_quiet(self.client.post(reverse(name), data), before)

    def test_adding_to_a_list_by_address(self):
        CustomList.objects.filter(pk=self.visitor_list.pk).update(
            visibility="public", allow_recommendations=True,
        )
        before = self.links()
        for name in ("list_add_item_submit", "submit_recommendation"):
            for media_type in ("movie", "book"):
                with self.subTest(form=name, media_type=media_type):
                    self._assert_quiet(
                        self.client.post(
                            reverse(name, args=[self.visitor_list.pk]),
                            {
                                "source": "manual", "media_type": media_type,
                                "media_id": self.items[media_type].media_id,
                            },
                        ),
                        before,
                    )

    def test_api_bodies(self):
        before = self.links()
        self.client.raise_request_exception = False
        lst = self.visitor_list.pk
        for media_type, item in self.items.items():
            address = {
                "source": "manual", "media_type": media_type, "media_id": item.media_id,
                "item_id": item.pk,
            }
            for name, args, body in (
                ("api_library_bulk_status", [], {"item_ids": [item.pk], "status": "Completed"}),
                ("api_library_bulk_tags", [], {"item_ids": [item.pk], "tags": ["cosy"], "tag": "cosy"}),
                ("api_library_bulk_collection", [], {"item_ids": [item.pk]}),
                ("api_list_items_bulk_add", [lst], {"item_ids": [item.pk]}),
                ("api_collection", [], address),
                ("api_podcast_shows", [], {"show_id": self.show.pk}),
                ("api_podcast_episode_play", [], {
                    "show_id": self.show.pk, "episode_id": self.podcast_episode.pk,
                    "episode_uuid": "m-podcast-episode",
                }),
            ):
                with self.subTest(endpoint=name, media_type=media_type):
                    response = self.client.post(
                        reverse(name, args=args), json.dumps(body), content_type="application/json",
                    )
                    self._assert_quiet(response, before)

    def test_searching_titles_to_silence_finds_only_your_own(self):
        own = Item.objects.create(
            source="manual", media_type="movie", media_id="v-movie", title=f"{SECRET} of mine",
        )
        Movie.objects.create(user=self.visitor, item=own, status="Planning")
        Item.objects.create(
            source="tmdb", media_type="movie", media_id="77", title=f"{SECRET} from a provider",
        )

        page = self.client.get(reverse("search_notification_items"), {"q": SECRET})

        self.assertContains(page, "of mine")
        self.assertContains(page, "from a provider")
        self.assertNotContains(page, f"{SECRET} book")
        self.assertNotContains(page, f"{SECRET} movie")


class PagesWithoutAnIdTests(TwoPeopleTestCase):
    """Library pages, searches and downloads list only the viewer's own titles."""

    def test_pages_and_downloads(self):
        paths = [
            reverse("export_csv"), reverse("export_portable"), reverse("statistics_export"),
            reverse("home"), reverse("statistics"), reverse("history"), reverse("lists"),
            reverse("notifications"), "/api/v1/lists/", "/api/v1/collection/",
            "/api/v1/podcasts/shows/", "/api/v1/statistics/", "/api/v1/calendar/",
        ]
        for media_type in ("movie", "book", "tv", "music", "podcast"):
            paths.append(reverse("medialist", args=[media_type]))
            paths.append(f"/api/v1/media/{media_type}/")
        for path in paths:
            for query in ({}, {"search": SECRET, "q": SECRET}):
                with self.subTest(path=path, query=query):
                    response = self.client.get(path, query, follow=True)
                    self.assertEqual(response.status_code, 200)
                    said = (
                        b"".join(response.streaming_content)
                        if response.streaming else response.content
                    ).decode(errors="replace")
                    if query:
                        # The page may repeat the search itself back.
                        for item in self.items.values():
                            self.assertNotIn(item.title.lower(), said.lower())
                    else:
                        self.assertNotIn(SECRET.lower(), said.lower())


class SameAnswerAsUnknownTests(TwoPeopleTestCase):
    """A hidden title must not be told apart from one that does not exist."""

    def _same(self, hidden, unknown, *, method="get", data=None):
        answers = [
            getattr(self.client, method)(path, data or {}, content_type="application/json")
            if method != "get"
            else self.client.get(path)
            for path in (hidden, unknown)
        ]
        self.assertEqual([answer.status_code for answer in answers], [404, 404])
        if hidden.startswith("/api/"):
            self.assertEqual(answers[0].json(), answers[1].json())

    def test_api_and_web_addresses(self):
        for media_type in ("movie", "book", "tv", "podcast"):
            media_id = self.items[media_type].media_id
            for template in (
                "/api/v1/media/{0}/manual/{1}/",
                "/api/v1/media/{0}/manual/{1}/detail/",
                "/details/manual/{0}/{1}/x",
                "/track_modal/manual/{0}/{1}",
            ):
                with self.subTest(route=template, media_type=media_type):
                    self._same(
                        template.format(media_type, media_id),
                        template.format(media_type, "no-such-title"),
                    )

    def test_item_and_show_ids(self):
        for path in ("/podcast/show/{}/episodes/", "/api/v1/podcasts/shows/{}/"):
            with self.subTest(path=path):
                self._same(path.format(self.show.pk), path.format(UNKNOWN_ID))


class StillSharedTests(TwoPeopleTestCase):
    """What people share on purpose, or already have, keeps opening."""

    def assertOpens(self, media_type="book", *, client=None):  # noqa: N802
        item = self.items[media_type]
        response = (client or self.client).get(
            f"/details/manual/{media_type}/{item.media_id}/x", follow=True,
        )
        self.assertContains(response, item.title)

    def assertHidden(self, media_type="book"):  # noqa: N802
        item = self.items[media_type]
        response = self.client.get(
            f"/details/manual/{media_type}/{item.media_id}/x", follow=True,
        )
        self.assertEqual(response.status_code, 404)

    def test_the_maker_opens_every_title(self):
        self.client.force_login(self.maker)
        for media_type in ("movie", "book", "tv", "podcast"):
            with self.subTest(media_type=media_type):
                self.assertOpens(media_type)

    def test_someone_who_tracks_the_same_title_opens_it(self):
        Book.objects.create(user=self.visitor, item=self.items["book"], status="Planning")
        self.assertOpens()

    def test_a_copy_in_your_collection_opens_it(self):
        CollectionEntry.objects.create(user=self.visitor, item=self.items["book"])
        self.assertOpens()

    def _list(self, **fields):
        shared = CustomList.objects.create(name="Shared", owner=self.maker, **fields)
        CustomListItem.objects.create(custom_list=shared, item=self.items["book"])
        return shared

    def test_a_private_list_does_not_open_it(self):
        self._list(visibility="private")
        self.assertHidden()

    def test_lists_shared_with_the_visitor(self):
        for relation in ("viewers", "collaborators"):
            with self.subTest(relation=relation):
                shared = self._list(visibility="private")
                self.assertHidden()
                getattr(shared, relation).add(self.visitor)
                self.assertOpens()
                shared.delete()

    def test_public_and_unlisted_lists(self):
        for visibility in ("public", "unlisted"):
            with self.subTest(visibility=visibility):
                shared = self._list(visibility=visibility)
                self.assertOpens()
                page = self.client.get(reverse("list_detail", args=[shared.pk]))
                self.assertContains(page, self.items["book"].title)
                shared.delete()

    def test_one_listed_episode_does_not_open_the_show(self):
        shared = CustomList.objects.create(name="Pilots", owner=self.maker, visibility="public")
        CustomListItem.objects.create(custom_list=shared, item=self.items["episode"])
        can_open = manual_access.can_open_manual_title

        self.assertTrue(can_open(self.visitor, "episode", "m-show", 1, 1))
        self.assertFalse(can_open(self.visitor, "season", "m-show", 1))
        self.assertFalse(can_open(self.visitor, "tv", "m-show"))

    def test_a_watch_together_invitation_opens_it_until_declined(self):
        invite = SharedWatch.objects.create(
            sender=self.maker, recipient=self.visitor, item=self.items["movie"],
            entry_type="movie", entry_id=self.movie.pk, status="Completed",
        )
        self.assertTrue(manual_access.can_open_item(self.visitor, self.items["movie"]))
        invite.state = SharedWatch.State.DECLINED
        invite.save()
        self.assertFalse(manual_access.can_open_item(self.visitor, self.items["movie"]))

    def test_provider_titles_stay_open_to_everyone(self):
        item = Item.objects.create(source="tmdb", media_type="movie", media_id="603", title="Public")
        Movie.objects.create(user=self.maker, item=item, status="Completed")

        self.assertTrue(manual_access.can_open_item(self.visitor, item))
        self.assertEqual(manual_access.openable_item_ids(self.visitor, [item.pk]), [item.pk])
        self.assertFalse(
            manual_access.address_is_hidden(
                self.visitor, {"source": "tmdb", "media_type": "movie", "media_id": "603"},
            ),
        )

    def test_a_bulk_selection_of_your_own_titles_costs_one_query(self):
        own = [
            Item.objects.create(
                source="manual", media_type="book", media_id=f"v-{number}", title="Mine",
            )
            for number in range(5)
        ]
        Book.objects.bulk_create(
            Book(user=self.visitor, item=item, status="Planning") for item in own
        )
        ids = [item.pk for item in own]

        with self.assertNumQueries(1):
            self.assertEqual(manual_access.openable_item_ids(self.visitor, ids), ids)
        self.assertEqual(
            manual_access.openable_item_ids(self.visitor, [*ids, self.items["book"].pk]), ids,
        )


class ImportedManualRowsTests(TwoPeopleTestCase):
    """A spreadsheet row that names someone else's id gets a title of its own."""

    def _import(self, media_id="m-book", title="My Own Notebook"):
        csv = (
            "media_id,source,media_type,title,image,season_number,episode_number,"
            "score,status,notes,start_date,end_date,progress\n"
            f"{media_id},manual,book,{title},https://example.com/v.jpg,,,,Planning,,,,0\n"
        )
        YamtrackImporter(BytesIO(csv.encode()), self.visitor, "new").import_data()
        return Book.objects.filter(user=self.visitor).select_related("item")

    def test_the_row_becomes_a_separate_title_once(self):
        before = self.links()
        first = self._import().get().item
        again = self._import().get().item

        self.assertEqual(first, again)
        self.assertEqual(first.title, "My Own Notebook")
        self.assertNotEqual(first.media_id, "m-book")
        self.assertEqual(self.links(), before)

    def test_an_unused_id_is_kept(self):
        self.assertEqual(self._import(media_id="fresh-id").get().item.media_id, "fresh-id")
