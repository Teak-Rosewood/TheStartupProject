# Mobile starter (Expo)

An iOS and Android starter on Expo SDK 58. CI installs it, type-checks it and bundles its JavaScript for both (`npm run typecheck`, `npm run bundle`). It has **not** been built as a native app or run on a device, so treat it as a starting point.

```bash
npm install
npm start   # opens in a simulator or a phone; sign-in needs a development build (see below)
```

- Sign-in: authorization code with PKCE through the Cognito hosted UI (`expo-auth-session`); the tokens are kept in the device keychain (`expo-secure-store`) and the access token is renewed when it expires (`session.ts`).
- Shows the signed-in user and organizations from `GET /api/me`.
- Deletes the account from inside the app, as the app stores require, and offers to keep it while the deletion is still scheduled.
- Setup: edit `app.json` `extra` with the stack outputs `UserPoolIssuer`, `UserPoolMobileClientId` and `HostedLoginUrl`. The stack already registers `tspapp://auth/callback` on the mobile app client; if you rename the scheme, change it in `app.json`, `auth.ts` and the stack together. In Expo Go the redirect uses an `exp://` address instead, so sign-in needs a development build.
- Push notifications: register the device token with `PUT /api/me/devices` (see [jobs and notifications](../../../docs/modules/jobs-notify.md)).
- App store rules: digital goods sold in an iOS app generally must use Apple in-app purchase, not Razorpay **(verify)**; see [pricing and billing](../../../docs/startup/05-pricing-and-billing.md).
