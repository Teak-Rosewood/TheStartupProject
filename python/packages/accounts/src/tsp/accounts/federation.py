"""Keep an organization's single sign-on connection in the user pool (Cognito).

:class:`~tsp.accounts.sso.Sso` stores the connection; a :class:`Federation` makes the identity
provider exist in the pool and offers it on the app clients only while the connection is on.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

import aioboto3

SAML_EMAIL = "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress"

# UpdateUserPoolClient resets every setting it is not sent, so these are copied from the
# client as it stands and only SupportedIdentityProviders is changed.
_CLIENT_FIELDS = (
    "ClientName",
    "RefreshTokenValidity",
    "AccessTokenValidity",
    "IdTokenValidity",
    "TokenValidityUnits",
    "ReadAttributes",
    "WriteAttributes",
    "ExplicitAuthFlows",
    "SupportedIdentityProviders",
    "CallbackURLs",
    "LogoutURLs",
    "DefaultRedirectURI",
    "AllowedOAuthFlows",
    "AllowedOAuthScopes",
    "AllowedOAuthFlowsUserPoolClient",
    "AnalyticsConfiguration",
    "PreventUserExistenceErrors",
    "EnableTokenRevocation",
    "EnablePropagateAdditionalUserContextData",
    "AuthSessionValidity",
    "RefreshTokenRotation",
)


class Federation(Protocol):
    async def put(
        self, provider: str, protocol: str, settings: dict[str, Any], secret: str | None
    ) -> None: ...

    async def offer(self, provider: str, on: bool) -> None: ...

    async def delete(self, provider: str) -> None: ...


def provider_request(
    provider: str, protocol: str, settings: dict[str, Any], secret: str | None
) -> dict[str, Any]:
    """The identity provider as Cognito takes it, from a connection's cleaned settings."""
    if protocol == "saml":
        return {
            "ProviderName": provider,
            "ProviderType": "SAML",
            "ProviderDetails": {
                **(
                    {"MetadataFile": settings["metadata_xml"]}
                    if settings.get("metadata_xml")
                    else {"MetadataURL": settings["metadata_url"]}
                ),
                "IDPSignout": "false",
            },
            "AttributeMapping": {"email": SAML_EMAIL},
        }
    details = {
        "client_id": settings["client_id"],
        "oidc_issuer": settings["issuer"],
        "authorize_scopes": "openid email profile",
        "attributes_request_method": "GET",
    }
    if secret:
        details["client_secret"] = secret
    return {
        "ProviderName": provider,
        "ProviderType": "OIDC",
        "ProviderDetails": details,
        "AttributeMapping": {"email": "email", "email_verified": "email_verified"},
    }


def offered(current: Sequence[str], provider: str, on: bool) -> list[str]:
    rest = [p for p in current if p != provider]
    return [*rest, provider] if on else rest


class CognitoFederation:
    """``user_pool_id`` and the app ``client_ids`` people sign in through (the web app's)."""

    def __init__(
        self,
        user_pool_id: str,
        client_ids: Sequence[str],
        region: str | None = None,
        session: Any = None,
    ) -> None:
        self.pool = user_pool_id
        self.client_ids = list(client_ids)
        self._region = region
        self._session = session or aioboto3.Session()

    def _client(self) -> Any:
        return self._session.client("cognito-idp", region_name=self._region)

    async def put(
        self, provider: str, protocol: str, settings: dict[str, Any], secret: str | None
    ) -> None:
        req = provider_request(provider, protocol, settings, secret)
        async with self._client() as c:
            try:
                await c.describe_identity_provider(UserPoolId=self.pool, ProviderName=provider)
            except c.exceptions.ResourceNotFoundException:
                await c.create_identity_provider(UserPoolId=self.pool, **req)
                return
            req.pop("ProviderType")
            await c.update_identity_provider(UserPoolId=self.pool, **req)

    async def offer(self, provider: str, on: bool) -> None:
        async with self._client() as c:
            for client_id in self.client_ids:
                got = await c.describe_user_pool_client(UserPoolId=self.pool, ClientId=client_id)
                current = got["UserPoolClient"]
                update = {k: current[k] for k in _CLIENT_FIELDS if k in current}
                update["SupportedIdentityProviders"] = offered(
                    current.get("SupportedIdentityProviders", []), provider, on
                )
                await c.update_user_pool_client(UserPoolId=self.pool, ClientId=client_id, **update)

    async def delete(self, provider: str) -> None:
        await self.offer(provider, False)
        async with self._client() as c:
            try:
                await c.delete_identity_provider(UserPoolId=self.pool, ProviderName=provider)
            except c.exceptions.ResourceNotFoundException:
                return
