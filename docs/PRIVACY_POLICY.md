# Privacy Policy — Clientst0r Mobile

**Effective:** 2026-05-09
**Last updated:** 2026-12-29

This policy describes how the **Clientst0r Mobile** Android app handles user data. Clientst0r Mobile is a companion app for the Clientst0r IT service-management platform. It is intended for use by IT technicians and staff at organizations that have deployed Clientst0r on their own infrastructure.

## Who is the data controller

Clientst0r is **self-hosted**. Each customer deploys the Clientst0r server on their own infrastructure and is the data controller for everything stored on that server. The Clientst0r Mobile app is a thin client that connects to the server URL its user enters at first launch.

The app developer **does not operate a centralized backend**, does not host any user data, and never receives data entered into the app. The app exchanges your organization's data only with the server URL you entered. Push notifications are the exception: they pass through the notification services of Expo and of Google or Apple (see [Push notifications](#push-notifications)). What the server itself connects to is decided by your organization and listed in [Outbound connections](security/trust/OUTBOUND_CONNECTIONS.md).

If you have questions about how data is processed inside your organization's Clientst0r deployment, contact your Clientst0r administrator. Their privacy policy applies to data on the server.

## What the app sends to your server

When you sign in, the app sends your email or username and password over HTTPS to the server URL you configured. The server returns an authentication token. From that point forward, every API request the app makes carries this token in an `Authorization` header.

While in use, the app may transmit the following data **to your configured server only**:
- Login credentials (email/username + password) at sign-in
- Multi-factor authentication codes if your server requires MFA
- Read requests for tickets, organizations, assets, knowledge-base articles, and vault entries that your server's permission model authorizes you to access
- Comments and updates you make on tickets
- Vault password reveal requests, which your server may rate-limit, audit, and require approval for

Use an HTTPS server address; the connection is then protected by TLS. The app source contains no advertising or usage analytics. If you allow notifications, the app asks Expo's push service (`exp.host`) for a push address for your device; no tickets, credentials or vault data are part of that request.

## What the app stores on your device

The app stores the following on-device, encrypted with a key from the Android Keystore (`expo-secure-store` library):
- Your authentication token
- The server URL you entered
- A small cached copy of your basic profile (user ID, username, email, full name, organization, role) used to populate the UI between launches

It also keeps a few settings that are not encrypted: a random device identifier for notifications, your theme, whether background location is on, and the start time of a running ticket timer.

The app does **not** store passwords on the device. Vault secrets retrieved through the reveal flow are held in memory only and are not written to disk by the app.

Signing out clears the encrypted items above. The unencrypted settings stay until you clear the app's data or uninstall the app.

## What the app collects when you opt in

Since v3.17.452, the app may also capture the following data when you take specific actions. Each capture happens only at the moment of that action. Background location, if you turn it on, is the exception.

- **Precise location** (Android `ACCESS_FINE_LOCATION`) — captured at the moment you tap **Clock in** in the Timeclock screen. The single GPS reading is sent to your server with the clock-in event so it can be checked against your organization's geofence configuration.
- **Background location** (Android `ACCESS_BACKGROUND_LOCATION`, iOS "Always" location) — **off by default**. If you turn it on in Settings, your location is sampled every 5 minutes (and only when you've moved at least 50 meters) and sent to your server while you're on shift. Off-shift pings are dropped at the API layer by the server and never stored. You can turn this off at any time in Settings. When background tracking is active, Android shows a persistent foreground notification labeled "Clientst0r is tracking your shift."
- **Camera** (`CAMERA`) — used for damage report photos, fuel receipt photos, and scanning inventory QR codes / asset barcodes. The camera is opened only when you tap a "Take photo" or "Scan" button, and closes when you complete or cancel the action.
- **Photo library** (`READ_MEDIA_IMAGES` on Android 13+) — used for the "From library" option on damage and fuel forms when you'd rather attach an existing photo than take a new one.

Photos you capture or select are uploaded to your configured server as part of the damage report / fuel log they are attached to, and stored alongside that record. The app does not upload them anywhere else. **Receipt reading:** when you use the receipt scanner, your server can pass the receipt photo to the AI or text recognition service that your administrator set up, for example Anthropic, OpenAI or Google Cloud Vision. Nothing is passed on if none is set up, which is the state after installation.

## What the app does not collect

The app does **not** request or collect:
- Continuous location tracking when background location is off (the default)
- Microphone audio
- Contacts, calendar, or call/SMS data
- Health or fitness data
- Bank account or payment card details. Fuel receipts you photograph contain amounts and can show part of a card number
- Advertising IDs
- Information about other apps installed on your device

## Push notifications

If you grant notification permission at first login, the app registers an Expo push token with your server. Your server uses it to notify you, for example when a ticket is assigned to you or gets a reply. Each notification travels from your server to Expo and from there through Google's or Apple's push service to your device. It contains the push address, a title, a short text and a link inside the app. The text can include the ticket number, its subject and the beginning of a message, and **these services can read it**. The app's notifications are not built from credentials or vault entries, but the server can't recognize every secret someone typed into a ticket. How long the services keep a notification is up to them.

You can stop notifications by disabling them for the app in the settings of your device.

## Crash reporting

When you install the app from Google Play, Google may collect anonymized crash logs and performance diagnostics for the app, governed by Google's own policies. These are visible to the app developer through Play Console for debugging purposes only.

## Third parties

- **Expo** provides the push address and forwards notifications, as described above.
- **Google or Apple** delivers notifications and provides the location service of the device.
- The app source has an optional crash reporting component (Sentry). It works only in a build that was made with an address for it and with its library included. The library is not in the dependency list of the reviewed source. Whether the build you installed contains it was not checked for this version of the policy.
- The app is built with React Native, Expo, axios, TanStack Query and expo-secure-store. The project has not made a network recording of the app to confirm what these libraries send.

## Data retention and deletion

- **On-device data**: the encrypted items are removed when you sign out, everything else when you clear the app's data or uninstall the app.
- **Server-side data** is retained according to your organization's Clientst0r configuration. Contact your Clientst0r administrator to request export, correction, or deletion of data your organization holds about you.

## Children

The app is not intended for users under 13. We do not knowingly collect data from children.

## Permissions the app requests

| Android permission | Why |
|---|---|
| `INTERNET`, `ACCESS_NETWORK_STATE` | To reach the server URL you configured, and the push service |
| `ACCESS_FINE_LOCATION`, `ACCESS_COARSE_LOCATION` | A single GPS reading at clock-in for geofence verification. |
| `ACCESS_BACKGROUND_LOCATION` | Requested only if you turn on background-location tracking in Settings (off by default). Used to record on-shift visits to client sites. |
| `POST_NOTIFICATIONS` | Show push notifications you've explicitly enabled (e.g. when a ticket is assigned to you). |
| `CAMERA` | Damage report photos, fuel receipt photos, and inventory QR / barcode scanning. Camera is opened only at the moment you tap a "Take photo" or "Scan" button. |
| `READ_MEDIA_IMAGES` (Android 13+) | Used by the "From library" option on damage and fuel forms when you'd rather attach an existing photo than take a new one. |
| `FOREGROUND_SERVICE`, `FOREGROUND_SERVICE_LOCATION` | When background location is on, Android requires a persistent foreground service so you can see that the app is tracking you. |
| `VIBRATE` | Haptic feedback on UI interactions |

## Changes to this policy

If we materially change how the app handles data, we will update this page and bump the "Last updated" date. The version of the policy that applies to your install is the one published at the time you obtained the app.

## Contact

For privacy questions about the **app itself** (not your organization's server data), open an issue at <https://github.com/agit8or1/clientst0r/issues>.

For privacy questions about **data your organization holds in its Clientst0r server**, contact that organization directly.
