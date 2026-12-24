"""Hints for SQLite's planner, which has no statistics about this database.

Given an indexed ``media_type`` or ``source`` filter beside a short list of item
ids, it picks the type index and reads every item of that type: hundreds of
megabytes to check a few hundred titles. Wrapping the column in an expression
takes that index off the table, so the id list drives the query. A ``user_id``
filter beside item ids is the same mistake: it walks all of the user's rows.
"""

from django.db.models import ExpressionWrapper, F, IntegerField, Value
from django.db.models.functions import Concat


def off_index(column: str):
    """Return ``column`` as a text expression that no index can answer."""
    return Concat(F(column), Value(""))


def off_index_int(column: str):
    """Return integer ``column`` as an expression that no index can answer."""
    return ExpressionWrapper(F(column) + 0, output_field=IntegerField())
