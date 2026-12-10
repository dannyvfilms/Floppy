from django.db import migrations, models

from app.migration_operations import AddFieldIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0160_metadata_field_preferences"),
    ]

    operations = [
        AddFieldIfNotExists(
            model_name="user",
            name="show_library_progress_controls",
            field=models.BooleanField(
                default=False,
                help_text="Show quick -/+ progress buttons under TV and Season cards on library pages",
            ),
        ),
    ]
