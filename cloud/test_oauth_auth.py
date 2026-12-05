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
                 "MDM_OAUTH_ALLOWED_SUBJECTS":"owner", "MDM_OAUTH_CLIENT_ID":"client",
                 "MDM_OAUTH_JWKS":json.dumps({"keys":[key]}), "MDM_DEV_TOKEN":"t"*40}.items():
        monkeypatch.setenv(k,v)
    def token(**changes):
        now = int(time.time())
        claims = dict(iss="https://issuer.example/", aud=a.RESOURCE, sub="owner", azp="client",
                      scope=a.SCOPE, iat=now-1, exp=now+300)
        claims.update(changes)
        return jwt.encode(claims, priv, algorithm="RS256", headers={"kid":"test"})
    return token

def rpc(c,method,params=None,token=None):
    headers={"Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-11-25"}
    if token is not None: headers["Authorization"]="Bearer "+token
    return c.post("/mcp",headers=headers,json={"jsonrpc":"2.0","id":1,"method":method,"params":params or {}})

def protected_call(c,token=None):
    return rpc(c,"tools/call",{"name":"upload_step","arguments":{"base64":"bad","sha256":"bad"}},token)

def test_metadata_and_tool_security(settings):
    config=a.load_config()
    assert config is not None
    c=TestClient(pro_server.app)
    meta=c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert meta["resource"]==a.RESOURCE and meta["authorization_servers"]==["https://issuer.example/"]
    assert a.SCOPE in meta["scopes_supported"]
    tools=rpc(c,"tools/list").json()["result"]["tools"]
    schemes={t["name"]:t["_meta"]["securitySchemes"] for t in tools}
    assert schemes["get_solver_capabilities"]==[{"type":"noauth"}]
    assert schemes["upload_step"]==[{"type":"oauth2","scopes":[a.SCOPE]}]

def test_unauthenticated_tool_call_triggers_oauth(settings):
    c=TestClient(pro_server.app)
    r=protected_call(c)
    result=r.json()["result"]
    assert r.status_code==200 and result["isError"] is True
    assert a.METADATA in result["_meta"]["mcp/www_authenticate"][0]
    assert 'error="invalid_token"' in result["_meta"]["mcp/www_authenticate"][0]
    assert 'error_description="Authentication required"' in result["_meta"]["mcp/www_authenticate"][0]
    assert a.METADATA in r.headers["WWW-Authenticate"]

def test_noauth_capabilities(settings):
    c=TestClient(pro_server.app)
    r=rpc(c,"tools/call",{"name":"get_solver_capabilities","arguments":{}})
    assert r.status_code==200 and r.json()["result"]["isError"] is False

def test_valid_oauth_and_legacy_disabled(settings):
    c=TestClient(pro_server.app)
    assert protected_call(c,settings()).json()["result"]["isError"] is True
    # Invalid payload proves authentication passed and reached tool validation.
    assert "mcp/www_authenticate" not in protected_call(c,settings()).json()["result"].get("_meta",{})
    assert protected_call(c,"t"*40).json()["result"]["_meta"]["mcp/www_authenticate"]

@pytest.mark.parametrize("changes",[
    {"aud":"https://other.example/mcp"},{"aud":["https://other.example/mcp","https://other.example/userinfo"]},
    {"iss":"https://other.example/"},{"sub":"stranger"},{"azp":"other-client"},
    {"scope":"openid"},{"scope":""},{"exp":1},{"iat":4102444800},
    {"client_id":"client","azp":"other-client"},{"resource":"https://other.example/mcp"}])
def test_invalid_claims(settings,changes):
    result=protected_call(TestClient(pro_server.app),settings(**changes)).json()["result"]
    assert result["isError"] is True and "_meta" in result

def test_audience_array(settings):
    token=settings(aud=[a.RESOURCE,"https://issuer.example/userinfo"])
    result=protected_call(TestClient(pro_server.app),token).json()["result"]
    assert "mcp/www_authenticate" not in result.get("_meta",{})

def test_wrong_signature(settings):
    priv=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    token=jwt.encode(jwt.decode(settings(),options={"verify_signature":False}),priv,algorithm="RS256",headers={"kid":"test"})
    assert "_meta" in protected_call(TestClient(pro_server.app),token).json()["result"]

def test_dev_token_disabled_when_oauth_enabled(monkeypatch,settings):
    c=TestClient(pro_server.app)
    assert protected_call(c,"t"*40).json()["result"]["_meta"]
    monkeypatch.delenv("MDM_OAUTH_ENABLED")
    assert protected_call(c,"t"*40).json()["result"]["isError"] is True

def test_multi_user_data_isolation(monkeypatch,settings,tmp_path):
    from cloud import jobs
    import base64, hashlib
    c=TestClient(pro_server.app)
    monkeypatch.delenv("MDM_OAUTH_ALLOWED_SUBJECTS")
    one=settings()
    two=settings(sub="auth0|second-user")
    payload=b"ISO-10303-21;\nEND-ISO-10303-21;"
    digest=hashlib.sha256(payload).hexdigest()
    monkeypatch.setenv("MDM_APPROVED_STEP_SHA256",digest)
    uploaded=rpc(c,"tools/call",{"name":"upload_step","arguments":{"base64":base64.b64encode(payload).decode(),"sha256":digest}},one).json()["result"]["structuredContent"]
    assert uploaded["upload_id"]
    foreign=rpc(c,"tools/call",{"name":"submit_pro_fea","arguments":{"benchmark":False,"upload_id":uploaded["upload_id"],"spec":jobs.SPEC}},two).json()["result"]
    assert foreign["isError"] and "Unknown approved upload" in foreign["content"][0]["text"]
    jid="private-job-id"; folder=tmp_path/"job"; folder.mkdir()
    jobs.JOBS[jid]={"owner":"owner","path":folder,"state":"COMPLETED_NUMERICAL_CANDIDATE","created":time.time(),"sizes":None}
    hidden=rpc(c,"tools/call",{"name":"get_pro_job","arguments":{"job_id":jid}},two).json()["result"]
    assert hidden["isError"] and "Unknown job" in hidden["content"][0]["text"]
    visible=rpc(c,"tools/call",{"name":"get_pro_job","arguments":{"job_id":jid}},one).json()["result"]
    assert visible["isError"] is False and visible["structuredContent"]["job_id"]==jid
    del jobs.JOBS[jid]
    jobs.UPLOADS.pop(uploaded["upload_id"],None)

def test_fail_closed_when_oauth_misconfigured(monkeypatch,settings):
    c=TestClient(pro_server.app)
    monkeypatch.delenv("MDM_OAUTH_JWKS")
    monkeypatch.delenv("MDM_OAUTH_JWKS_URL",raising=False)
    assert rpc(c,"tools/list").status_code==200
    assert protected_call(c,"t"*40).status_code==503
