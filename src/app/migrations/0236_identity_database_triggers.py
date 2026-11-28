"""Install SQLite and PostgreSQL guards for switched trackers, published UUIDs, and manual watches."""

from django.db import migrations

# A personal episode order identifies the parent by show_id. The child can
# have a different provider or series ID.
SEASON_MISMATCH = """
    EXISTS (
        SELECT 1 FROM app_tv tv
        JOIN app_item show_item ON show_item.id = tv.item_id
        WHERE tv.id = NEW.related_tv_id AND tv.provider_switch_origin_id IS NOT NULL
        AND NOT EXISTS (
            SELECT 1 FROM app_item child
            LEFT JOIN app_episodeorder ord ON ord.id = child.episode_order_id
            WHERE child.id = NEW.item_id AND tv.user_id = NEW.user_id
              AND child.media_type = 'season'
              AND ((child.episode_order_id IS NULL AND child.source = show_item.source
                    AND child.media_id = show_item.media_id)
                   OR ord.show_id = tv.item_id)
        )
    )
"""

EPISODE_MISMATCH = """
    EXISTS (
        SELECT 1 FROM app_season s
        JOIN app_tv tv ON tv.id = s.related_tv_id
        JOIN app_item season_item ON season_item.id = s.item_id
        WHERE s.id = NEW.related_season_id
          AND (tv.provider_switch_origin_id IS NOT NULL OR s.provider_switch_origin_id IS NOT NULL)
          AND NOT EXISTS (
              SELECT 1 FROM app_item child WHERE child.id = NEW.item_id
                AND child.media_type = 'episode' AND child.source = season_item.source
                AND child.media_id = season_item.media_id
                AND child.season_number = season_item.season_number
                AND (child.episode_order_id = season_item.episode_order_id
                     OR (child.episode_order_id IS NULL AND season_item.episode_order_id IS NULL))
          )
    )
"""

SWITCH_ERROR = "provider_switch_stale_address"
IDENTITY_IMMUTABLE_ERROR = "Published identity addresses are immutable"
MANUAL_WATCH_ERROR = "immutable manual watch address"

ANIME_FORMATS = (
    "('movie','anime','tv','tv series','ova','ona','special','tv special','music','cm','pv')"
)
ORIGIN = (
    "kind",
    "original_item_id",
    "original_title",
    "source",
    "media_id",
    "media_type",
    "library_media_type",
    "season_number",
    "episode_number",
    "provider_episode_id",
    "order_key",
    "order_revision",
    "order_series_id",
)
MANUAL_WATCH_TABLES = ("app_movieplay", "app_episode", "app_anime")


def eligible(row):
    """Return SQL predicate for Items eligible to receive a permanent Floppy UUID."""
    return (
        f"({row}.media_type IN ('movie','tv','season','episode') OR "
        f"({row}.media_type='anime' AND LOWER(TRIM({row}.format)) IN {ANIME_FORMATS}))"
    )


def _insert(vendor, row, from_where):
    uuid_sql = (
        "gen_random_uuid()"
        if vendor == "postgresql"
        else (
            "lower(hex(randomblob(4)) || hex(randomblob(2)) || '4' || "
            "substr(hex(randomblob(2)), 2) || substr('89ab', (random() & 3) + 1, 1) || "
            "substr(hex(randomblob(2)), 2) || hex(randomblob(6)))"
        )
    )

    def order(field):
        return (
            f"COALESCE((SELECT o.{field} FROM app_episodeorder o "
            f"WHERE o.id = {row}.episode_order_id), '')"
        )

    return f"""INSERT INTO app_floppyidentity
        (id, item_id, {", ".join(ORIGIN)}, has_relationships)
        SELECT {uuid_sql}, {row}.id,
          CASE WHEN {row}.media_type = 'anime' AND lower(trim({row}.format)) = 'movie' THEN 'movie'
               WHEN {row}.media_type IN ('tv', 'anime') THEN 'show' ELSE {row}.media_type END,
          {row}.id, {row}.title, {row}.source, {row}.media_id, {row}.media_type,
          {row}.library_media_type, {row}.season_number, {row}.episode_number,
          {row}.provider_episode_id, {order("key")}, {order("revision")}, {order("series_id")}, FALSE
        {from_where} AND {eligible(row)}
        AND NOT EXISTS (SELECT 1 FROM app_floppyidentity f WHERE f.item_id = {row}.id)
        ON CONFLICT (item_id) DO NOTHING"""


def _guard_specs(vendor):
    distinct = "IS NOT" if vendor == "sqlite" else "IS DISTINCT FROM"
    for table, columns, mismatch in (
        ("app_season", "item_id, related_tv_id, user_id", SEASON_MISMATCH),
        ("app_episode", "item_id, related_season_id", EPISODE_MISMATCH),
    ):
        name = f"{table}_provider_switch_address"
        yield (
            table,
            name,
            name,
            ((f"{name}_ins", "INSERT"), (f"{name}_upd", f"UPDATE OF {columns}")),
            mismatch,
            SWITCH_ERROR,
        )
    for table in ("app_tv", "app_season", "app_episode"):
        name = f"{table}_provider_switch_origin"
        yield (
            table,
            name,
            name,
            ((f"{name}_upd", "UPDATE OF provider_switch_origin_id"),),
            (
                "OLD.provider_switch_origin_id IS NOT NULL AND "
                "(NEW.provider_switch_origin_id IS NULL "
                "OR OLD.provider_switch_origin_id <> NEW.provider_switch_origin_id)"
            ),
            SWITCH_ERROR,
        )
    immutable = " OR ".join(
        f"NEW.{col} {distinct} OLD.{col}" for col in ("id", *ORIGIN)
    )
    yield (
        "app_floppyidentity",
        "floppy_identity_immutable",
        "floppy_preserve_identity",
        (("floppy_identity_immutable", "UPDATE"),),
        f"({immutable}) OR (NEW.item_id IS NOT NULL AND NEW.item_id {distinct} OLD.item_id)",
        IDENTITY_IMMUTABLE_ERROR,
    )
    protected = ("addressed_identity_id", "selected_edition_id")
    changed = " OR ".join(
        f"(OLD.{field} IS NOT NULL AND NEW.{field} {distinct} OLD.{field})"
        for field in protected
    )
    for table in MANUAL_WATCH_TABLES:
        name = f"{table}_manual_watch_address"
        yield (
            table,
            name,
            name,
            ((name, f"UPDATE OF {', '.join(protected)}"),),
            changed,
            MANUAL_WATCH_ERROR,
        )


def _install_guard(schema_editor, vendor, table, name, func, events, condition, error):
    if vendor == "sqlite":
        for trigger_name, event in events:
            schema_editor.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
            schema_editor.execute(
                f"CREATE TRIGGER IF NOT EXISTS {trigger_name} BEFORE {event} ON {table} "
                f"WHEN {condition} BEGIN SELECT RAISE(ABORT, '{error}'); END",
            )
    else:
        event = " OR ".join(clause for _, clause in events)
        schema_editor.execute(
            f"CREATE OR REPLACE FUNCTION {func}() RETURNS trigger LANGUAGE plpgsql AS $$ "
            f"BEGIN IF {condition} THEN RAISE EXCEPTION '{error}' "
            "USING ERRCODE = '23514'; END IF; RETURN NEW; END; $$",
        )
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
        schema_editor.execute(
            f"CREATE TRIGGER {name} BEFORE {event} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {func}()",
        )


def _uninstall_guard(schema_editor, vendor, table, name, func, events):
    if vendor == "sqlite":
        for trigger_name, _ in events:
            schema_editor.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    else:
        schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
        schema_editor.execute(f"DROP FUNCTION IF EXISTS {func}()")


def install(apps, schema_editor):
    """Install equivalent identity, switch, and manual-watch triggers on both engines."""
    vendor = schema_editor.connection.vendor
    if vendor not in ("sqlite", "postgresql"):
        msg = f"Unsupported catalog database {vendor}"
        raise NotImplementedError(msg)

    for spec in _guard_specs(vendor):
        _install_guard(schema_editor, vendor, *spec)

    register = _insert(vendor, "NEW", "WHERE 1=1")
    if vendor == "sqlite":
        for suffix, change in (
            ("insert", "INSERT"),
            ("type", "UPDATE OF media_type, format"),
        ):
            schema_editor.execute(f"DROP TRIGGER IF EXISTS floppy_identity_{suffix}")
            schema_editor.execute(
                f"CREATE TRIGGER IF NOT EXISTS floppy_identity_{suffix} "
                f"AFTER {change} ON app_item WHEN {eligible('NEW')} "
                f"BEGIN {register}; END"
            )
        schema_editor.execute("DROP TRIGGER IF EXISTS floppy_identity_detach")
        schema_editor.execute(
            "CREATE TRIGGER IF NOT EXISTS floppy_identity_detach "
            "BEFORE DELETE ON app_item "
            "BEGIN UPDATE app_floppyidentity SET item_id=NULL WHERE item_id=OLD.id; END"
        )
    else:
        schema_editor.execute(
            f"CREATE OR REPLACE FUNCTION floppy_register_identity() RETURNS trigger AS $$ "
            f"BEGIN {register}; RETURN NEW; END; $$ LANGUAGE plpgsql"
        )
        schema_editor.execute("DROP TRIGGER IF EXISTS floppy_identity_insert ON app_item")
        schema_editor.execute(
            "CREATE TRIGGER floppy_identity_insert AFTER INSERT OR UPDATE OF media_type, format "
            "ON app_item FOR EACH ROW EXECUTE FUNCTION floppy_register_identity()"
        )
        schema_editor.execute(
            "CREATE OR REPLACE FUNCTION floppy_detach_identity() RETURNS trigger AS $$ "
            "BEGIN UPDATE app_floppyidentity SET item_id=NULL WHERE item_id=OLD.id; "
            "RETURN OLD; END; $$ LANGUAGE plpgsql"
        )
        schema_editor.execute("DROP TRIGGER IF EXISTS floppy_identity_detach ON app_item")
        schema_editor.execute(
            "CREATE TRIGGER floppy_identity_detach BEFORE DELETE ON app_item "
            "FOR EACH ROW EXECUTE FUNCTION floppy_detach_identity()"
        )


def uninstall(apps, schema_editor):
    """Remove all database guards cleanly before reversing schema columns or tables."""
    vendor = schema_editor.connection.vendor
    if vendor == "sqlite":
        for suffix in ("insert", "type", "detach"):
            schema_editor.execute(f"DROP TRIGGER IF EXISTS floppy_identity_{suffix}")
    else:
        for name in ("floppy_identity_insert", "floppy_identity_detach"):
            schema_editor.execute(f"DROP TRIGGER IF EXISTS {name} ON app_item")
        for func in ("floppy_register_identity", "floppy_detach_identity"):
            schema_editor.execute(f"DROP FUNCTION IF EXISTS {func}()")

    for table, name, func, events, _, _ in _guard_specs(vendor):
        _uninstall_guard(schema_editor, vendor, table, name, func, events)


class Migration(migrations.Migration):
    """Install database triggers after schema columns exist and before backfill."""

    dependencies = [("app", "0235_provider_independent_identity_schema")]
    operations = [migrations.RunPython(install, uninstall)]
