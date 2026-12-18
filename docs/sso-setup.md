# Setting up single sign-on for an organization

This guide is for the person at a customer company who sets up its sign-in. It covers Okta, Microsoft Entra ID and Google Workspace. The product side is described in [accounts and admin](modules/accounts-admin.md#single-sign-on).

You need to be an owner of the organization in the web app, and an administrator in your identity provider. Sign-in through your provider has to be switched on for the deployment (`auth.sso` in the infra config, see [auth](aws/04-auth.md)).

## 1. Copy the details for your identity provider

Open your organization in the web app, choose **Single sign-on**, and open **Details for your identity provider**. It shows:

| Field | Looks like | Used by |
|---|---|---|
| SAML single sign-on URL (ACS) | `https://<login domain>/saml2/idpresponse` | SAML |
| SAML audience (entity ID) | `urn:amazon:cognito:sp:<user pool id>` | SAML |
| SAML email attribute | `http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress` | SAML |
| OIDC redirect URI | `https://<login domain>/oauth2/idpresponse` | OIDC |

## 2. Create the app in your identity provider

### Okta (SAML)

1. In the Okta admin console, go to **Applications → Applications → Create App Integration** and pick **SAML 2.0**.
2. Set **Single sign-on URL** to the ACS URL and **Audience URI (SP Entity ID)** to the entity ID.
3. Set **Name ID format** to `EmailAddress` and **Application username** to `Email`.
4. Under **Attribute Statements**, add one named with the SAML email attribute above, with the value `user.email`.
5. Finish, then assign the people or groups who should sign in.
6. On the app's **Sign On** tab, copy the **Metadata URL**.

Okta also works over OIDC: create an **OIDC - OpenID Connect** web application, add the OIDC redirect URI as a sign-in redirect URI, and use `https://<your okta domain>` as the issuer with the app's client ID and secret.

### Microsoft Entra ID (SAML)

1. In the Microsoft Entra admin center, go to **Enterprise applications → New application → Create your own application**, and choose the option for an application not found in the gallery.
2. Open **Single sign-on** and pick **SAML**.
3. In **Basic SAML Configuration**, set **Identifier (Entity ID)** to the entity ID and **Reply URL** to the ACS URL.
4. Check **Attributes & Claims** has the email address claim (the SAML email attribute above), mapped to `user.mail`. Entra adds it by default.
5. Assign the users and groups who should sign in, under **Users and groups**.
6. In **SAML Certificates**, copy the **App Federation Metadata Url**.

Entra also works over OIDC: register an app under **App registrations** with the OIDC redirect URI as a **Web** redirect URI, create a client secret under **Certificates & secrets**, and use `https://login.microsoftonline.com/<tenant id>/v2.0` as the issuer.

### Google Workspace (SAML)

1. In the Google Admin console, go to **Apps → Web and mobile apps → Add app → Add custom SAML app**.
2. Name the app, then on the Google identity provider details step choose **Download metadata** and keep the file.
3. Set **ACS URL** to the ACS URL and **Entity ID** to the entity ID. Set **Name ID format** to `EMAIL` and **Name ID** to **Basic Information > Primary email**.
4. Under **Attribute mapping**, map **Primary email** to the SAML email attribute above.
5. Turn the app on for the organizational units or groups who should sign in, under **User access**.

Google Workspace also works over OIDC: set up the **OAuth consent screen** in the Google Cloud console with the user type **Internal**, so only accounts in your Workspace can sign in, create an **OAuth client ID** of type **Web application** with the OIDC redirect URI, and use `https://accounts.google.com` as the issuer.

## 3. Save the connection

Back on the **Single sign-on** page:

- **SAML**: pick SAML, then either paste the metadata URL or choose **A file** and upload the metadata file (Google Workspace gives only a file).
- **OIDC**: pick OIDC and paste the issuer, client ID and client secret. The secret goes to the sign-in service and is not shown again.

Choose whether people join as members or admins, and press **Set up**.

## 4. Prove your email domain

Add each email domain your people use. The page shows a TXT record to publish at `_tsp-sso.<domain>`. Once your DNS has it, press **Verify**. Only verified domains send people to your provider, and a domain belongs to one organization.

## 5. Try it, then switch it on

1. Press **Switch on**.
2. Sign in once yourself at `/app/company-sign-in` with your work address. It should open your provider and bring you back signed in.
3. When that works, press **Require it** if everyone on your domains should sign in this way. You can only require it after signing in through your provider once, so a mistake in the setup can't lock you out.

## If something goes wrong

- **The provider says the app or user isn't assigned**: assign the person or their group to the app in your provider.
- **You come back to the usual sign-in page**: the domain isn't verified yet, or single sign-on is switched off.
- **Someone is told to sign in through their company**: their domain requires it. The web app offers a button that takes them through it.
- **The connection stops working after a deploy**: the API offers every switched-on connection again when it starts. If it still fails, save the connection once more.
