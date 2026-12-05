# Original plugin V1.6.0 remote MCP integration (staged)

This directory contains the exact remote-server manifests to merge into the
existing Plugin Creator package after OAuth is configured and the live ChatGPT
authorization-code + PKCE test passes. Do not install/release this staged
configuration before the provider is enabled: the current Render service still
uses its legacy developer token and OAuth metadata is intentionally disabled.

## Files to merge

Portable Agent Plugins package:
- Copy mcp.json to the plugin root.
- Add "mcpServers": "./mcp.json" to the root plugin.json.
- Preserve every existing skill, metadata field, plugin identity, and version
  history; do not replace the package with a reduced manifest.

Codex compatibility package:
- Copy .mcp.json to the plugin root.
- Add "mcpServers": "./.mcp.json" to .codex-plugin/plugin.json.
- Keep the existing skills path and all existing mechanical design skills.

The remote server is OAuth-protected using CIMD and requests only mdm:solve.
No API key or Render developer token is embedded in the package. Each user
must authorize through the configured identity provider. Do not add .app.json:
this package uses a direct remote MCP declaration, not a pre-registered app ID.

## Release gates

1. Auth0 tenant exists and exposes OIDC discovery, RS256 JWKS, CIMD and PKCE.
2. Render environment contains valid OAuth issuer, client ID and JWKS URL.
3. Protected-resource metadata is reachable over HTTPS and matches the exact
   resource URI.
4. ChatGPT completes authorization-code + PKCE and refresh-token renewal.
5. Two different OAuth subjects cannot access each other's uploads/jobs.
6. Real HTTPS Gmsh + CalculiX benchmark and artifact hash test passes.
7. Only then update the original private Plugin Creator package to V1.6.0.

The current ChatGPT account is Plus. OpenAI's current Help Center says full
custom MCP write actions are available on Business and Enterprise/Edu, while
Plus does not have full custom MCP write access. Publicly published plugin
availability can vary by plan and surface. Test the installed package in the
actual target surface before claiming it works on ChatGPT web. Codex desktop
also supports remote MCP plugin configurations.

No paid Render resources or paid identity-provider add-ons are required for
this staged configuration.
