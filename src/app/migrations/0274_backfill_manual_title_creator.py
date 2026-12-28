"""Record who made each existing manual title, as far as it can be known."""

from django.db import migrations
from django.db.models import OuterRef, Subquery

TRACKERS = (
    ("movie", "Movie", "user"),
    ("tv", "TV", "user"),
    ("season", "Season", "user"),
    ("episode", "Episode", "related_season__user"),
    ("anime", "Anime", "user"),
    ("manga", "Manga", "user"),
    ("game", "Game", "user"),
    ("book", "Book", "user"),
    ("comic", "Comic", "user"),
    ("comicissue", "ComicIssue", "user"),
    ("boardgame", "BoardGame", "user"),
    ("music", "Music", "user"),
)


def _fill(rows, holders, owner):
    """Name the owner of the oldest holding row that is still there."""
    first = holders.order_by("pk").values(owner)[:1]
    rows.filter(created_by=None).update(created_by=Subquery(first))


def backfill(apps, schema_editor):
    """The first person who added a title and still has it counts as its maker."""
    db = schema_editor.connection.alias

    def rows(name):
        return apps.get_model("app", name).objects.using(db)

    manual = rows("Item").filter(source="manual")
    for media_type, model, owner in TRACKERS:
        _fill(
            manual.filter(media_type=media_type),
            rows(model).filter(item=OuterRef("pk")),
            owner,
        )
    _fill(manual, rows("CollectionEntry").filter(item=OuterRef("pk")), "user")
    _fill(
        rows("PodcastShow").filter(source="manual"),
        rows("PodcastShowTracker").filter(show=OuterRef("pk")),
        "user",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0273_manual_title_creator_and_item_overrides"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
