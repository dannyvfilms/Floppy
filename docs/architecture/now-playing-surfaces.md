# Now Playing system surfaces

The Home card remains the shared MediaCard. Installed iOS and Android apps also
show the newest playing session on the Lock Screen and Dynamic Island or in an
ongoing notification. The system owns display permission and dismissal. Paused
and stopped sessions are ineligible, and the next playing session takes over.

## State and delivery

`src/app/services/playback_surface.py` projects the existing playback cache and
resolves the current check-in controls. The playback state writer queues a
refresh after commit. A one-minute reconciliation task retries missed delivery,
expires abandoned registrations, and removes surfaces when playback expires.
Meaningful changes and seeks are sent immediately. Routine progress is limited
to one delivery per 15 seconds. The server serializes delivery per device and
uses increasing revisions for Android and timestamps for ActivityKit.

The signed-in app registers at `/api/v1/playback/surfaces/devices/`. It stores
the returned device credential in the platform keychain or Android Keystore
and reports token rotations to the device endpoint. Provider tokens are
encrypted at rest on the server. The credential can read or revoke its own
registration and submit a currently offered action with its opaque reference.
The server checks the active session and action again before writing. Duplicate
or obsolete actions are rejected. Sign-out clears local credentials and hides
the surface immediately, then attempts server revocation. Abandoned credentials
expire after 30 days.

ActivityKit push-to-start requires iOS 17.2 or later. Older supported iOS
versions start the activity while the app is foregrounded. Interactive actions
require iOS 17 or later. SwiftUI renders the timer using system dates. Android
uses the notification chronometer and a data-only FCM message. Android may
delay background messages under power restrictions. The native surfaces retain
the last state until it becomes stale. Without server push configuration,
foreground polling supplies updates and the same stale behavior. Older servers
retain the ordinary Home card.

The Lock Screen uses the Floppy mark and two text rows for the title and elapsed
and total time. A 16:9 image sits above the action row's midpoint, using up to
the right two-thirds of the card. A blurred extension fills the surrounding
space, following the media backdrop treatment. The system-driven progress
line separates the text from colored pill actions. Cancel is on the left, with
Pause and Done on the right, each with an equal share of the action row. Done completes a manual check-in, and Cancel
restores its prior state. The expanded Dynamic Island uses the same action order.
Android uses a decorated notification with artwork, 48 dp pill targets, a live
chronometer and a progress line refreshed with state updates. Compact system
presentations remain subject to OS layout limits.

The server produces a metadata-free JPEG thumbnail capped at 2,100 bytes so it
can travel with ActivityKit and FCM updates while the app is suspended. Native
clients also request a display image up to 800 by 450 pixels and 160 KiB through
the device endpoint. The iOS app caches it in the shared app group for the
widget, and Android retains it with the notification state. The original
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
