import json

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.template import Context
from django.test import TestCase

from app import favorites
from app.models import Item, ItemTag, MediaTypes, Movie, Sources, Tag
from users.templatetags.ui_tags import _resolve_favorite_item, rating_chip


class FavoriteServiceTest(TestCase):
    """Favorites are a lazily created reserved user tag."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="favorites", password="12345",
        )
        self.other = get_user_model().objects.create_user(
            username="other", password="12345",
        )
        self.item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )

    def test_no_favorites_tag_before_first_favorite(self):
        """Rendering a rating surface or visiting tags does not create the tag."""
        self.assertIsNone(favorites.favorite_tag(self.user))
        self.assertFalse(favorites.is_favorite(self.user, self.item))
        self.assertEqual(Tag.objects.filter(user=self.user).count(), 0)

    def test_first_favorite_creates_the_reserved_tag(self):
        """The tag appears on the first successful favorite only."""
        favorited = favorites.toggle_favorite(self.user, self.item)
        self.assertTrue(favorited)

        tag = favorites.favorite_tag(self.user)
        self.assertIsNotNone(tag)
        self.assertEqual(tag.kind, Tag.Kind.FAVORITES)
        self.assertEqual(tag.name, "Favorites")
        self.assertTrue(favorites.is_favorite(self.user, self.item))

    def test_repeated_actions_reuse_one_tag(self):
        """Idempotent ensure and toggling never duplicate the reserved tag."""
        favorites.set_favorite(self.user, self.item, True)
        favorites.set_favorite(self.user, self.item, True)
        favorites.toggle_favorite(self.user, self.item)
        favorites.toggle_favorite(self.user, self.item)

        self.assertEqual(
            Tag.objects.filter(user=self.user, kind=Tag.Kind.FAVORITES).count(),
            1,
        )
        self.assertEqual(
            ItemTag.objects.filter(tag__user=self.user, item=self.item).count(),
            1,
        )

    def test_removing_last_assignment_keeps_the_tag(self):
        """Removing the favorite leaves the visible tag in place."""
        favorites.set_favorite(self.user, self.item, True)
        favorites.set_favorite(self.user, self.item, False)

        self.assertFalse(favorites.is_favorite(self.user, self.item))
        self.assertIsNotNone(favorites.favorite_tag(self.user))

    def test_deleting_the_tag_returns_to_the_unused_state(self):
        """Explicit deletion clears membership and the next favorite recreates it."""
        favorites.set_favorite(self.user, self.item, True)
        old_tag = favorites.favorite_tag(self.user)
        old_tag.delete()

        self.assertFalse(favorites.is_favorite(self.user, self.item))
        self.assertIsNone(favorites.favorite_tag(self.user))

        favorites.set_favorite(self.user, self.item, True)
        new_tag = favorites.favorite_tag(self.user)
        self.assertNotEqual(new_tag.pk, old_tag.pk)
        self.assertTrue(favorites.is_favorite(self.user, self.item))

    def test_ordinary_tag_named_favorites_is_not_reclassified(self):
        """A plain "Favorites" tag stays ordinary; the reserved tag gets a new name."""
        ordinary = Tag.objects.create(user=self.user, name="Favorites")
        ItemTag.objects.create(tag=ordinary, item=self.item)

        favorites.set_favorite(self.user, self.item, True)

        ordinary.refresh_from_db()
        reserved = favorites.favorite_tag(self.user)
        self.assertEqual(ordinary.kind, "")
        self.assertEqual(reserved.name, "Favorites 2")
        self.assertTrue(favorites.is_favorite(self.user, self.item))

    def test_case_insensitive_name_collision_uses_next_name(self):
        """Existing "favorites" keeps its identity too."""
        ordinary = Tag.objects.create(user=self.user, name="favorites")
        favorites.set_favorite(self.user, self.item, True)

        ordinary.refresh_from_db()
        self.assertEqual(ordinary.kind, "")
        self.assertEqual(favorites.favorite_tag(self.user).name, "Favorites 2")

    def test_users_are_isolated(self):
        """One user's favorite never changes another user's state."""
        favorites.set_favorite(self.user, self.item, True)

        self.assertTrue(favorites.is_favorite(self.user, self.item))
        self.assertFalse(favorites.is_favorite(self.other, self.item))
        self.assertIsNone(favorites.favorite_tag(self.other))

    def test_reserved_tag_is_unique_per_user(self):
        """The database rejects a second reserved tag for the same user."""
        Tag.objects.create(user=self.user, name="Favorites", kind=Tag.Kind.FAVORITES)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tag.objects.create(
                user=self.user, name="Other favorites", kind=Tag.Kind.FAVORITES,
            )

    def test_favorite_state_is_independent_of_the_score(self):
        """Tag membership and the track score never write each other."""
        movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status="Completed",
            score=7.5,
        )
        favorites.set_favorite(self.user, self.item, True)
        movie.refresh_from_db()
        self.assertEqual(movie.score, 7.5)

        movie.score = None
        movie.save(update_fields=["score"])
        self.assertTrue(favorites.is_favorite(self.user, self.item))

        favorites.set_favorite(self.user, self.item, False)
        self.assertIsNone(Movie.objects.get(pk=movie.pk).score)

    def test_detail_metadata_resolves_to_its_stored_item(self):
        """Detail pages pass provider metadata, not the Item itself."""
        resolved = _resolve_favorite_item(
            {
                "media_id": self.item.media_id,
                "source": self.item.source,
                "media_type": self.item.media_type,
            },
        )
        self.assertEqual(resolved, self.item)

    def test_grouped_anime_metadata_resolves_to_the_tv_row(self):
        """A grouped anime show is a TV item in the anime library bucket."""
        show = Item.objects.create(
            media_id="9400001",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.ANIME.value,
            title="Grouped Show",
        )
        resolved = _resolve_favorite_item(
            {
                "media_id": show.media_id,
                "source": show.source,
                "media_type": MediaTypes.ANIME.value,
            },
        )
        self.assertEqual(resolved, show)

    def test_rating_chip_exposes_the_heart_only_with_a_favorite_item(self):
        """The shared chip props carry the item id and current heart state."""
        movie = Movie.objects.create(
            item=self.item,
            user=self.user,
            status="Completed",
        )
        context = Context({"user": self.user, "csrf_token": "token"})

        plain = rating_chip(context, instance=movie, media_type="movie", post_url="/rate")
        self.assertNotIn("favoriteItemId", plain)

        favorites.set_favorite(self.user, self.item, True)
        with_heart = rating_chip(
            context,
            instance=movie,
            media_type="movie",
            post_url="/rate",
            favorite_item=self.item,
        )
        self.assertIn(f'"favoriteItemId": {self.item.pk}', with_heart)
        self.assertIn('"favorited": true', with_heart)
        self.assertIn('"favoriteUrl"', with_heart)


class FavoriteIdentityTest(TestCase):
    """A favorite keeps its identity across seasons and export/import."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="identity", password="12345",
        )

    def test_season_lookup_uses_the_season_number(self):
        """Seasons of one show share a media id; the season number picks the row."""
        one, two = (
            Item.objects.create(
                media_id="1396",
                source=Sources.TMDB.value,
                media_type=MediaTypes.SEASON.value,
                title="Breaking Bad",
                season_number=number,
            )
            for number in (1, 2)
        )
        base = {"media_id": "1396", "source": "tmdb", "media_type": "season"}
        self.assertEqual(_resolve_favorite_item({**base, "season_number": 2}), two)
        self.assertEqual(_resolve_favorite_item({**base, "season_number": 1}), one)
        self.assertIsNone(_resolve_favorite_item(base))

    def test_export_marks_the_reserved_tag_and_import_restores_it(self):
        """A renamed favorites tag round-trips as the favorite, not as a plain tag."""
        from integrations.exports import _build_item_tags_map
        from integrations.imports.yamtrack import YamtrackImporter

        item = Item.objects.create(
            media_id="603",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="The Matrix",
        )
        favorites.set_favorite(self.user, item, True)
        Tag.objects.filter(user=self.user, kind=Tag.Kind.FAVORITES).update(name="Faves")
        ItemTag.objects.create(tag=Tag.objects.create(user=self.user, name="Sci-fi"), item=item)
        exported = _build_item_tags_map(self.user)[item.id]
        self.assertIn({"kind": "favorites", "name": "Faves"}, exported)
        self.assertIn("Sci-fi", exported)

        fresh = get_user_model().objects.create_user(username="fresh", password="12345")
        importer = YamtrackImporter.__new__(YamtrackImporter)
        importer.user = fresh
        importer._apply_item_tags(item, json.dumps(exported))
        self.assertTrue(favorites.is_favorite(fresh, item))
        self.assertEqual(
            sorted(Tag.objects.filter(user=fresh).values_list("name", flat=True)),
            ["Favorites", "Sci-fi"],
        )
