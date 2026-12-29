"""The login each rating service uses, wherever it is stored.

Services Floppy already signs in to (TMDB, MyAnimeList, MangaBaka, Hardcover)
reuse that login. The rest keep one ``RatingAccount``.
"""

import hashlib
import json
from dataclasses import dataclass, field

from cryptography.fernet import InvalidToken

from app.providers import credentials
from integrations.imports.helpers import decrypt, encrypt
from integrations.models import (
    MALAccount,
    MangaBakaAccount,
    RatingAccount,
    TMDbAccount,
)


@dataclass
class Login:
    """One usable account: who it is, and the row that records its health."""

    profile_key: str
    username: str = ""
    record: object = None
    secret: dict = field(default_factory=dict)


def read_secret(account):
    """Return a RatingAccount's stored values, or {} when unreadable."""
    try:
        return json.loads(decrypt(account.secret)) if account.secret else {}
    except (InvalidToken, ValueError):
        return {}


def write_secret(account, values):
    """Encrypt and store a RatingAccount's values."""
    account.secret = encrypt(json.dumps(values))
    account.save(update_fields=["secret", "updated_at"])


def account_for(user, slug):
    """Return the user's login for a service, or None."""
    if slug == "tmdb":
        row = TMDbAccount.objects.filter(user=user).first()
        return Login(row.account_id, row.username, row) if row else None
    if slug == "mal":
        row = MALAccount.objects.filter(user=user).first()
        return (
            Login(row.mal_username or f"mal-{user.pk}", row.mal_username, row)
            if row
            else None
        )
    if slug == "mangabaka":
        row = MangaBakaAccount.objects.filter(user=user).first()
        # A new token may be another person's, so it is a new profile.
        return Login(_digest(row.api_token), "", row) if row else None
    if slug == "hardcover":
        # Never the instance's shared token: ratings are one person's.
        if not credentials.has_user_value("hardcover", user):
            return None
        return Login(_digest(credentials.get("hardcover", "api_key", user=user)))
    row = RatingAccount.objects.filter(user=user, provider=slug, pending=False).first()
    if row is None:
        return None
    return Login(row.account_id, row.username, row, read_secret(row))


def _digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:32]
