"""How old a person was at the event a credit card stands for.

Person pages, cast and crew cards and the API all take their wording from here.
"""

from datetime import date, datetime

import requests
from django.utils import timezone
from django.utils.translation import gettext as _

from app.credits import upsert_person_profile
from app.models import Person, Sources
from app.providers import comicvine, services, tmdb, tvdb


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


def _years_between(birthday, day):
    return day.year - birthday.year - ((day.month, day.day) < (birthday.month, birthday.day))


def age_label(birth_date, death_date, event_date):
    """Return "Age 29", or "Died at 28" for an event the person did not live to see.

    One short fact, so it can share the role's line on a card.
    """
    birthday = _as_date(birth_date)
    death_day = _as_date(death_date)
    event_day = _as_date(event_date)
    if not event_day:
        return ""
    posthumous = bool(death_day and event_day > death_day)
    if not birthday:
        return _("Died %(year)s") % {"year": death_day.year} if posthumous else ""
    age = _years_between(birthday, death_day if posthumous else event_day)
    if age < 0:
        return ""
    if posthumous:
        return _("Died at %(age)s") % {"age": age}
    return _("Age %(age)s") % {"age": age}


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
    """Return one cast or crew card's label from the request's event date."""
    birth, death = person_dates(source, str(person_id), user)
    return age_label(birth, death, params.get("event_date"))
