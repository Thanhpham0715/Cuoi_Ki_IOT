# App module notes

- Expo SDK 58, React Native 0.88, Expo Router; routes are under `app/` (not `src/app/`).
- Shared API calls and types: `src/api.ts`; guest credentials: `src/guestStore.ts`; common colors/layout: `src/ui.ts`.
- Main flow is `app/guest.tsx`; keep guest auth scoped to `Authorization: Bearer <guest token>` and never use the Server admin token in the app.
- QR fallback requires `EXPO_PUBLIC_API_URL`, Server `guest.web_fallback_base_url`, and the web app origin in Server `cors_allowed_origins` to be reachable from the phone.
- For SDK/native API changes, consult the versioned Expo 58 docs and use `expo install` for Expo packages.
- Read only the route, API helper, or native module relevant to the task; ignore `node_modules/` and generated assets.
