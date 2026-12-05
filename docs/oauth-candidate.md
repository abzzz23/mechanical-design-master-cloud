# OAuth 2.1 resource-server configuration (candidate)

The service implements the MCP resource-server half only. It does not issue authorization codes, refresh tokens, or register clients. The external identity provider must support OIDC discovery, authorization-code + PKCE (S256), CIMD or DCR, and echo the MCP resource URI into the access-token audience.

Canonical resource: https://mechanical-design-master-cloud-dev.onrender.com/mcp
Required scope: mdm:solve
Protected-resource metadata:
https://mechanical-design-master-cloud-dev.onrender.com/.well-known/oauth-protected-resource/mcp

## Auth0 setup

1. Create a Free Auth0 tenant. Do not add a payment method or enable paid add-ons.
2. Dashboard -> Applications -> APIs -> Create API.
   - Identifier must exactly equal the canonical resource URI above.
   - Signing algorithm: RS256.
   - Enable RBAC and add permission mdm:solve.
3. Enable the tenant's default audience as that API identifier, following the OpenAI authenticated MCP scaffold. Enable offline access / refresh tokens so ChatGPT can renew the grant.
4. Dashboard -> Settings -> Advanced: enable Client ID Metadata Document (CIMD) registration. Import the ChatGPT CIMD URL shown by the ChatGPT connection UI; do not guess or hard-code a client ID before the connection exists.
5. Grant that CIMD client user-delegated access to the API and the mdm:solve scope. Create a test user and assign the permission.
6. Check the tenant's OIDC discovery document and JWKS endpoint.

## Render environment

Set only after a real Auth0 tenant and ChatGPT CIMD client have been created:
- MDM_OAUTH_ENABLED=1
- MDM_OAUTH_ISSUER=https://YOUR_TENANT_DOMAIN/
- MDM_OAUTH_CLIENT_ID=EXACT_CHATGPT_CIMD_CLIENT_ID
- MDM_OAUTH_JWKS_URL=https://YOUR_TENANT_DOMAIN/.well-known/jwks.json
- Optional MDM_OAUTH_ALLOWED_SUBJECTS=comma-separated Auth0 sub values. If unset, any user in the configured Auth0 tenant who receives mdm:solve from the approved client can connect.

The service validates RS256 signature, issuer, audience, subject, client, expiry, issued-at, optional resource claim and scope. OAuth mode disables the legacy MDM_DEV_TOKEN bypass. The JWT subject is used as the per-user owner namespace for upload/job access. Each subject can retain four jobs and four uploads; the instance retains twelve jobs/uploads total and has one global solver slot. Jobs are in-memory and restart erases them. Upload hashes still require operator approval; arbitrary user STEP uploads are not enabled until native CAD parser isolation is strengthened.

## Public HTTPS verification

After enabling OAuth, run `python3 cloud/verify_render_https.py --oauth --public-only` to check discovery metadata, public tool metadata and the authentication challenge. Run `python3 cloud/verify_render_https.py --oauth` with a current access token from the configured client to verify a real benchmark and the result files. The verifier reads `MDM_OAUTH_ACCESS_TOKEN` or prompts without echoing it. The GitHub Actions HTTPS workflow continues to use the existing developer-token secret while the development deployment is in developer-token mode.

Before public release, verify a genuine ChatGPT authorization-code + PKCE flow, refresh-token renewal, revocation, multiple-user isolation, and an actual solver job via the public HTTPS endpoint. Never put client secrets, access tokens, refresh tokens, or private keys in Git or this document.
