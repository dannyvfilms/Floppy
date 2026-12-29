# ListenBrainz

Floppy reads listens from a ListenBrainz account. It never sends listens back.

There are three ways in, and they share one duplicate check:

| Way | Where | When to use it |
|---|---|---|
| Account sync | Settings → Providers → ListenBrainz → Connection | A listenbrainz.org account you want kept up to date |
| Export file | Same page → Import | A one-time import of a ListenBrainz export |
| Webhook (Floppy acting as a ListenBrainz server) | Player settings | A player that can submit to a custom ListenBrainz URL |

## Account sync

Enter your ListenBrainz username. No token or password is asked for or stored:
listens on listenbrainz.org are public, and Floppy reads only those.

- Every 15 minutes Floppy asks for listens since the last run, looking back 24
  hours so a listen that a player submitted late is still found.
- Connecting also imports your full history, oldest first, a few thousand listens
  per background task, so it does not hold up other work. It can be cancelled and
  run again.
- A listen is skipped when the same track, or the same title and artist, is
  already recorded within one second of it. Album names are not compared, because
  services name albums differently.

## Limits

- A listen submitted more than 24 hours after it was played is only picked up by
  **Reimport full history**.
- If two services credit a track to differently written artists and neither sends
  matching MusicBrainz ids, it can be recorded twice.
- The hosted service is used. A self-hosted ListenBrainz server is not supported.
