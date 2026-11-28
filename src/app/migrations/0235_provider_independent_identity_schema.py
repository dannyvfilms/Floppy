"""Create provider-independent identity, evidence, and display metadata schema."""

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

from app.migration_operations import (
    AddConstraintIfNotExists,
    AddFieldIfNotExists,
    AddIndexIfNotExists,
    CreateModelIfNotExists,
)


class Migration(migrations.Migration):
    """Install tables, columns, indexes, and constraints before trigger guards."""


    dependencies = [
        ("app", "0234_videoplay_sources"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        CreateModelIfNotExists(
            name="EpisodeEvidenceManifest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("provider", models.CharField(max_length=20)),
                ("series_id", models.CharField(max_length=500)),
                ("library_bucket", models.CharField(blank=True, max_length=32)),
                ("season_number", models.PositiveIntegerField()),
                ("subject", models.CharField(max_length=80)),
                ("issuer", models.CharField(max_length=64)),
                ("order_key", models.CharField(blank=True, max_length=64)),
                ("edition", models.CharField(blank=True, max_length=64)),
                ("kind", models.CharField(max_length=12)),
                ("reported_kind", models.CharField(max_length=12)),
                ("server_key", models.CharField(blank=True, max_length=64)),
                ("account_key", models.CharField(blank=True, max_length=64)),
                ("scope_key", models.CharField(max_length=64)),
                ("revision", models.CharField(max_length=64)),
                ("started_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("valid", models.BooleanField()),
                ("current", models.BooleanField(default=False)),
                ("reported_current", models.BooleanField(default=False)),
                (
                    "owner",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="EpisodeEvidence",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("entity_type", models.CharField(max_length=12)),
                ("native_id", models.CharField(blank=True, max_length=64)),
                ("episode_number", models.PositiveIntegerField(null=True)),
                ("cross_ids", models.JSONField(default=dict)),
                ("digest", models.CharField(max_length=64)),
                (
                    "manifest",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="observations",
                        to="app.episodeevidencemanifest",
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="FloppyIdentity",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("kind", models.CharField(max_length=10)),
                ("original_item_id", models.BigIntegerField()),
                ("original_title", models.TextField(blank=True)),
                ("source", models.CharField(max_length=20)),
                ("media_id", models.CharField(max_length=500)),
                ("media_type", models.CharField(max_length=10)),
                ("library_media_type", models.CharField(max_length=10)),
                ("season_number", models.PositiveIntegerField(null=True)),
                ("episode_number", models.PositiveIntegerField(null=True)),
                ("provider_episode_id", models.CharField(blank=True, max_length=255)),
                ("order_key", models.CharField(blank=True, max_length=255)),
                ("order_revision", models.CharField(blank=True, max_length=64)),
                ("order_series_id", models.CharField(blank=True, max_length=500)),
                ("has_relationships", models.BooleanField(default=False)),
                (
                    "item",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="floppy_identity",
                        to="app.item",
                    ),
                ),
                (
                    "shared_group",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="shared_members",
                        to="app.floppyidentity",
                    ),
                ),
            ],
            options={
                "permissions": [
                    (
                        "manage_floppy_catalog",
                        "Manage shared Floppy catalog relationships",
                    )
                ],
            },
        ),
        CreateModelIfNotExists(
            name="FloppyIdentityDecision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("actor_original_id", models.BigIntegerField(null=True)),
                ("family", models.CharField(max_length=8)),
                ("linked", models.BooleanField()),
                ("current", models.BooleanField(default=True)),
                ("origin", models.CharField(default="manual", max_length=16)),
                ("evidence", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "actor",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "left",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="left_decisions",
                        to="app.floppyidentity",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "right",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="right_decisions",
                        to="app.floppyidentity",
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="FloppyIdentityMembership",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "group",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="personal_members",
                        to="app.floppyidentity",
                    ),
                ),
                (
                    "identity",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="personal_memberships",
                        to="app.floppyidentity",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="MetadataObservation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "provider",
                    models.CharField(
                        choices=[
                            ("tmdb", "The Movie Database"),
                            ("tvdb", "TheTVDB"),
                            ("mal", "MyAnimeList"),
                            ("mangaupdates", "MangaUpdates"),
                            ("mangabaka", "MangaBaka"),
                            ("igdb", "Internet Game Database"),
                            ("imdb", "IMDb"),
                            ("openlibrary", "Open Library"),
                            ("hardcover", "Hardcover"),
                            ("googlebooks", "Google Books"),
                            ("comicvine", "Comic Vine"),
                            ("gcd", "Grand Comics Database"),
                            ("bgg", "BoardGameGeek"),
                            ("musicbrainz", "MusicBrainz"),
                            ("pocketcasts", "Pocket Casts"),
                            ("gpodder", "GPodder"),
                            ("podcastindex", "Podcast Index"),
                            ("audiobookshelf", "Audiobookshelf"),
                            ("storyteller", "Storyteller"),
                            ("plex", "Plex"),
                            ("manual", "Manual"),
                            ("youtube", "YouTube"),
                        ],
                        max_length=20,
                    ),
                ),
                (
                    "requested_language",
                    models.CharField(blank=True, default="", max_length=35),
                ),
                ("fields", models.JSONField(blank=True, default=dict)),
                ("ratings", models.JSONField(blank=True, default=dict)),
                (
                    "observed_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                (
                    "item",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="metadata_observations",
                        to="app.item",
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="MetadataFieldOverride",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("field", models.CharField(max_length=40)),
                ("value", models.JSONField(blank=True)),
                (
                    "identity",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="metadata_field_overrides",
                        to="app.floppyidentity",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="metadata_field_overrides",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        AddFieldIfNotExists(
            model_name="item",
            name="imdb_rating_match",
            field=models.CharField(
                blank=True,
                help_text="How the rated IMDb episode was selected: provider or position",
                max_length=16,
                null=True,
            ),
        ),
        AddFieldIfNotExists(
            model_name="item",
            name="imdb_rating_tconst",
            field=models.CharField(
                blank=True,
                help_text="IMDb title whose aggregate episode rating is displayed",
                max_length=32,
                null=True,
            ),
        ),
        *[
            AddFieldIfNotExists(
                model_name=model,
                name="provider_switch_origin",
                field=models.ForeignKey(
                    blank=True,
                    editable=False,
                    null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="+",
                    to="app.item",
                ),
            )
            for model in ("episode", "season", "tv")
        ],
        *[
            AddFieldIfNotExists(
                model_name=model,
                name=field_name,
                field=models.ForeignKey(
                    blank=True,
                    editable=False,
                    null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="+",
                    to="app.floppyidentity",
                ),
            )
            for model in ("episode", "movieplay", "anime")
            for field_name in ("addressed_identity", "selected_edition")
        ],
        AddFieldIfNotExists(
            model_name="anime",
            name="watch_operation_id",
            field=models.UUIDField(blank=True, editable=False, null=True, unique=True),
        ),
        *[
            AddFieldIfNotExists(
                model_name=model,
                name="portable_play_id",
                field=models.UUIDField(
                    blank=True, db_index=True, editable=False, null=True
                ),
            )
            for model in ("episode", "anime")
        ],
        AddFieldIfNotExists(
            model_name="movie",
            name="portable_tracker_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        AddIndexIfNotExists(
            model_name="episodeevidencemanifest",
            index=models.Index(
                fields=["provider", "series_id", "current"],
                name="episode_evidence_series_idx",
            ),
        ),
        AddIndexIfNotExists(
            model_name="episodeevidence",
            index=models.Index(
                fields=["manifest", "episode_number"],
                name="episode_evidence_position_idx",
            ),
        ),
        AddIndexIfNotExists(
            model_name="episodeevidence",
            index=models.Index(
                fields=["native_id", "entity_type"],
                name="episode_evidence_native_idx",
            ),
        ),
        AddIndexIfNotExists(
            model_name="floppyidentity",
            index=models.Index(
                fields=[
                    "source",
                    "media_type",
                    "media_id",
                    "season_number",
                    "episode_number",
                ],
                name="floppy_id_source_addr",
            ),
        ),
        AddIndexIfNotExists(
            model_name="floppyidentitymembership",
            index=models.Index(
                fields=["owner", "group"], name="floppy_id_owner_group"
            ),
        ),
        AddConstraintIfNotExists(
            model_name="episodeevidencemanifest",
            constraint=models.UniqueConstraint(
                fields=("scope_key", "revision"),
                name="episode_evidence_revision_unique",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="episodeevidencemanifest",
            constraint=models.UniqueConstraint(
                condition=models.Q(("current", True)),
                fields=("scope_key",),
                name="episode_evidence_current_unique",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="episodeevidencemanifest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("kind", "provider"),
                        ("owner__isnull", True),
                        ("reported_kind", "provider"),
                    ),
                    models.Q(
                        ("kind__in", ["server", "restored"]),
                        ("owner__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="episode_evidence_owner_scope",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="episodeevidence",
            constraint=models.UniqueConstraint(
                fields=("manifest", "digest"),
                name="episode_evidence_row_unique",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="episodeevidence",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("entity_type", "episode"),
                        ("episode_number__isnull", False),
                    ),
                    models.Q(
                        ("entity_type", "season"),
                        ("episode_number__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="episode_evidence_typed_address",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="floppyidentitydecision",
            constraint=models.CheckConstraint(
                condition=models.Q(("left", models.F("right")), _negated=True),
                name="floppy_identity_distinct_pair",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="floppyidentitydecision",
            constraint=models.UniqueConstraint(
                condition=models.Q(("current", True), ("owner__isnull", True)),
                fields=("left", "right", "family"),
                name="floppy_id_shared_decision",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="floppyidentitydecision",
            constraint=models.UniqueConstraint(
                condition=models.Q(("current", True), ("owner__isnull", False)),
                fields=("owner", "left", "right", "family"),
                name="floppy_id_owner_decision",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="floppyidentitymembership",
            constraint=models.UniqueConstraint(
                fields=("owner", "identity"),
                name="floppy_identity_personal_member",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="metadataobservation",
            constraint=models.UniqueConstraint(
                fields=("item", "provider", "requested_language"),
                name="unique_item_metadata_observation",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="metadatafieldoverride",
            constraint=models.UniqueConstraint(
                fields=("user", "identity", "field"),
                name="unique_user_identity_field_override",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="movie",
            constraint=models.UniqueConstraint(
                fields=("user", "portable_tracker_id"),
                name="movie_owner_portable_tracker",
            ),
        ),
    ]
