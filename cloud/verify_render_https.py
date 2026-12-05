"""Verify the deployed MCP service and its real solver over HTTPS."""
import argparse, base64, getpass, hashlib, json, os, ssl, time, urllib.request
BASE="https://mechanical-design-master-cloud-dev.onrender.com"
VERSION="2025-11-25"
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl): return None
opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
def verify(public_only=False, oauth=False):
    with opener.open(BASE+"/healthz",timeout=120) as r: health=json.load(r)
    if health.get("service")!="mdm-cloud" or health.get("configured") is not True: raise RuntimeError("Unexpected health")
    expected_mode = "oauth" if oauth else "developer-token"
    if health.get("auth_mode") != expected_mode:
        raise RuntimeError(f"Expected Render auth mode {expected_mode}")
    print("PASS: HTTPS health", expected_mode)
    metadata_url = BASE + "/.well-known/oauth-protected-resource/mcp"
    if oauth:
        with opener.open(metadata_url, timeout=30) as response:
            metadata = json.load(response)
        if (metadata.get("resource") != BASE + "/mcp"
                or "mdm:solve" not in metadata.get("scopes_supported", [])
                or not metadata.get("authorization_servers")):
            raise RuntimeError("Unexpected OAuth protected-resource metadata")
        print("PASS: HTTPS OAuth protected-resource metadata")
    seq=0
    def rpc(method,params=None,token=None,notification=False):
        nonlocal seq
        seq+=1; payload={"jsonrpc":"2.0","method":method,"params":params or {}}
        if not notification: payload["id"]=seq
        headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","MCP-Protocol-Version":VERSION}
        if token: headers["Authorization"]="Bearer "+token
        req=urllib.request.Request(BASE+"/mcp",json.dumps(payload).encode(),headers)
        with opener.open(req,timeout=120) as r:
            if notification:
                if r.status!=202: raise RuntimeError("notification status")
                return None
            obj=json.load(r)
        if obj.get("id")!=seq or "result" not in obj: raise RuntimeError("bad JSON-RPC response")
        return obj["result"]
    def call(name,args,token=None):
        result=rpc("tools/call",{"name":name,"arguments":args},token)
        if result.get("isError") is not False: raise RuntimeError("tool failed "+name)
        return result["structuredContent"]
    tools=rpc("tools/list")["tools"]
    if len(tools)!=7: raise RuntimeError("tool count")
    protected=next(t for t in tools if t["name"]=="submit_pro_fea")
    if protected.get("_meta",{}).get("securitySchemes")!=[{"type":"oauth2","scopes":["mdm:solve"]}]: raise RuntimeError("tool OAuth scheme missing")
    public=call("get_solver_capabilities",{})
    if public["professional"]["professional_static"]!="AVAILABLE": raise RuntimeError("solver unavailable")
    denied=rpc("tools/call",{"name":"submit_pro_fea","arguments":{"benchmark":True}})
    if denied.get("isError") is not True or "mcp/www_authenticate" not in denied.get("_meta",{}):
        raise RuntimeError("unauthenticated tool call did not return OAuth challenge")
    if oauth and f'resource_metadata="{metadata_url}"' not in denied["_meta"]["mcp/www_authenticate"][0]:
        raise RuntimeError("OAuth challenge did not point to protected-resource metadata")
    print("PASS: public tools/list/capabilities; protected tool challenge")
    if public_only:
        print("PUBLIC_HTTPS_CHECK_OK")
        return
    credential = "MDM_OAUTH_ACCESS_TOKEN" if oauth else "MDM_DEV_TOKEN"
    token = os.environ.get(credential, "").strip()
    if not token and os.environ.get("CI") != "true":
        token = getpass.getpass(f"{credential} (hidden): ").strip()
    if not token or (not oauth and len(token) < 32):
        raise RuntimeError(f"Missing or invalid {credential}")
    hello=rpc("initialize",{"protocolVersion":VERSION,"capabilities":{},"clientInfo":{"name":"mdm-https-verifier","version":"1.1"}},token)
    if hello.get("protocolVersion")!=VERSION: raise RuntimeError("protocol mismatch")
    rpc("notifications/initialized",notification=True,token=token)
    jid=call("submit_pro_fea",{"benchmark":True},token)["job_id"]
    state=None
    try:
        end=time.monotonic()+110
        while time.monotonic()<end:
            state=call("get_pro_job",{"job_id":jid},token)
            if state["state"]!="RUNNING": break
            time.sleep(2)
        if not state or state["state"]!="COMPLETED_NUMERICAL_CANDIDATE": raise RuntimeError("solver job failed")
        s=state["summary"]; stress=s["max_von_mises_MPa"]; disp=s["max_displacement_mm"]
        if abs(stress-10)>=1e-4 or abs(disp-.0106066017178)>=1e-7: raise RuntimeError("analytical mismatch")
        print("PASS: actual remote solver",stress,"MPa",disp,"mm")
        for name in ("stress.svg","displacement.svg","job.frd"):
            data=bytearray(); offset=0
            while offset is not None:
                item=call("read_pro_artifact",{"job_id":jid,"name":name,"offset":offset},token)
                data.extend(base64.b64decode(item["base64"],validate=True)); offset=item["next_offset"]
            if len(data)!=item["bytes"] or hashlib.sha256(data).hexdigest()!=item["sha256"]: raise RuntimeError("artifact hash mismatch")
        print("PASS: artifact SHA-256")
    finally:
        if state and state["state"]!="RUNNING": call("delete_pro_job",{"job_id":jid},token)
    print("REAL_RENDER_HTTPS_BENCHMARK_OK")
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-only", action="store_true", help="Skip authenticated solving")
    parser.add_argument("--oauth", action="store_true", help="Expect OAuth and use a provider-issued access token")
    args = parser.parse_args()
    verify(public_only=args.public_only, oauth=args.oauth)
