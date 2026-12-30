# Now Playing system surfaces

The Home card remains the shared MediaCard. Installed iOS and Android apps also
show the newest playing session on the Lock Screen and Dynamic Island or in an
Android Live Update. The system owns display permission and dismissal. Paused
and stopped sessions are ineligible, and the next playing session takes over.

## State and delivery

`src/app/services/playback_surface.py` projects the existing playback cache and
resolves the current check-in controls. The playback state writer queues a
refresh after commit. A one-minute reconciliation task retries missed delivery,
expires abandoned registrations, and removes surfaces when playback expires.
Meaningful changes and seeks are sent immediately. Routine progress is limited
to one delivery per 15 seconds. The server serializes delivery per device and
uses increasing revisions for Android and timestamps for ActivityKit.

```mermaid
sequenceDiagram
    participant W as Playback state writer
    participant S as Server
    participant D as Phone, Lock Screen or Live Update
    W->>S: queue a refresh after commit
    S->>S: project the playback cache and the actions on offer
    S->>D: deliver the new state, routine progress at most every 15 s
    D->>S: system action such as Pause or Done, with its reference
    S->>S: check the session and the action again, then write
    Note over S,D: Each minute a task retries missed deliveries and removes expired surfaces.
```

The signed-in app registers at `/api/v1/playback/surfaces/devices/`. It stores
the returned device credential in the platform keychain or Android Keystore
and reports token rotations to the device endpoint. Provider tokens are
encrypted at rest on the server. The credential can read or revoke its own
registration and submit a currently offered action with its opaque reference.
The server checks the active session and action again before writing. Duplicate
or obsolete actions are rejected. Sign-out clears local credentials and hides
the surface immediately, then attempts server revocation. Abandoned credentials
expire after 30 days.

Games support Cancel, Pause and Done. Pause saves measured minutes and removes
the playing card. Resume continues the same entry without counting paused time.
Cancel restores the entry's prior state, and Done saves the final elapsed time.
The app refreshes its detail and Home state after a system action and on return
to the foreground. Other session types retain their existing Stop and Cancel
actions unless the server offers additional actions.

Home and system surfaces share the artwork selection in `live_playback`.
The resolver honors the viewer's backdrop selection and explicit playback artwork,
then episode stills, selected provider artwork, cached gallery heroes, stored game
artwork and cached or archived backdrops. It reads only local data on the request
path. Missing artwork can be warmed by the existing playback image task on the
background queue. Updating the playback state refreshes registered surfaces.

TVDB episodes prefer the season or show backdrop over the stored still.
Manually mapped films are not looked up with a provider for artwork.

Home and system surfaces show the same image. When there is no backdrop, both
use the poster or cover, cropped to fit. The separate title logo is excluded.
The system placeholder shows only when Home has no artwork either.

## iOS signing configurations

The Expo config plugin generates both the app and WidgetKit extension settings.
`FLOPPY_IOS_SIGNING=developer` is the default. It retains APNs registration,
push-to-start and updates, and the shared App Group. Set
`FLOPPY_IOS_SIGNING=personal` for a Personal Team build. It omits the
`aps-environment` entitlement, skips all ActivityKit push tokens and starts
activities locally with `pushType: nil`, even if the server has APNs configured.
The Android notification and FCM configuration are unaffected.

For a Personal Team device build, run `scripts/build-ios-personal.sh` with the
usual Expo `run:ios` arguments. Personal Team provisioning profiles expire after
seven days, so the script clears the saved team from the generated project on
each run. Expo then selects it again and lets Xcode create new profiles. It first attempts App Groups for both targets.
If provisioning explicitly rejects the group, it regenerates the project with
`FLOPPY_IOS_APP_GROUP=disabled` and retries once. Other build errors are returned
unchanged. The setting can also be supplied directly for a known unsupported
team. Expo prebuild reads these environment variables on every generation.
For full delivery, regenerate with `FLOPPY_IOS_SIGNING=developer` and provision
the app and extension as described below.

Without an App Group, the host keeps the device ID and dismissal state in its
private defaults, and the credential remains in the host keychain. The widget
uses the bounded artwork embedded in the activity state. Sign-out and account
replacement invalidate the host state and await activity dismissal before
removing the credential. System actions run in the app process and use the
same restricted device credential. The extension cannot read the host's private
defaults or full-resolution artwork. The intent is allowed while locked, and
the keychain credential is available after the first device unlock.
Without APNs, changes from another device may remain stale while Floppy is
suspended. Locally initiated actions still contact the server directly.

ActivityKit push-to-start requires iOS 17.2 or later. Older supported iOS
versions start the activity while the app is foregrounded. Interactive actions
require iOS 17 or later. SwiftUI renders the timer using system dates. Android
uses the notification chronometer and a data-only FCM message. On Android 16
and later, manual check-ins request promotion using the system ProgressStyle
template. Android decides whether to promote the notification and how to arrange
its content and actions. Older versions, stale sessions and provider playback
use a standard notification. The server marks manual check-ins without exposing
their check-in tokens. Android may
delay background messages under power restrictions. The native surfaces retain
the last state until it becomes stale. Without server push configuration,
foreground polling supplies updates and the same stale behavior. Older servers
retain the ordinary Home card.

The Lock Screen uses the Floppy mark and two text rows for the title and elapsed
and total time. A 16:9 image sits above the action row's midpoint, using up to
the right two-thirds of the card. A blurred extension fills the surrounding
space, following the media backdrop treatment. The system-driven progress
line separates the text from colored pill actions. Cancel is on the left, with
Pause and Done on the right, each with an equal share of the action row. The
buttons use the detail score chips' 10% accent fill and 26% accent border over
a dark backing for contrast. Done completes a manual check-in, and Cancel
restores its prior state. The compact Dynamic Island shows the Floppy mark and
system-driven elapsed time. The expanded Island uses WidgetKit's leading
header and bottom regions for the card details, progress and actions on the
system background. Artwork remains on the Lock Screen.
Android uses a system template with
artwork as a large icon, direct actions, a live chronometer and progress refreshed
with state updates. System presentations remain subject to OS layout limits.

The server produces a metadata-free JPEG thumbnail capped at 2,100 bytes so it
can travel with ActivityKit and FCM updates while the app is suspended. Native
clients also request a display image up to 800 by 450 pixels and 160 KiB through
the device endpoint. The iOS app caches it in the shared app group for the
widget when an App Group is provisioned, and Android retains it with the notification state. The original
resolution is preserved for smaller sources. iOS wakes the app after a
push-to-start so it can download display assets. Until that download succeeds,
the widget uses the bounded push thumbnail.
That endpoint accepts only the current session and artwork reference. Provider
artwork uses the existing image cache boundary, local covers stay local, and
other public URLs use the outbound fetch boundary. Unavailable artwork uses the
playback placeholder. Provider payloads omit artwork if needed to stay within
their size limit.

## Self-hosted configuration

Set the relevant environment variables on Django and Celery workers. Keep key
files outside the image and mount them read-only.

| Variable | Value |
| --- | --- |
| `NOW_PLAYING_APNS_TEAM_ID` | Apple developer team ID |
| `NOW_PLAYING_APNS_KEY_ID` | APNs signing key ID |
| `NOW_PLAYING_APNS_KEY_FILE` | Path to the APNs `.p8` private key |
| `NOW_PLAYING_APNS_BUNDLE_ID` | The installed app's bundle identifier |
| `NOW_PLAYING_APNS_ENVIRONMENT` | `production` or `sandbox` for the signed build |
| `NOW_PLAYING_FCM_PROJECT_ID` | Firebase project ID |
| `NOW_PLAYING_FCM_CREDENTIALS_FILE` | Path to the service-account JSON with FCM send permission |

Each server must use credentials matching the app builds connected to it. For
iOS set `FLOPPY_APP_ID` when building from `expo/`, enable Push Notifications
and the app group `group.<app-id>` for the app and its
`<app-id>.NowPlayingWidget` extension in the Apple developer account. Sign both
targets with matching provisioning profiles. Set `FLOPPY_APS_ENVIRONMENT` to
`development` for a development build and `production` for distribution.

For Android register the same `FLOPPY_APP_ID` in Firebase and set
`FLOPPY_GOOGLE_SERVICES_FILE` to the matching client
`google-services.json` when building. Enable the FCM HTTP v1 API and give the
server's service account permission to send messages. The client configuration
is distinct from the private service-account file. Rebuild the native app
after changing identifiers or client configuration.

See [ActivityKit push delivery](https://developer.apple.com/documentation/activitykit/starting-and-updating-live-activities-with-activitykit-push-notifications),
[dynamic dates](https://developer.apple.com/documentation/widgetkit/displaying-dynamic-dates),
and [FCM HTTP v1](https://firebase.google.com/docs/cloud-messaging/send/v1-api)
for platform requirements.
