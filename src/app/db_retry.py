"""Retry helpers for transient SQLite database errors."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import connections, models, transaction
from django.db.utils import IntegrityError, OperationalError

from app import db_diagnostics

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable

LOCK_ERROR_SIGNALS = (
    "database is locked",
    "database table is locked",
    "database file is locked",
)

DISK_IO_ERROR_SIGNALS = (
    "disk i/o error",
    "disk i/o",
    "i/o error",
    "unable to open database file",
    "readonly database",
)


def is_lock_error(error: BaseException) -> bool:
    """Return True if the OperationalError was caused by a SQLite lock."""
    message = str(error).lower()
    return any(signal in message for signal in LOCK_ERROR_SIGNALS)


def is_contention_error(error: BaseException) -> bool:
    """Recognize transient SQLite locks and PostgreSQL transaction conflicts."""
    if is_lock_error(error):
        return True
    current = error
    while current is not None:
        if getattr(current, "sqlstate", None) in {"40P01", "40001", "55P03"}:
            return True
        current = current.__cause__
    return False


def is_disk_io_error(error: BaseException) -> bool:
    """Return True if the OperationalError was caused by a disk I/O error."""
    message = str(error).lower()
    return any(signal in message for signal in DISK_IO_ERROR_SIGNALS)


def is_retryable_error(error: BaseException) -> bool:
    """Return True if the OperationalError is retryable."""
    return is_lock_error(error) or is_disk_io_error(error)


def _error_type(error: BaseException) -> str:
    return "disk I/O" if is_disk_io_error(error) else "lock"


@dataclass(slots=True)
class RetryableDatabaseOutcome:
    """Result wrapper for retryable database work."""

    value: Any
    deferred: bool = False


def run_retryable_db_operation(
    operation: Callable[[], Any],
    *,
    mode: str = "required",
    fallback: Any = None,
    operation_name: str = "database operation",
    operation_logger: logging.Logger | None = None,
    max_retries: int = 5,
    base_delay: float = 0.1,
    backoff: float = 2.0,
    on_deferred: Callable[[OperationalError], None] | None = None,
    retry_postgres_contention: bool = False,
) -> RetryableDatabaseOutcome:
    """Retry transient SQLite failures and explicitly replayable PostgreSQL transactions."""
    if mode not in {"required", "best_effort"}:
        msg = f"Unsupported retryable database mode: {mode}"
        raise ValueError(msg)

    active_logger = operation_logger or logger
    attempt = 0

    while True:
        try:
            return RetryableDatabaseOutcome(operation(), deferred=False)
        except OperationalError as error:
            if not (
                is_retryable_error(error)
                or (retry_postgres_contention and is_contention_error(error))
            ):
                raise

            db_diagnostics.report_database_error(error, operation=operation_name)

            if attempt >= max_retries:
                if mode != "best_effort":
                    raise

                if on_deferred is not None:
                    on_deferred(error)

                active_logger.warning(
                    "Deferring best-effort %s after %s %s error attempts",
                    operation_name,
                    attempt + 1,
                    _error_type(error),
                )
                value = fallback() if callable(fallback) else fallback
                return RetryableDatabaseOutcome(value, deferred=True)

            sleep_for = base_delay * (backoff**attempt)
            active_logger.warning(
                ("Retrying %s after %s error (attempt %s/%s, sleeping %.2fs)"),
                operation_name,
                _error_type(error),
                attempt + 1,
                max_retries,
                sleep_for,
            )
            time.sleep(sleep_for)
            attempt += 1


# How long an optional save may wait for SQLite's writer. Long enough for a
# writer that is just committing, short enough that nobody notices.
BRIEF_WRITER_WAIT_MS = 50


class _ReadRequest:
    """What one page load has learned about SQLite's writer."""

    __slots__ = ("after_response", "writer_busy")

    def __init__(self):
        self.writer_busy = False
        self.after_response = []


_read_request: ContextVar[_ReadRequest | None] = ContextVar(
    "floppy_read_request", default=None
)


@contextmanager
def read_request():
    """Mark the work in this block as a page load (a GET or HEAD request).

    A page load must not wait for SQLite's single writer to save something it
    could serve without. Saves wrapped in :func:`optional_save` read this.
    Tasks and commands never set it, so they keep the full wait.
    """
    state = _ReadRequest()
    token = _read_request.set(state)
    try:
        yield state
    finally:
        _read_request.reset(token)


def after_response(callback) -> None:
    """Run ``callback`` once this page load's response has been sent.

    For a save the page does not need to render. Outside a page load it runs
    at once.
    """
    state = _read_request.get()
    if state is None:
        callback()
    else:
        state.after_response.append(callback)


def run_after_response(state_callbacks) -> None:
    """Run callbacks queued by :func:`after_response`, one failing alone."""
    for callback in state_callbacks:
        try:
            callback()
        except Exception:
            logger.exception("after-response save failed")


def in_read_request() -> bool:
    """Return whether the current work is a page load."""
    return _read_request.get() is not None


@contextmanager
def brief_writer_wait(milliseconds: int = BRIEF_WRITER_WAIT_MS, *, using="default"):
    """Let writes in this block give up quickly when SQLite's writer is busy.

    Lowers ``busy_timeout`` on this thread's connection and puts the previous
    value back afterwards. The connection is reused by later requests
    (``CONN_MAX_AGE``), so a leaked short timeout would make ordinary writes
    fail fast; if the value cannot be restored the connection is closed.
    A write that gives up raises the usual "database is locked"
    ``OperationalError``. No-op on PostgreSQL, and inside a transaction that
    already holds the write lock there is nothing left to wait for.
    """
    connection = connections[using]
    if connection.vendor != "sqlite":
        yield
        return

    with connection.cursor() as cursor:
        cursor.execute("PRAGMA busy_timeout")
        previous = int(cursor.fetchone()[0])
        cursor.execute(f"PRAGMA busy_timeout={int(milliseconds)}")
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute(f"PRAGMA busy_timeout={previous}")
        except Exception:
            connection.close()
            raise


@contextmanager
def optional_save(*, using="default"):
    """Wrap a save the caller can do without, such as a derived cache row.

    On a page load the save waits only briefly for a busy writer and then
    raises a lock error the caller must treat as "not saved". Once one save
    in a page load has given up, the rest do not wait at all, so a page with
    many rows pays the brief wait once. Anywhere else this changes nothing.
    """
    state = _read_request.get()
    if state is None:
        yield
        return
    wait_ms = 0 if state.writer_busy else BRIEF_WRITER_WAIT_MS
    try:
        with brief_writer_wait(wait_ms, using=using):
            yield
    except OperationalError as error:
        if is_lock_error(error):
            state.writer_busy = True
        raise


def _describe_conflicting_row(manager, lookup: dict, defaults: dict) -> str:
    """Best-effort diagnostic lookup of the row holding a conflicting unique key.

    For logging only. Never raises — this must not affect the
    swallow-and-continue behavior callers depend on.

    We don't know the model's unique-constraint field set generically (this
    helper is shared across many models/lookups), so we probe using the
    scalar (non-dict/list, non-model-instance) values present in `lookup`
    and `defaults` — these are exactly the values involved in the failed
    write, and together are sufficient to find the pre-existing row that
    actually matches the real unique index (using `defaults` alone is too
    broad — e.g. for ItemProviderLink's `unique_provider_lookup` constraint
    it would match any row sharing `provider_media_id`, regardless of
    `season_number` or `provider_media_type`, which both live in `lookup`).

    Model-instance values (e.g. `lookup["item"]`) are deliberately excluded
    from the probe: a cross-key conflict is, by definition, a row that
    matches on the *other* fields but differs on exactly that kind of
    identity field — including it would filter out the very row we're
    trying to find.
    """
    try:
        model_field_names = {f.name for f in manager.model._meta.get_fields()}
        probe = {
            key: value
            for key, value in {**defaults, **lookup}.items()
            if key in model_field_names
            and not isinstance(value, dict | list | models.Model)
        }
        if not probe:
            return "unknown (no probeable scalar fields in lookup/defaults)"
        rows = list(manager.filter(**probe)[:3])
    except Exception:
        return "unknown (probe query failed)"

    if not rows:
        return "unknown (no existing row matches the attempted lookup/defaults)"
    return "; ".join(f"pk={row.pk} {row!r}" for row in rows)


def update_or_create_race_safe(manager, *, defaults: dict, **lookup):
    """update_or_create with retry/fallback for SQLite IntegrityError scenarios.

    Two failure modes are handled:

    1. Race condition: two concurrent workers both see no row, both try INSERT.
       The loser gets IntegrityError.  Wrapping in atomic() (savepoint) lets
       the retry's GET find the now-existing row and run UPDATE instead.

    2. Cross-key conflict: the lookup key and the unique constraint key differ
       (e.g. same provider_media_id already linked to a *different* item).
       GET finds nothing, INSERT fails, and the retry also fails.  In this
       case we return (None, False) so the caller can continue rather than crash.
    """
    try:
        with transaction.atomic():
            return manager.update_or_create(**lookup, defaults=defaults)
    except IntegrityError:
        pass

    try:
        with transaction.atomic():
            return manager.update_or_create(**lookup, defaults=defaults)
    except IntegrityError as error:
        try:
            return manager.get(**lookup), False
        except manager.model.DoesNotExist:
            logger.warning(
                "Persistent IntegrityError for %s with lookup %r and "
                "defaults %r — conflict with a different constraint key; "
                "skipping. DB error: %s. Conflicting row(s): %s",
                manager.model.__name__,
                lookup,
                defaults,
                error,
                _describe_conflicting_row(manager, lookup, defaults),
            )
            return None, False
