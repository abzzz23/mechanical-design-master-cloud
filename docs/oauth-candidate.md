# Optional single-operator OAuth resource-server adapter

Candidate, not live OAuth authorization. Existing Render deployment passed the
authenticated real HTTPS benchmark on 2026-12-05 (Actions run 47481668414).
No third-party identity provider has been provisioned. The adapter does not
implement authorization-code issuance, PKCE, or client registration itself.
See https://developers.openai.com/plugins/build/auth for client requirements.

Keep MDM_OAUTH_ENABLED unset until the identity provider has been configured
and a genuine OAuth flow has been tested. Requires a provider issuing signed
RS256 access tokens with exact resource audience, sub, authorized client ID,
scope mdm:solve, expiry and issuance time. Configure these Render variables:
MDM_OAUTH_ENABLED=1, MDM_OAUTH_ISSUER, MDM_OAUTH_OWNER_SUB,
MDM_OAUTH_CLIENT_ID, MDM_OAUTH_JWKS (public keys only). Static JWKS requires
operator rotation. Reject unknown key IDs, algorithm changes, wrong issuer,
audience, client, subject, missing scope and expired tokens. Metadata discovery
is exposed only when enabled. Existing developer token stays supported.
All authenticated sessions share one operator's job store; not multi-tenant.
Do not enable public signup or distribute this as a multi-user plugin.
Test actual provider authorization, token refresh and revocation behavior,
MCP Inspector and ChatGPT connection before shipping. No secrets in Git.
