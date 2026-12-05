import json
import time
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient
from cloud import oauth_auth as a, pro_server

@pytest.fixture
def settings(monkeypatch):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    key.update(kid="test", use="sig", alg="RS256")
    for k, v in {"MDM_OAUTH_ENABLED":"1", "MDM_OAUTH_ISSUER":"https://issuer.example/",
                 "MDM_OAUTH_OWNER_SUB":"owner", "MDM_OAUTH_CLIENT_ID":"client",
                 "MDM_OAUTH_JWKS":json.dumps({"keys":[key]}), "MDM_DEV_TOKEN":"t"*40}.items():
        monkeypatch.setenv(k,v)
    def token(**changes):
        now = int(time.time())
        claims = dict(iss="https://issuer.example/", aud=a.RESOURCE, sub="owner", azp="client",
                      scope=a.SCOPE, iat=now-1, exp=now+300)
        claims.update(changes)
        return jwt.encode(claims, priv, algorithm="RS256", headers={"kid":"test"})
    return token

def request(c, token=None):
    headers={"Accept":"application/json, text/event-stream"}
    if token is not None: headers["Authorization"]="Bearer "+token
    return c.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":"tools/list"})

def test_metadata_challenge(settings):
    c=TestClient(pro_server.app)
    assert c.get("/.well-known/oauth-protected-resource/mcp").json()==a.metadata(a.load_config())
    r=request(c)
    assert r.status_code==401 and a.METADATA in r.headers["WWW-Authenticate"]

def test_valid_and_legacy(settings):
    c=TestClient(pro_server.app)
    for token in (settings(),"t"*40):
        r=request(c,token)
        assert r.status_code==200 and len(r.json()["result"]["tools"])==7

@pytest.mark.parametrize("changes",[
    {"aud":"https://other.example/mcp"},{"aud":["https://other.example/mcp",a.RESOURCE]},
    {"iss":"https://other.example/"},{"sub":"stranger"},{"azp":"other-client"},
    {"scope":"openid"},{"scope":""},{"exp":1},{"iat":4102444800},
    {"client_id":"client","azp":"other-client"}])
def test_invalid_claims(settings,changes):
    assert request(TestClient(pro_server.app),settings(**changes)).status_code==401

def test_wrong_signature(settings):
    priv=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    token=jwt.encode(jwt.decode(settings(),options={"verify_signature":False}),priv,algorithm="RS256",headers={"kid":"test"})
    assert request(TestClient(pro_server.app),token).status_code==401

def test_unconfigured_and_fail_closed(monkeypatch,settings):
    c=TestClient(pro_server.app)
    monkeypatch.delenv("MDM_OAUTH_ENABLED")
    assert c.get("/.well-known/oauth-protected-resource/mcp").status_code==404
    assert request(c,"t"*40).status_code==200
    monkeypatch.setenv("MDM_OAUTH_ENABLED","1")
    monkeypatch.delenv("MDM_OAUTH_JWKS")
    assert request(c,"t"*40).status_code==503
