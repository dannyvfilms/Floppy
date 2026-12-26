"""Text matching that ignores capitals and accents: "ultima" finds "Última".

SQLite's LIKE only ignores the case of plain a-z letters, and neither database
ignores accents. Every free-text search a person types into uses the ``folded``
transform, ``title__folded__contains=query``, which folds the stored value and
the query the same way. ``fold_text`` (Python), the ``Folded`` transform (SQL)
and ``frontend/ui/foldText.mjs`` must agree.

Only the Latin, Greek and Cyrillic combining marks are dropped. Marks that
spell a different letter, such as the voicing marks in Japanese, stay.
"""

import re
import unicodedata

from django.db.models import CharField, TextField, Transform

SQLITE_FUNCTION = "floppy_fold"
_ACCENTS = re.compile("[\u0300-\u036f]")


def fold_text(value):
    """Return ``value`` lower-cased and without accents; None stays None."""
    if value is None:
        return None
    text = str(value)
    if text.isascii():
        return text.lower()
    return _ACCENTS.sub("", unicodedata.normalize("NFKD", text)).lower()


@CharField.register_lookup
@TextField.register_lookup
class Folded(Transform):
    """SQL counterpart of ``fold_text``, applied to both sides of a lookup."""

    lookup_name = "folded"
    bilateral = True
    # Registered on every SQLite connection by config.sqlite_backend.
    function = SQLITE_FUNCTION

    def as_postgresql(self, compiler, connection, **extra_context):
        """Fold with built-in functions, so no extension has to be installed."""
        return super().as_sql(
            compiler,
            connection,
            template=(
                "LOWER(REGEXP_REPLACE(NORMALIZE((%(expressions)s)::text, NFKD),"
                r" '[\u0300-\u036f]', '', 'g'))"
            ),
            **extra_context,
        )
