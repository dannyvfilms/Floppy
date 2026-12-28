"""Tell runs that stamped every row they made from the ones before that (#2627)."""

from django.db import migrations, models

from app.migration_operations import AddFieldIfNotExists


class Migration(migrations.Migration):
    dependencies = [("integrations", "0082_vestigo")]

    operations = [
        # Existing runs get False, new ones True.
        AddFieldIfNotExists(
            model_name="importrun",
            name="rows_stamped",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AlterField(
            model_name="importrun",
            name="rows_stamped",
            field=models.BooleanField(default=True, editable=False),
        ),
    ]
