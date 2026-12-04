# Photobooth Studio app

Expo Router app for iOS, Android and web. Guest access has no account/login.

## Open a guest session from the kiosk

Build the web fallback from this folder with `npm run build:web`. FastAPI
serves the resulting `dist/` at `/guest`. Start Server and open
`http://<server-LAN-IP>:8000/kiosk`. Generate a new QR and scan it with either
the Photobooth app or the phone camera. Use the same Wi-Fi network as Server.
The QR carries the API address. The native app keeps that address with the
session so previews, downloads and history use the same Server.

## Run the Expo development web server separately

```powershell
$env:EXPO_PUBLIC_API_URL = "http://<server-host>:8000"
npm run web
```

Set `guest.web_fallback_base_url` to the Expo `/guest` URL and allow its origin
in `server.cors_allowed_origins` when using this separate development server.
Keep `EXPO_PUBLIC_API_URL` unset when building the default same-origin fallback.

## Main routes

- `app/(tabs)/index.tsx`: home and QR entry
- `app/scan.tsx`: QR camera scanner
- `app/guest.tsx`: redeem, payment status, capture, review, layout, preview and download
- `app/(tabs)/two.tsx`: local guest-session history
- `app/(tabs)/settings.tsx`: connection and retention information
- `src/api.ts`: Server API client and guest endpoint helpers
- `src/guestStore.ts`: SecureStore on native; browser localStorage on web

The web build serves `/guest?code=...` as the QR fallback. To open the installed app directly from an HTTPS QR URL, configure the production host as an iOS Associated Domain and Android App Link, then publish the matching association files for that host. The production hostname is not known yet, so those domain files are deployment configuration.

The app uses the current Server guest API. Result retention is enforced by Server configuration (`guest.result_retention_sec`, default 60 seconds), not by the client.
