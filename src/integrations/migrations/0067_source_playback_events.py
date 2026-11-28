"""Create source playback event, reference decision, and restored archive models."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

from app.migration_operations import (
    AddConstraintIfNotExists,
    AddIndexIfNotExists,
    CreateModelIfNotExists,
)


class Migration(migrations.Migration):
    """Add provenance tables for server playback events and portable restores."""

    dependencies = [
        ("app", "0235_provider_independent_identity_schema"),
        ("integrations", "0066_jellyfin_multiple_connections"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        CreateModelIfNotExists(
            name="PlaybackReferenceDecision",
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
                ("status", models.CharField(max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "reference",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="integrations.externalreference",
                    ),
                ),
                (
                    "target_item",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="app.item",
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="SourcePlaybackEvent",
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
                ("provider", models.CharField(max_length=32)),
                ("account_key", models.CharField(max_length=255)),
                ("server_key", models.CharField(max_length=255)),
                ("event_id", models.CharField(blank=True, max_length=255)),
                ("delivery_id", models.CharField(blank=True, max_length=64)),
                ("occurred_at", models.DateTimeField(null=True)),
                ("duration_seconds", models.PositiveIntegerField(null=True)),
                ("candidate_provider", models.CharField(blank=True, max_length=20)),
                ("candidate_series", models.CharField(blank=True, max_length=500)),
                ("status", models.CharField(default="pending", max_length=12)),
                ("original_play_id", models.BigIntegerField(null=True)),
                ("deleted_at", models.DateTimeField(null=True)),
                (
                    "anime_play",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="source_event",
                        to="app.anime",
                    ),
                ),
                (
                    "episode_play",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="source_event",
                        to="app.episode",
                    ),
                ),
                (
                    "movie_play",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="source_event",
                        to="app.movieplay",
                    ),
                ),
                (
                    "reference",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.RESTRICT,
                        to="integrations.externalreference",
                    ),
                ),
                (
                    "source_item",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="app.item",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        CreateModelIfNotExists(
            name="RestoredPlaybackObservation",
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
                ("media_type", models.CharField(max_length=10)),
                ("digest", models.CharField(max_length=64)),
                ("data", models.JSONField()),
                (
                    "source_identity",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="app.floppyidentity",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        AddIndexIfNotExists(
            model_name="sourceplaybackevent",
            index=models.Index(
                fields=["user", "provider", "account_key", "server_key", "status"],
                name="source_playback_pending_idx",
            ),
        ),
        AddIndexIfNotExists(
            model_name="sourceplaybackevent",
            index=models.Index(
                fields=["candidate_provider", "candidate_series", "status"],
                name="source_playback_candidate_idx",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="sourceplaybackevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("event_id", ""), _negated=True),
                fields=("user", "provider", "account_key", "server_key", "event_id"),
                name="source_playback_event_once",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="sourceplaybackevent",
            constraint=models.UniqueConstraint(
                condition=models.Q(("delivery_id", ""), _negated=True),
                fields=(
                    "user",
                    "provider",
                    "account_key",
                    "server_key",
                    "delivery_id",
                ),
                name="source_playback_delivery_once",
            ),
        ),
        AddConstraintIfNotExists(
            model_name="restoredplaybackobservation",
            constraint=models.UniqueConstraint(
                fields=("user", "digest"),
                name="restored_user_playback_observation",
            ),
        ),
    ]
