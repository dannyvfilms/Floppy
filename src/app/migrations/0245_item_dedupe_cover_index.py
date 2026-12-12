from django.db import migrations, models

from app.migration_operations import AddIndexIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0244_item_video_format"),
    ]

    operations = [
        AddIndexIfNotExists(
            model_name="item",
            index=models.Index(
                fields=[
                    "media_type",
                    "media_id",
                    "season_number",
                    "episode_number",
                    "episode_order",
                    "source",
                    "library_media_type",
                ],
                name="app_item_dedupe_cover_idx",
            ),
        ),
    ]

    def apply(self, project_state, schema_editor, collect_sql=False):
        """Avoid a whole-database FK scan for an index-only SQLite change."""
        connection = schema_editor.connection
        if connection.vendor == "sqlite" and not collect_sql:
            check_constraints = connection.check_constraints

            def skip_check(*args, **kwargs):
                connection.check_constraints = check_constraints
                return None

            # CREATE INDEX changes neither rows nor foreign keys. Django's
            # schema-editor exit otherwise checks every table in the database,
            # keeping the new index and migration record uncommitted for the
            # whole scan.
            connection.check_constraints = skip_check
        return super().apply(project_state, schema_editor, collect_sql)
