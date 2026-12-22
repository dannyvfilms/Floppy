"""Refuse a second copy of a show, season or episode under another bucket.

0260 merged the copies. This index keeps them merged. Grouped anime and custom
episode orders are not covered: they are separate records of their own.
"""

from django.db import migrations, models
from django.db.models.functions import Coalesce

from app.migration_operations import AddConstraintIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0260_merge_split_show_items"),
    ]

    operations = [
        AddConstraintIfNotExists(
            model_name="item",
            constraint=models.UniqueConstraint(
                models.F("media_id"),
                models.F("source"),
                models.F("media_type"),
                Coalesce("season_number", -1),
                Coalesce("episode_number", -1),
                condition=models.Q(
                    ("episode_order__isnull", True),
                    ("media_type__in", ("tv", "season", "episode")),
                    models.Q(("library_media_type", "anime"), _negated=True),
                ),
                name="unique_item_one_copy_per_show",
            ),
        ),
    ]
