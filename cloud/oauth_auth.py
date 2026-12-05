"""Optional OAuth resource-server validation for one approved operator.
External provider handles authorization-code + PKCE and client registration.
Public JWKS must be explicitly provisioned. Not an authorization server.
"""
import hmac
import json
import os
from dataclasses import dataclass
from urllib.parse import urlsplit
import jwt

RESOURCE = "https://mechanical-design-master-cloud-dev.onrender.com/mcp"
METADATA = "https://mechanical-design-master-cloud-dev.onrender.com/.well-known/oauth-protected-resource/mcp"
SCOPE = "mdm:solve"

@dataclass(frozen=True)
class Config:
    issuer: str
    owner: str
    client: str
    jwks: tuple

def load_config():
    if os.environ.get("MDM_OAUTH_ENABLED") != "1":
        return None
    issuer = os.environ.get("MDM_OAUTH_ISSUER", "")
    u = urlsplit(issuer)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("Invalid OAuth issuer configuration")
    owner = os.environ.get("MDM_OAUTH_OWNER_SUB", "")
    client = os.environ.get("MDM_OAUTH_CLIENT_ID", "")
    raw = os.environ.get("MDM_OAUTH_JWKS", "")
    if not owner or not client or not raw or len(raw) > 65536:
        raise ValueError("Incomplete OAuth configuration")
    keys = json.loads(raw)["keys"]
    if not isinstance(keys, list) or not 1 <= len(keys) <= 12:
        raise ValueError("Invalid JWKS")
    result = {}
    for key in keys:
        if not isinstance(key, dict):
            raise ValueError("Invalid JWK")
        if key.get("kty") != "RSA" or key.get("use", "sig") != "sig" or key.get("alg", "RS256") != "RS256":
            continue
        kid = key.get("kid")
        if not isinstance(kid, str) or not kid or kid in result or len(kid) > 256:
            raise ValueError("Invalid or duplicate key ID")
        if any(name in key for name in ("d", "p", "q", "dp", "dq", "qi", "oth")):
            raise ValueError("Only public verification keys are allowed")
        public = jwt.PyJWK.from_dict(key, algorithm="RS256").key
        if public.key_size < 2048:
            raise ValueError("RSA key too small")
        result[kid] = public
    if not result:
        raise ValueError("No supported verification keys")
    return Config(issuer, owner, client, tuple(result.items()))

def oauth_valid(token, config):
    if not config or len(token) > 8192:
        return False
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or header.get("crit") or header.get("jku") or header.get("x5u"):
            return False
        key = dict(config.jwks).get(header.get("kid"))
        if key is None:
            return False
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=config.issuer,
                            audience=RESOURCE, options={"require": ["iss", "sub", "aud", "exp", "iat"], "strict_aud": True})
        if claims.get("sub") != config.owner:
            return False
        client = claims.get("client_id", claims.get("azp"))
        if client != config.client or ("azp" in claims and claims["azp"] != config.client):
            return False
        scope = claims.get("scope")
        return isinstance(scope, str) and SCOPE in scope.split()
    except (jwt.PyJWTError, ValueError, TypeError, KeyError):
        return False

def authenticate(header, config, dev_token):
    if not isinstance(header, str) or len(header) > 8200 or not header.startswith("Bearer "):
        return False
    token = header[7:]
    if len(dev_token) >= 32 and hmac.compare_digest(token.encode(), dev_token.encode()):
        return True
    return oauth_valid(token, config)

def metadata(config):
    return {"resource": RESOURCE, "authorization_servers": [config.issuer],
            "scopes_supported": [SCOPE], "bearer_methods_supported": ["header"]}
