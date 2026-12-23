from django.db import migrations, models

from app.migration_operations import AddFieldIfNotExists


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0159_custom_rating_scales"),
    ]

    operations = [
        AddFieldIfNotExists(
            model_name="user",
            name="metadata_field_preferences",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
