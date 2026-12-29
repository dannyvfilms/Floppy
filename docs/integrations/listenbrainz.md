# ListenBrainz

Floppy works with ListenBrainz in three separate ways:

| You want | Use | Needs |
| --- | --- | --- |
| New listens from your listenbrainz.org account | Providers, ListenBrainz, Connection | Your user name |
| Your whole listenbrainz.org history | The same connection | Your user token |
| To load a history file you downloaded | Providers, ListenBrainz, Import | The export file |
| A scrobbler to send listens straight to Floppy | `/apis/listenbrainz/1/` | A Floppy token |

Music tracking must be on. Floppy never sends listens to listenbrainz.org.

## Connect

Open **Providers**, **ListenBrainz**, **Connection**. Enter your user name, your
user token from <https://listenbrainz.org/settings/>, or both. The token is stored
encrypted.

- **User name only.** New listens are imported from the time you connect.
- **With a token.** Floppy also asks ListenBrainz for a full export and imports
  it. Preparing the export can take a while. The Import tab shows the stage and
  lets you cancel. Listens already imported are kept.

## Keeping up to date

Floppy checks for new listens every 15 minutes. You can turn this off on the
Import tab, and use **Sync now** at any time. A long gap is read oldest first, up
to 10,000 listens a run, and continues on the next run.

## Duplicates

A listen is skipped when Floppy already has a play of the same track by the same
artist at the same second. Letter case is ignored, and a missing album on either
side still matches. The same play reported with a different title or a different
time is recorded twice.

## Limits

- A check only looks forward from the newest listen already read (with one hour
  of overlap). Listens you add to ListenBrainz later with an older date are not
  seen. **Reimport full history** picks them up.
- Listens you delete on ListenBrainz are not deleted in Floppy.
