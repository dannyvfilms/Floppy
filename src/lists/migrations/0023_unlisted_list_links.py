"""Give every unlisted list without a link of its own a random one.

Its number no longer opens an unlisted list for other people, so a list from
before that rule needs an address its owner can pass on. Links someone chose
are kept. Undoing this keeps the links: they opened the list before too.
"""

import secrets

from django.db import migrations


def give_links(apps, schema_editor):
    """Fill the empty links, one row at a time because each is different."""
    custom_list = apps.get_model("lists", "CustomList")
    rows = custom_list.objects.filter(visibility="unlisted", public_slug="")
    for pk in list(rows.values_list("pk", flat=True)):
        rows.filter(pk=pk).update(public_slug=f"u{secrets.token_hex(16)}")


class Migration(migrations.Migration):
    dependencies = [
        ("lists", "0022_customlist_cover_image"),
    ]

    operations = [
        migrations.RunPython(give_links, migrations.RunPython.noop),
    ]
