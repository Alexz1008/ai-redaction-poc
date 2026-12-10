# Frontend

Generated with the official Angular CLI using routing, SCSS, and strict mode.
See the root [README](../README.md) for prerequisites, local development, tests,
and runtime API configuration.

- `npm start`: development server on port 4200, with `/api/*` proxied to port 8000.
- `npm test -- --watch=false`: headless unit tests.
- `npm run build`: production assets in `dist/frontend/browser`.

Set `apiBaseUrl` in `public/config.json` to `https://<backend-host>/api` for a
separate deployment, or `/api` when a proxy routes that path to the backend.
This configuration is public and must never contain secrets.
The checked-in URL is an Azure Government placeholder
(`https://your-backend-app.azurewebsites.us/api`); replace it with the actual
Government backend URL before deployment.

Sign-in uses **frontend App Service Easy Auth**, not MSAL. Configure a **Web**
registration with `https://<frontend-host>/.auth/login/aad/callback`, a server-side
client credential, the token store, and the backend's delegated `access_as_user`
scope plus `offline_access` in the provider's login parameters. See the root README
for the complete portal configuration and Government Entra authority settings.

The app reads the same-origin `/.auth/me` session, keeps its API access token only
in memory, refreshes it with `/.auth/refresh`, and sends it as a bearer token to the
backend. Neither ID tokens nor frontend cookies replace backend API authorization.
The backend App Service must also enable Easy Auth with the API registration,
the tenant-specific issuer, the API client ID as its allowed audience, and
unauthenticated requests set to return 401. Easy Auth validates tokens; the API
uses its injected identity to enforce delegated permission and document ownership.
Do not cache `/.auth/*`. After changing scopes, sign out and sign in again.

`npm start` alone cannot emulate Easy Auth. For loopback-only local development,
follow the root README's bypass instructions and use `npm run start:local`.
For a Linux Node.js App Service serving the built assets, use the startup command
`pm2 serve /home/site/wwwroot --no-daemon --spa`.
