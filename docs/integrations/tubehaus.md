# TubeHaus watch history sync

Floppy can read the watch history of an account on your own
[TubeHaus](https://github.com/biolend83/tubehaus) server every 15 minutes.
Nothing is written back to TubeHaus, and TubeHaus needs no changes.

## Connect

Under **Providers > TubeHaus > Connection**, enter:

- the server address Floppy can reach, for example `http://tubehaus:8080`;
- your TubeHaus username and password, or neither if the server has no sign-in.

Floppy reads `/api/p/yt/export?format=tubehaus`, the same export as TubeHaus's
own backup, signing in with HTTP Basic as the TubeHaus apps do. The password is
stored encrypted with a key derived from `SECRET`.

Servers that only allow single sign-on refuse Basic sign-in and cannot be
connected. A public instance keeps each visitor's library in the browser, so
there is nothing on the server to read unless it has accounts.

## What is synced

| From TubeHaus | Used as |
|---|---|
| Video id | Video identity, watch URL, thumbnail |
| Title, channel | Title, channel. Existing values are never replaced |
| Last watched time | Date and time of the play |
| Length, resume position | Length and play position |
| Live flag | A livestream is not marked completed from its position |

A video is completed once its position reaches 80%, or when it is marked watched
in TubeHaus.

## Limits

TubeHaus keeps one entry per video: the last time it was watched. A video watched
on two days between syncs counts once, on the later day, and earlier rewatches
that happened before you connected are not in the history. Videos brought into
TubeHaus from another app without a date are dated when TubeHaus imported them.

## Duplicates

There is one play per video and day, shared with the plays API, the
[YouTube history sync](youtube-history.md) and Takeout imports. A later sync only
moves that play's time and position forward. A play you delete stays deleted.

**Disconnect** removes the saved sign-in and the schedule. Imported plays stay.
