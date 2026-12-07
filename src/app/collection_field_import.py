"""Shared resolution of imported collection columns onto custom fields.

Importers hand this module the columns they could not map onto a built-in
``CollectionEntry`` attribute. It reuses a field the user already has, or
creates one in the "Imported collection fields" group, and records a
``CollectionFieldSource`` mapping so later runs of the same import reuse the
same row even after the user renames or moves it.

Two rules shape everything here:

A column that has a stable identity in its source (a CLZ user-defined field's
uuid) is mapped under that identity rather than its name, and never shares a
destination with another column of the same export.

* nothing is silently lost. A value that cannot live in the resolved field's
  type is preserved verbatim in a source-qualified text companion field and
  reported as a conflict.
* an existing field is never retyped and its select options are never
  rewritten. Only ``media_types`` is widened, because a field that does not
  cover the incoming media type would never render.
"""

import json
import logging
import unicodedata
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from hashlib import blake2s

from django.db import transaction

from app.models import (
    CollectionField,
    CollectionFieldGroup,
    CollectionFieldSource,
    CollectionFieldType,
)

logger = logging.getLogger(__name__)

IMPORTED_GROUP_NAME = "Imported collection fields"
MAX_LABEL_LENGTH = 100
MAX_SOURCE_KEY_LENGTH = 200

# A column is only turned into a select when it looks like a controlled
# vocabulary rather than free text: few distinct values, each seen more
# than once, all short.
MAX_SELECT_OPTIONS = 20
MIN_SELECT_REPETITION = 2
# ISBN-10 and up: a digit run this long names something, it is not a quantity.
MIN_IDENTIFIER_DIGITS = 10
MAX_SELECT_OPTION_LENGTH = 50

_TRUE_TOKENS = frozenset({"true", "yes", "y", "on", "x", "✓", "checked"})
_FALSE_TOKENS = frozenset({"false", "no", "n", "off", "", "unchecked"})
# Digits alone cannot decide checkbox vs number, so they only count once an
# alphabetic boolean token has already appeared in the column.
_AMBIGUOUS_TRUE = frozenset({"1"})
_AMBIGUOUS_FALSE = frozenset({"0"})

_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d")


def normalize_label(label):
    """Return a comparison key for a field label.

    Folds Unicode form and case, and collapses whitespace and separator
    punctuation, so "Story Arc", "story_arc" and "STORY-ARC" all match.
    """
    text = unicodedata.normalize("NFKC", str(label or "")).casefold()
    collapsed = []
    previous_separator = False
    for char in text:
        if char.isalnum():
            collapsed.append(char)
            previous_separator = False
        elif not previous_separator:
            collapsed.append(" ")
            previous_separator = True
    return "".join(collapsed).strip()


def normalize_source_key(key):
    """Return the stable per-source column key stored in the mapping table."""
    normalized = normalize_label(key)[:MAX_SOURCE_KEY_LENGTH]
    return normalized or "column"


def stable_suffix(text):
    """Return a short deterministic suffix used to disambiguate labels."""
    return blake2s(text.encode("utf-8"), digest_size=3).hexdigest()


def _truncate_label(label, suffix=""):
    """Fit *label* (plus an optional suffix) inside the label column."""
    budget = MAX_LABEL_LENGTH - len(suffix)
    text = label[:budget].rstrip()
    return f"{text}{suffix}"


def _serialize(value):
    """Return a reversible string for a structured value."""
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _clean(value):
    """Return the trimmed text form of a raw column value."""
    if value is None:
        return ""
    return _serialize(value).strip()


def _parse_bool(text):
    """Return True/False for a boolean token, or None when it is not one."""
    lowered = text.casefold()
    if lowered in _TRUE_TOKENS:
        return True
    if lowered in _FALSE_TOKENS:
        return False
    return None


def _parse_number(text):
    """Return a float for a plainly numeric token, or None.

    Identifier-shaped values (leading zeros, long digit runs, grouping,
    currency, ranges) stay text so barcodes and issue numbers survive the
    round trip. A float cannot hold a 16 digit barcode exactly.
    """
    candidate = text.replace(" ", "")
    if not candidate:
        return None
    if candidate.isdigit() and len(candidate) >= MIN_IDENTIFIER_DIGITS:
        return None
    body = candidate.removeprefix("-").removeprefix("+")
    if body.startswith("0") and len(body) > 1 and not body.startswith("0."):
        return None
    try:
        return float(candidate)
    except ValueError:
        return None


def _parse_year_first_date(text):
    """Return an ISO date string for an unambiguous date, or None.

    Only year-first formats are accepted. ``03/04/2020`` could be March or
    April depending on locale, so it is preserved as text instead.
    """
    candidate = text.split("T")[0].split(" ")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(candidate, fmt).date().isoformat()  # noqa: DTZ007
        except ValueError:
            continue
    return None


def infer_field_type(values):
    """Infer a field type from every value in a column.

    Anything mixed, ambiguous or unrepresentable falls back to text, which
    can hold any value losslessly.
    """
    count = 0
    boolean = number = date = True
    saw_alphabetic = False
    distinct = set()
    select = True
    for value in values:
        text = _clean(value)
        if not text:
            continue
        count += 1
        if text.casefold() not in _AMBIGUOUS_TRUE | _AMBIGUOUS_FALSE:
            saw_alphabetic = True
            boolean = boolean and _parse_bool(text) is not None
        number = number and _parse_number(text) is not None
        date = date and _parse_year_first_date(text) is not None
        if select:
            distinct.add(text)
            if (
                len(distinct) > MAX_SELECT_OPTIONS
                or len(text) > MAX_SELECT_OPTION_LENGTH
            ):
                select = False
                distinct.clear()
    if not count:
        return CollectionFieldType.TEXT, []
    if boolean and saw_alphabetic:
        return CollectionFieldType.CHECKBOX, []
    if number:
        return CollectionFieldType.NUMBER, []
    if date:
        return CollectionFieldType.DATE, []
    if select and count >= len(distinct) * MIN_SELECT_REPETITION:
        return CollectionFieldType.SELECT, sorted(distinct)
    return CollectionFieldType.TEXT, []


@dataclass
class ImportColumn:
    """One unmapped column from a source export."""

    key: str
    label: str
    values: list
    media_types: list
    # The source's own stable id for this column. It must contain ":", which a
    # normalized column name never does.
    identity: str = ""
    # With an identity: the column's name, when it alone has that name, so a
    # mapping saved under the name can be taken over.
    name: str = ""


@dataclass
class FieldConflict:
    """A value that could not be stored in its resolved field's type."""

    source_label: str
    field_label: str
    value: str

    def __str__(self):
        """Return the message shown in the import summary."""
        return (
            f"{self.source_label}: {self.value!r} does not fit "
            f"'{self.field_label}', kept as text."
        )


@dataclass
class ResolverReport:
    """Summary of what a resolver did, for the import result."""

    created_fields: list = dataclass_field(default_factory=list)
    reused_fields: list = dataclass_field(default_factory=list)
    conflicts: list = dataclass_field(default_factory=list)
    notes: list = dataclass_field(default_factory=list)

    def messages(self):
        """Return deduplicated human-readable lines for the import summary."""
        lines = []
        if self.created_fields:
            lines.append(
                f"Created {len(self.created_fields)} collection field(s): "
                + ", ".join(sorted(self.created_fields)),
            )
        if self.reused_fields:
            lines.append(
                f"Reused {len(self.reused_fields)} existing collection field(s): "
                + ", ".join(sorted(self.reused_fields)),
            )
        lines.extend(self.notes)
        lines.extend(str(conflict) for conflict in self.conflicts)
        return list(dict.fromkeys(lines))


class ImportedFieldResolver:
    """Resolve a source's columns onto a user's custom collection fields."""

    def __init__(self, user, source, import_run=None):
        """Store the import identity the resolved mappings are recorded under."""
        self.user = user
        self.source = source
        self.import_run = import_run
        self.report = ResolverReport()
        self._by_key = {}
        self._fallback_by_key = {}
        self._columns = {}
        # Field ids taken during this run: all of them, and those held by a
        # column with an identity.
        self._claimed = set()
        self._identity_claimed = set()
        self._group = None

    # -- schema ---------------------------------------------------------

    def prepare(self, columns):
        """Resolve every column to a field, creating what is missing.

        Runs in one transaction so a failure cannot leave half a schema
        behind, and so a concurrent run of the same import cannot end up
        with duplicate definitions.
        """
        with transaction.atomic():
            # Saved identities claim their fields first, then plain names, so
            # the outcome does not depend on the order of the columns.
            for column in columns:
                mapping = column.identity and self._mapping(column.identity)
                if mapping:
                    self._claim(mapping.field, identity=True)
            for column in sorted(
                columns,
                key=lambda column: (bool(column.identity), column.identity),
            ):
                self._columns[column.key] = column
                self._by_key[column.key] = self._resolve_column(column)
        return self._by_key

    def register(self, key, field):
        """Bind a column key to a field the caller resolved itself.

        Used by the native import, which already knows each field's type
        from the export's schema row and does not need it inferred.
        """
        self._by_key[key] = field

    def _get_group(self):
        """Return (creating if needed) the group imported fields land in."""
        if self._group is None:
            self._group, _ = CollectionFieldGroup.objects.get_or_create(
                user=self.user,
                name=IMPORTED_GROUP_NAME,
                defaults={
                    "position": CollectionFieldGroup.objects.filter(
                        user=self.user,
                    ).count(),
                },
            )
        return self._group

    def _mapping(self, source_key):
        """Return the saved mapping for *source_key*, if any."""
        return (
            CollectionFieldSource.objects.select_related("field")
            .filter(user=self.user, source=self.source, source_key=source_key)
            .first()
        )

    def _claim(self, field, *, identity):
        """Record that a column of this run writes to *field*."""
        self._claimed.add(field.id)
        if identity:
            self._identity_claimed.add(field.id)

    def _is_free(self, field, column):
        """Return whether *column* may take *field* without sharing it."""
        if not column.identity:
            return field.id not in self._identity_claimed
        return field.id not in self._claimed and not (
            CollectionFieldSource.objects.filter(
                user=self.user,
                source=self.source,
                field=field,
                source_key__contains=":",
            ).exists()
        )

    def _resolve_column(self, column):
        """Return the CollectionField that *column* should be written to."""
        source_key = column.identity or normalize_source_key(column.key)
        name_key = normalize_source_key(column.name) if column.name else ""

        mapping = self._mapping(source_key)
        # A saved identity is final. A saved name can since have been taken by
        # a column with an identity, and then no longer belongs to this one.
        if mapping and (column.identity or self._is_free(mapping.field, column)):
            return self._reuse(mapping.field, column)

        previous = self._mapping(name_key) if name_key else None
        if previous and self._is_free(previous.field, column):
            # Saved under the name by an earlier version or a CSV export: keep
            # the field and its provenance.
            self._record_mapping(
                source_key,
                column,
                previous.field,
                created=previous.created_field,
                previous=previous,
            )
            return self._reuse(previous.field, column)

        field_type, options = infer_field_type(column.values)
        existing = self._match_by_label(column)
        if existing:
            self._record_mapping(source_key, column, existing, created=False)
            self._record_name(name_key, column, existing, created=False)
            return self._reuse(existing, column)

        created = CollectionField.objects.create(
            group=self._get_group(),
            label=self._unique_label(column.label, column.identity),
            field_type=field_type,
            options=options,
            media_types=list(column.media_types),
            position=CollectionField.objects.filter(
                group__user=self.user,
            ).count(),
        )
        self._claim(created, identity=bool(column.identity))
        self._record_mapping(source_key, column, created, created=True)
        self._record_name(name_key, column, created, created=True)
        self.report.created_fields.append(created.label)
        if column.identity and created.label != _truncate_label(column.label.strip()):
            self.report.notes.append(
                f"'{column.label}' is already another field, so these values "
                f"went to '{created.label}'.",
            )
        logger.info(
            "Created collection field %r for %s column %r",
            created.label,
            self.source,
            column.label,
        )
        return created

    def _reuse(self, field, column):
        """Claim and report an existing *field* for *column*."""
        self._claim(field, identity=bool(column.identity))
        self._widen_media_types(field, column.media_types)
        self.report.reused_fields.append(field.label)
        return field

    def _match_by_label(self, column):
        """Return a free field whose label normalizes to the column's."""
        target = normalize_label(column.label)
        if not target:
            return None
        for candidate in CollectionField.objects.filter(group__user=self.user):
            if normalize_label(candidate.label) == target and self._is_free(
                candidate,
                column,
            ):
                return candidate
        return None

    def _unique_label(self, label, identity=""):
        """Return a label that no existing field of this user already uses."""
        base = _truncate_label(str(label or "").strip() or "Imported field")
        taken = {
            normalize_label(existing)
            for existing in CollectionField.objects.filter(
                group__user=self.user,
            ).values_list("label", flat=True)
        }
        candidate = base
        # Deterministic rather than a counter, so a re-run of the same import
        # against the same clash produces the same label.
        seed = identity or f"{self.source}:{label}"
        while normalize_label(candidate) in taken:
            candidate = _truncate_label(base, f" ({stable_suffix(seed)})")
            seed = f"{seed}+"
        return candidate

    def _widen_media_types(self, field, media_types):
        """Add any missing media types so the field renders for this import."""
        missing = [
            media_type
            for media_type in media_types
            if media_type not in field.media_types
        ]
        if not missing:
            return
        field.media_types = [*field.media_types, *missing]
        field.save(update_fields=["media_types", "updated_at"])

    def _record_name(self, name_key, column, field, *, created):
        """Also map the name, so a CSV export of the column finds the field."""
        if name_key and not self._mapping(name_key):
            self._record_mapping(name_key, column, field, created=created)

    def _record_mapping(
        self,
        source_key,
        column,
        field,
        *,
        created,
        previous=None,
    ):
        """Persist the source-column-to-field mapping and its provenance."""
        CollectionFieldSource.objects.update_or_create(
            user=self.user,
            source=self.source,
            source_key=source_key,
            defaults={
                "source_label": str(column.label or "")[:MAX_SOURCE_KEY_LENGTH],
                "field": field,
                "created_field": created,
                "created_by_import_run": previous.created_by_import_run
                if previous
                else self.import_run,
            },
        )

    # -- values ---------------------------------------------------------

    def build_values(self, row, media_type, base_values=None):
        """Return ``custom_field_values`` for one source row.

        *row* maps prepared column keys to raw values. Values that do not fit
        the resolved field are diverted to a source-qualified text field
        rather than dropped.
        """
        values = dict(base_values or {})
        for key, raw in row.items():
            field = self._by_key.get(key)
            if field is None:
                continue
            if media_type not in field.media_types:
                continue
            stored, ok = self._coerce(field, raw)
            if ok:
                if stored is None:
                    values.pop(str(field.id), None)
                else:
                    values[str(field.id)] = stored
                continue
            fallback = self._fallback_field(key, field, media_type)
            values[str(fallback.id)] = _clean(raw)
            column = self._columns.get(key)
            self.report.conflicts.append(
                FieldConflict(
                    source_label=column.label if column and column.identity else key,
                    field_label=field.label,
                    value=_clean(raw),
                ),
            )
        return values

    def _coerce(self, field, raw):
        """Return ``(stored_value, fits)`` for *raw* under *field*'s type."""
        text = _clean(raw)
        if field.field_type == CollectionFieldType.CHECKBOX:
            parsed = _parse_bool(text)
            if parsed is None:
                return None, False
            return parsed, True
        if not text:
            return None, True
        if field.field_type == CollectionFieldType.NUMBER:
            parsed = _parse_number(text)
            if parsed is None:
                return None, False
            return parsed, True
        if field.field_type == CollectionFieldType.DATE:
            parsed = _parse_year_first_date(text)
            if parsed is None:
                return None, False
            return parsed, True
        if field.field_type == CollectionFieldType.SELECT:
            if text not in field.options:
                return None, False
            return text, True
        return text, True

    def _fallback_field(self, key, field, media_type):
        """Return the text field holding values *field*'s type cannot store."""
        cached = self._fallback_by_key.get(key)
        if cached is not None:
            self._widen_media_types(cached, [media_type])
            return cached

        source = self._columns.get(key)
        column = ImportColumn(
            key=f"{key}::text",
            label=_truncate_label(field.label, f" ({self.source})"),
            values=[],
            media_types=[media_type],
        )
        if source and source.identity:
            column.identity = f"{source.identity}:text"
            column.name = f"{source.name}::text" if source.name else ""
        with transaction.atomic():
            fallback = self._resolve_column(column)
        self._fallback_by_key[key] = fallback
        return fallback
