"""OAuth 2.1 resource-server verification; identity issuance remains external."""
import hmac
import json
import os
from dataclasses import dataclass
from urllib.parse import urlsplit
import jwt

RESOURCE = "https://mechanical-design-master-cloud-dev.onrender.com/mcp"
METADATA = "https://mechanical-design-master-cloud-dev.onrender.com/.well-known/oauth-protected-resource/mcp"
SCOPE = "mdm:solve"
DOCS = "https://github.com/abzzz23/mechanical-design-master-cloud/blob/feature/cloud-mcp-scaffold/docs/oauth-candidate.md"

@dataclass(frozen=True)
class Config:
    issuer: str
    allowed_subjects: tuple
    client: str
    jwks: tuple
    jwks_client: object = None

def load_config():
    if os.environ.get("MDM_OAUTH_ENABLED") != "1":
        return None
    issuer = os.environ.get("MDM_OAUTH_ISSUER", "")
    u = urlsplit(issuer)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError("Invalid OAuth issuer configuration")
    allowed = tuple(x.strip() for x in os.environ.get("MDM_OAUTH_ALLOWED_SUBJECTS", "").split(",") if x.strip())
    client = os.environ.get("MDM_OAUTH_CLIENT_ID", "")
    raw = os.environ.get("MDM_OAUTH_JWKS", "")
    jwks_url = os.environ.get("MDM_OAUTH_JWKS_URL", "")
    if not client or bool(raw) == bool(jwks_url) or len(raw) > 65536:
        raise ValueError("Configure client and exactly one public JWKS source")
    keys = {}
    client_obj = None
    if raw:
        document = json.loads(raw)
        if not isinstance(document, dict) or not isinstance(document.get("keys"), list) or not 1 <= len(document["keys"]) <= 12:
            raise ValueError("Invalid JWKS")
        for key in document["keys"]:
            if not isinstance(key, dict):
                raise ValueError("Invalid JWK")
            if key.get("kty") != "RSA" or key.get("use", "sig") != "sig" or key.get("alg", "RS256") != "RS256":
                continue
            kid = key.get("kid")
            if not isinstance(kid, str) or not kid or kid in keys or len(kid) > 256:
                raise ValueError("Invalid or duplicate key ID")
            if any(name in key for name in ("d", "p", "q", "dp", "dq", "qi", "oth")):
                raise ValueError("Only public verification keys are allowed")
            public = jwt.PyJWK.from_dict(key, algorithm="RS256").key
            if public.key_size < 2048:
                raise ValueError("RSA key too small")
            keys[kid] = public
        if not keys:
            raise ValueError("No supported verification keys")
    else:
        jw = urlsplit(jwks_url)
        if jw.scheme != "https" or not jw.hostname or jw.hostname.lower() != u.hostname.lower() or jw.username or jw.password or jw.query or jw.fragment:
            raise ValueError("JWKS URL must be HTTPS on the configured issuer host")
        client_obj = jwt.PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300, timeout=5)
    return Config(issuer, allowed, client, tuple(keys.items()), client_obj)

def oauth_valid(token, config):
    if not config or not isinstance(token, str) or len(token) > 8192:
        return False
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or header.get("crit") or header.get("jku") or header.get("x5u"):
            return False
        if config.jwks_client is not None:
            key = config.jwks_client.get_signing_key_from_jwt(token).key
        else:
            key = dict(config.jwks).get(header.get("kid"))
        if key is None:
            return False
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=config.issuer,
                            audience=RESOURCE, options={"require": ["iss", "sub", "aud", "exp", "iat"]})
        aud = claims.get("aud")
        if not (aud == RESOURCE or isinstance(aud, list) and RESOURCE in aud):
            return False
        if "resource" in claims and claims["resource"] != RESOURCE:
            return False
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or (config.allowed_subjects and subject not in config.allowed_subjects):
            return None
        clients = [claims[k] for k in ("client_id", "azp") if k in claims]
        if not clients or any(value != config.client for value in clients):
            return False
        scope = claims.get("scope")
        return claims if isinstance(scope, str) and SCOPE in scope.split() else None
    except Exception:
        return None

def authenticate(header, config, dev_token):
    if not isinstance(header, str) or len(header) > 8200 or not header.startswith("Bearer "):
        return False
    token = header[7:]
    # Enabling OAuth disables the legacy developer-token bypass.
    if config is not None:
        claims = oauth_valid(token, config)
        return claims["sub"] if claims else None
    return "developer" if len(dev_token) >= 32 and hmac.compare_digest(token.encode(), dev_token.encode()) else None

def metadata(config):
    return {"resource": RESOURCE, "authorization_servers": [config.issuer],
            "scopes_supported": [SCOPE], "resource_documentation": DOCS,
            "bearer_methods_supported": ["header"]}

def challenge(config):
    if config is None:
        return 'Bearer'
    return 'Bearer resource_metadata="' + METADATA + '", scope="' + SCOPE + '", error="invalid_token", error_description="Authentication required"'
