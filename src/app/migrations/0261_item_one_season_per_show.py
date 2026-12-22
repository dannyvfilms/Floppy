"""Refuse a second copy of a TV season under its other library bucket.

0260 merged the seasons stored under both "tv" and "season". This index keeps
them merged. Grouped anime and custom episode orders are not covered: they are
separate records of their own.
"""

from django.db import migrations, models

from app.migration_operations import AddConstraintIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0260_merge_split_seasons"),
    ]

    operations = [
        AddConstraintIfNotExists(
            model_name="item",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("episode_order__isnull", True),
                    ("library_media_type__in", ("season", "tv")),
                    ("media_type", "season"),
                ),
                fields=("media_id", "source", "season_number"),
                name="unique_item_one_season_per_show",
            ),
        ),
    ]
