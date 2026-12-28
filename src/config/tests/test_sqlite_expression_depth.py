"""Long lookups must fit SQLite's limit on expression depth (#2646)."""

from django.db.models import Q, prefetch_related_objects
from django.test import TestCase

from app.models import AlbumArtist, Artist


class SQLiteExpressionDepthTests(TestCase):
    """More than 1000 related rows or filter terms still query."""

    COUNT = 1100

    def test_foreign_key_prefetch(self):
        artists = Artist.objects.bulk_create(
            [Artist(name=f"Artist {index}") for index in range(self.COUNT)],
        )
        credits_ = [AlbumArtist(artist_id=artist.pk) for artist in artists]

        with self.assertNumQueries(1):
            prefetch_related_objects(credits_, "artist")

        self.assertEqual(credits_[-1].artist.name, f"Artist {self.COUNT - 1}")

    def test_long_or_and_negated_chains(self):
        Artist.objects.bulk_create([Artist(name="Wanted"), Artist(name="Other")])
        names = Q(name="Wanted")
        for index in range(self.COUNT):
            names |= Q(name=f"Missing {index}")

        matched = Artist.objects.filter(names).values_list("name", flat=True)
        rest = Artist.objects.exclude(names).values_list("name", flat=True)

        self.assertEqual(list(matched), ["Wanted"])
        self.assertEqual(list(rest), ["Other"])
