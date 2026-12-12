from django.db import migrations, models

from app.migration_operations import AddIndexIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0073_jellyfin_movie_unplayed_mark"),
    ]

    operations = [
        AddIndexIfNotExists(
            model_name="importrun",
            index=models.Index(
                fields=["status", "source"],
                name="integration_status_source_idx",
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

            connection.check_constraints = skip_check
        return super().apply(project_state, schema_editor, collect_sql)
