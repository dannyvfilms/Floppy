"""How old a person was at the event a credit card stands for.

Person pages, cast and crew cards and the API all take their wording from here.
"""

from datetime import date, datetime

import requests
from django.utils import timezone
from django.utils.translation import gettext as _

from app.credits import upsert_person_profile
from app.models import MediaTypes, Person, Sources
from app.providers import comicvine, services, tmdb, tvdb

EVENT_LABELS = ("filming", "production", "release", "first air")


def _as_date(value):
    """Return a date for a provider ISO string, date or datetime, else None."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def age_label(birth_date, death_date, event_date, event_label):
    """Return "N yo at release", plus "Died YYYY" when the event is posthumous."""
    birthday = _as_date(birth_date)
    death_day = _as_date(death_date)
    event_day = _as_date(event_date)
    if not event_day:
        return ""
    lines = []
    if birthday:
        age = event_day.year - birthday.year
        age -= (event_day.month, event_day.day) < (birthday.month, birthday.day)
        if age < 0:
            return ""
        lines.append(_("%(age)s yo at %(event)s") % {"age": age, "event": event_label})
    if death_day and event_day > death_day:
        lines.append(_("Died %(year)s") % {"year": death_day.year})
    return "\n".join(lines)


def _provider_profile(source, person_id, user):
    """Ask the provider for birth and death dates, or None when it cannot say."""
    try:
        with services.interactive_request_scope():
            if source == Sources.TMDB.value:
                return tmdb.person_dates(person_id)
            if source == Sources.TVDB.value:
                return tvdb.person(person_id)
            if source == Sources.COMICVINE.value:
                return comicvine.person_profile(person_id, user)
    except (requests.exceptions.RequestException, services.ProviderAPIError, ValueError):
        return None
    return None


def person_dates(source, person_id, user):
    """Return (birth, death) dates, asking the provider once per stored person."""
    person = (
        Person.objects.filter(source=source, source_person_id=person_id)
        .only("birth_date", "death_date", "profile_dates_checked_at")
        .first()
    )
    birth = person.birth_date if person else None
    death = person.death_date if person else None
    if person and person.profile_dates_checked_at:
        return birth, death
    profile = _provider_profile(source, person_id, user)
    if not profile:
        return birth, death
    birth = birth or _as_date(profile.get("birth_date"))
    death = death or _as_date(profile.get("death_date"))
    if not person:
        upsert_person_profile(source, person_id, profile)
        return birth, death
    update_fields = ["profile_dates_checked_at"]
    person.profile_dates_checked_at = timezone.now()
    for field in ("birth_date", "death_date"):
        found = _as_date(profile.get(field))
        if found and getattr(person, field) != found:
            setattr(person, field, found)
            update_fields.append(field)
    person.save(update_fields=update_fields)
    return birth, death


def cast_age_label(source, person_id, user, params):
    """Return one cast or crew card's label from the request's event parameters."""
    birth, death = person_dates(source, str(person_id), user)
    event_label = params.get("event_label")
    if event_label not in EVENT_LABELS:
        tv = params.get("media_type") in {MediaTypes.TV.value, MediaTypes.ANIME.value}
        event_label = "first air" if tv else "release"
    return age_label(birth, death, params.get("event_date"), event_label)
