from django.db import migrations, models

from app.migration_operations import AddConstraintIfNotExists, AddFieldIfNotExists


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0277_recheck_youtube_games_not_found"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("users", "0171_statistics_activity_view_reading"),
    ]

    operations = [
        AddFieldIfNotExists(
            model_name="user",
            name="discover_language_mode",
            field=models.CharField(
                choices=[
                    ("all", "All languages"),
                    ("prefer", "Prefer selected"),
                    ("only", "Only selected"),
                ],
                default="all",
                help_text="How Discover treats movie and TV suggestions by language",
                max_length=10,
            ),
        ),
        AddFieldIfNotExists(
            model_name="user",
            name="discover_languages",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="ISO 639-1 codes selected for Discover suggestions",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="user",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("discover_language_mode__in", ["all", "prefer", "only"])
                ),
                name="discover_language_mode_valid",
            ),
        ),
    ]
