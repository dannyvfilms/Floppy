"""TMDb rating transport, scale conversion and exact item identity."""

from decimal import ROUND_HALF_UP, Decimal

from cryptography.fernet import InvalidToken
from django.db import transaction

from app.models import MediaTypes, Sources
from integrations import connection_health
from integrations.imports.helpers import decrypt
from integrations.models import (
    CAPABILITY_RATING_PULL,
    CAPABILITY_RATING_PUSH,
    TMDbAccount,
)
from integrations.state.adapters.base import (
    RemoteRating,
    TerminalAdapterError,
    TransientAdapterError,
)
from integrations.tmdb_api import TMDbAuthError, TMDbClient

# 20 titles a page, so this bounds one kind at 10,000 ratings.
MAX_PAGES = 500


def _score(value):
    """Return a TMDb rating as a Decimal, or None when it is not one."""
    try:
        score = Decimal(str(value))
    except ArithmeticError:
        return None
    if score.is_finite() and Decimal("0.5") <= score <= Decimal(10):
        return score
    return None


class TMDbRatingAdapter:
    """Sync a personal rating without changing Floppy's stored score."""

    CAPABILITIES = frozenset({CAPABILITY_RATING_PUSH, CAPABILITY_RATING_PULL})
    # Season ratings stay in Floppy.
    media_types = ("movie", "tv", "episode")

    def __init__(self, account):
        """Use one account's encrypted session."""
        self.account = account
        try:
            session_id = decrypt(account.session_id)
        except InvalidToken:
            session_id = ""
        self.client = TMDbClient(account.user, session_id)

    def resolve_external_id(self, item):
        """Use only native TMDb identities and native episode numbering."""
        if item.source != Sources.TMDB.value or getattr(item, "episode_order_id", None):
            return None
        if not str(item.media_id).isdigit():
            return None
        if item.media_type == MediaTypes.MOVIE.value:
            return f"movie/{item.media_id}"
        if item.media_type == MediaTypes.TV.value:
            return f"tv/{item.media_id}"
        if (
            item.media_type == MediaTypes.EPISODE.value
            and item.season_number is not None
            and item.season_number >= 0
            and item.episode_number is not None
            and item.episode_number > 0
        ):
            return f"tv/{item.media_id}/season/{item.season_number}/episode/{item.episode_number}"
        return None

    def normalize_rating(self, score):
        """Round half up in 0.5-point steps, preserving a genuine clear."""
        if score is None:
            return None
        rounded = (Decimal(str(score)) * 2).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        ) / 2
        return max(Decimal("0.5"), min(Decimal(10), rounded))

    def _request(self, method, path, **kwargs):
        """Record connection health only at the personal API boundary."""
        if not self.client.session_id:
            message = "TMDb session cannot be decrypted. Reconnect your account."
            raise TerminalAdapterError(message)
        try:
            result = self.client.request(method, path, **kwargs)
        except (TerminalAdapterError, TransientAdapterError) as error:
            self._record_health(error)
            raise
        self._record_health()
        return result

    @transaction.atomic
    def _record_health(self, error=None):
        """Record health only while the request's credentials remain connected."""
        account = (
            TMDbAccount.objects.select_for_update()
            .filter(
                pk=self.account.pk,
                session_id=self.account.session_id,
            )
            .first()
        )
        if account is None:
            return
        if error is None:
            connection_health.record_success(account)
        else:
            connection_health.record_failure(
                account, str(error), auth=isinstance(error, TMDbAuthError)
            )

    def read_rating(self, external_id):
        """Missing or malformed state is unknown; rated=false is known unrated."""
        result = self._request("GET", f"{external_id}/account_states")
        rated = result.get("rated")
        if rated is False:
            return RemoteRating(None)
        if isinstance(rated, dict) and "value" in rated:
            score = _score(rated["value"])
            if score is not None:
                return RemoteRating(score)
        return None

    def list_ratings(self):
        """Return every rating on the account as {external_id: score}.

        Raises rather than returning a partial list: a title missing from a
        partial list would look like a cleared rating.
        """
        ratings = {}
        for kind, path in (
            ("movie", "rated/movies"),
            ("tv", "rated/tv"),
            ("episode", "rated/tv/episodes"),
        ):
            page = 1
            while True:
                data = self._request(
                    "GET",
                    f"account/{self.account.account_id}/{path}",
                    query={"page": page},
                )
                rows, total = data.get("results"), data.get("total_pages")
                if not isinstance(rows, list) or not isinstance(total, int):
                    message = "TMDb returned an incomplete rating list."
                    raise TransientAdapterError(message)
                if total > MAX_PAGES:
                    message = "Your TMDb rating list is too large to compare safely."
                    raise TerminalAdapterError(message)
                for row in rows:
                    self._add_rating(ratings, kind, row)
                if page >= total:
                    break
                page += 1
        return ratings

    @staticmethod
    def _add_rating(ratings, kind, row):
        """Store one listed rating under the same id used for writes."""
        score = _score(row.get("rating")) if isinstance(row, dict) else None
        ids = (
            ("show_id", "season_number", "episode_number")
            if kind == "episode"
            else ("id",)
        )
        if score is None or not all(isinstance(row.get(key), int) for key in ids):
            message = "TMDb returned an unreadable rating."
            raise TransientAdapterError(message)
        if kind == "episode":
            external_id = (
                f"tv/{row['show_id']}/season/{row['season_number']}"
                f"/episode/{row['episode_number']}"
            )
        else:
            external_id = f"{kind}/{row['id']}"
        ratings[external_id] = score

    def write_rating(self, external_id, *, score):
        """Set or delete the TMDb rating idempotently."""
        if score is None:
            self._request("DELETE", f"{external_id}/rating")
        else:
            self._request("POST", f"{external_id}/rating", json={"value": float(score)})


def build_adapter(binding):
    """Return an adapter only for the exact connected TMDb profile."""
    account = TMDbAccount.objects.filter(
        user=binding.user,
        account_id=binding.profile_key,
    ).first()
    if account is None or not account.session_id:
        return None
    return TMDbRatingAdapter(account)
