/** Where the pieces listen; the same defaults as stub/server.mjs and stub/api.py. */
export const APP_URL = `http://127.0.0.1:${process.env.E2E_APP_PORT ?? 4173}`;
export const PROVIDER_URL = `http://127.0.0.1:${process.env.E2E_PROVIDER_PORT ?? 4180}`;
export const API_URL = `http://127.0.0.1:${process.env.E2E_API_PORT ?? 8000}`;
export const CLIENT_ID = process.env.E2E_CLIENT_ID ?? "e2e-web";
