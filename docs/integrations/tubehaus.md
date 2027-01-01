# TubeHaus watch history sync

Floppy can read the watch history of an account on your own
[TubeHaus](https://github.com/biolend83/tubehaus) server, and record how long each video was watched.
Nothing is written back to TubeHaus. Released TubeHaus versions work unchanged.

## Connect

Under **Providers > TubeHaus > Connection**, enter:

- the server address Floppy can reach, for example `http://tubehaus:8080`;
- your TubeHaus username and password, or neither if the server has no sign-in.

The first sync and **Sync now** read `/api/p/yt/export?format=tubehaus`, the
same export as TubeHaus's own backup. The minute polls read only the recent
history (`/api/p/yt/hist`) and its resume points (`/api/p/yt/pos`). Floppy signs
in with HTTP Basic as the TubeHaus apps do. The password is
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

## Servers that record sittings

A TubeHaus server whose export has a `plays` list records each sitting itself:
when it started and ended, the positions it started and ended at, and the seconds
played. No released version does this yet. With one, Floppy reads
`/api/p/yt/plays?since=` every 15 minutes, taking only what ended since the last
read, and nothing below about measuring applies. After upgrading the server,
press **Sync now** once to switch over. Floppy keeps the start time, end time,
end position and seconds played. It has no field for the start position.

## Watch time

Other servers store where you stopped, not how long you watched. Floppy measures it
from how far a resume point moved between two polls, and records that as the
play's watched time and start time.

- A jump further than the time passed allows (up to double speed), or further
  than 150 seconds, is a skip and counts for nothing.
- A video first seen between two polls counts its position if it could have
  played that far since the last poll.
- TubeHaus's apps save a Short only when it ends, or when you mark it watched.
  So a video of three minutes or less that first appears at its end gets a guess:
  its length, but no more than the time since the last poll (about 70 seconds)
  or since your previous save. Marking a Short watched can add that much.
- A longer video you mark as watched is completed, with no watch time added.
- A Short that isn't saved at all, because you moved on before it ended, is
  missed.
- History read on the first sync has no measured time, so Floppy estimates it
  from the position, as it does for other sources.
- A play measured only in part shows the measured part. Watching while Floppy was
  down is missed.
- Polls are not listed in the import history. A failed poll shows on the
  connection.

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
