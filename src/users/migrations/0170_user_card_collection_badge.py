from django.db import migrations, models

from app.migration_operations import AddFieldIfNotExists


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0169_user_import_media_types"),
    ]

    operations = [
        AddFieldIfNotExists(
            model_name="user",
            name="card_collection_badge",
            field=models.BooleanField(
                default=False,
                help_text="Show collection instead of status in the top-left of media cards",
            ),
        ),
    ]
