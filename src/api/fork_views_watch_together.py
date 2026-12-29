"""People to watch with, and the invitations waiting for the viewer."""

import logging
from http import HTTPStatus as HTTP  # noqa: N814

from django.shortcuts import get_object_or_404
from django.utils import formats, timezone
from django.utils.translation import gettext
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from app.card_surfaces import card_context
from app.media_card_model import card_model
from app.models import TrustedWatcher
from app.providers import services
from app.services import watch_together
from users.models import DateFormatChoices
from users.templatetags.user_tags import user_date_format

logger = logging.getLogger(__name__)

_PERSON = {
    "id": serializers.IntegerField(),
    "name": serializers.CharField(),
}


class WatchPeopleView(APIView):
    """Search the people on this server an entry can be shared with."""

    @extend_schema(
        parameters=[OpenApiParameter("search", str, description="Part of a username.")],
        responses=inline_serializer(
            "WatchPeople",
            {
                "results": inline_serializer(
                    "WatchPerson",
                    {**_PERSON, "recent": serializers.BooleanField(), "always": serializers.BooleanField()},
                    many=True,
                )
            },
        ),
    )
    def get(self, request):
        """Return at most 20 people, the ones shared with recently first."""
        query = (request.query_params.get("search") or "").strip()
        return Response({"results": watch_together.search_people(request.user, query)})


class WatchEntryView(APIView):
    """The people one of the viewer's entries is shared with."""

    schema_people = inline_serializer(
        "WatchEntryPeople",
        {"selected": inline_serializer("WatchEntryPerson", {**_PERSON, "always": serializers.BooleanField()}, many=True)},
    )

    @extend_schema(responses=schema_people)
    def get(self, request, entry_type, entry_id):
        """Return who was picked for this entry."""
        entry = watch_together.own_entry(request.user, entry_type, entry_id)
        if entry is None:
            return Response({"detail": gettext("Entry not found.")}, status=HTTP.NOT_FOUND)
        people = watch_together.form_people(request.user, entry_type, entry)
        return Response(people or {"selected": []})

    @extend_schema(
        request=inline_serializer("WatchEntryRequest", {"people": serializers.ListField(child=serializers.IntegerField())}),
        responses=schema_people,
    )
    def put(self, request, entry_type, entry_id):
        """Invite the people listed, and withdraw invitations to anyone left out."""
        entry = watch_together.own_entry(request.user, entry_type, entry_id)
        if entry is None:
            return Response({"detail": gettext("Entry not found.")}, status=HTTP.NOT_FOUND)
        people = request.data.get("people")
        if not isinstance(people, list) or not all(type(person) is int for person in people):
            return Response({"detail": gettext("people must be a list of ids.")}, status=HTTP.BAD_REQUEST)
        watch_together.share_entry(request.user, entry, set(people))
        return Response(watch_together.form_people(request.user, entry_type, entry) or {"selected": []})


def _invitation_subtitle(share, date, user):
    """Say who and when in one short line, under the row's "Watched with you" heading."""
    who = share.sender.username
    if not date:
        return who
    local = timezone.localtime(date)
    if local.year == timezone.localtime().year:
        day_first = user.date_format == DateFormatChoices.D_MON_YYYY
        when = formats.date_format(local, "j M" if day_first else "M j")
    else:
        when = user_date_format(date, user)
    # Kept together, so a narrow card drops the date whole and never shows "Dec 2" for Dec 22.
    when = when.replace(" ", "\N{NO-BREAK SPACE}")
    return f"{who}, {when}"


def _invitation_card(request, share, title, date):
    """Return the title's media card, saying who watched it and when."""
    context = card_context(
        {"user": request.user, "request": request},
        "invitation",
        {"item": share.library_item or share.item, "title": title},
    )
    text = _invitation_subtitle(share, date, request.user)
    # Always visible: it is why the title is here.
    return {**card_model(context), "lines": [{"clamp": True, "dormant": True, "parts": [{"text": text}]}]}


class WatchInvitationsView(APIView):
    """Invitations waiting for an answer, and the people accepted without asking."""

    @extend_schema(
        responses=inline_serializer(
            "WatchInvitations",
            {
                "results": inline_serializer(
                    "WatchInvitation",
                    {
                        "id": serializers.IntegerField(),
                        "from": serializers.CharField(),
                        "title": serializers.CharField(),
                        "media_type": serializers.CharField(),
                        "status": serializers.CharField(),
                        "date": serializers.DateTimeField(allow_null=True),
                        "card": serializers.DictField(),
                    },
                    many=True,
                ),
                "always": inline_serializer("WatchTrusted", _PERSON, many=True),
            },
        )
    )
    def get(self, request):
        """Return the viewer's open invitations, newest first."""
        results = []
        for share in watch_together.pending(request.user)[:20]:
            title = share.item.title
            if share.library_item:
                title = share.library_item.title
                title += f" S{share.item.season_number}"
                if share.item.episode_number is not None:
                    title += f"E{share.item.episode_number}"
            date = share.end_date or share.start_date
            results.append(
                {
                    "id": share.pk,
                    "from": share.sender.username,
                    "title": title,
                    "media_type": share.item.media_type,
                    "status": share.status,
                    "date": date,
                    "card": _invitation_card(request, share, title, date),
                }
            )
        trusted = TrustedWatcher.objects.filter(user=request.user).select_related("person")
        return Response(
            {
                "results": results,
                "always": [{"id": row.person_id, "name": row.person.username} for row in trusted],
            }
        )


class WatchInvitationView(APIView):
    """Answer one invitation."""

    @extend_schema(
        request=inline_serializer(
            "WatchAnswer",
            {"accept": serializers.BooleanField(), "always": serializers.BooleanField(required=False)},
        ),
        responses={204: None},
    )
    def post(self, request, share_id):
        """Accept (copying the entry to the viewer's library) or decline."""
        share = get_object_or_404(watch_together.pending(request.user), pk=share_id)
        accept = request.data.get("accept")
        if not isinstance(accept, bool):
            return Response({"detail": gettext("accept must be true or false.")}, status=HTTP.BAD_REQUEST)
        try:
            watch_together.answer(share, accept=accept, always=request.data.get("always") is True)
        except services.ProviderAPIError:
            logger.warning("Shared watch %s could not be copied: provider error", share.pk)
            return Response(
                {"detail": gettext("The details for this title could not be loaded. Try again.")},
                status=HTTP.BAD_GATEWAY,
            )
        return Response(status=HTTP.NO_CONTENT)


class TrustedWatcherView(APIView):
    """Stop accepting a person's watches without asking."""

    @extend_schema(responses={204: None})
    def delete(self, request, person_id):
        """Ask again next time."""
        TrustedWatcher.objects.filter(user=request.user, person_id=person_id).delete()
        return Response(status=HTTP.NO_CONTENT)
