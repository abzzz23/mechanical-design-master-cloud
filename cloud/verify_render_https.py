"""Verify the deployed MDM service via HTTPS. Standard-library only.
Token is prompted without echo. Never put it in Git, chat or command history.
Run locally or from a trusted Codespace with network access.
"""
import base64
import getpass
import hashlib
import json
import os
import sys
import ssl
import time
import urllib.error
import urllib.request

BASE = "https://mechanical-design-master-cloud-dev.onrender.com"
VERSION = "2025-11-25"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


opener = urllib.request.build_opener(
    NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
)


def verify(public_only=False):
    with opener.open(BASE + "/healthz", timeout=120) as response:
        health = json.load(response)
    if health.get("service") != "mdm-cloud" or health.get("configured") is not True:
        raise RuntimeError("Unexpected health response")
    print("PASS: public HTTPS health check")
    token = ""
    seq = 0

    def request(method, params=None, auth=True, notification=False):
        nonlocal seq
        seq += 1
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            payload["id"] = seq
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": VERSION,
        }
        if auth:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(BASE + "/mcp", json.dumps(payload).encode(), headers)
        with opener.open(req, timeout=120) as response:
            if notification:
                if response.status != 202:
                    raise RuntimeError("Unexpected notification status")
                return None
            obj = json.load(response)
        if obj.get("id") != seq or "result" not in obj:
            raise RuntimeError("Unexpected JSON-RPC response")
        return obj["result"]

    def call(name, args):
        result = request("tools/call", {"name": name, "arguments": args})
        if result.get("isError") is not False:
            raise RuntimeError("Tool failed: " + name)
        return result["structuredContent"]

    try:
        request("tools/list", auth=False)
    except urllib.error.HTTPError as exc:
        if exc.code != 401:
            raise
    else:
        raise RuntimeError("Unauthenticated request was accepted")
    print("PASS: unauthenticated MCP rejected with HTTP 401")
    if public_only:
        print("PUBLIC_HTTPS_CHECK_OK (no authenticated solve performed)")
        return
    token = os.environ.get("MDM_DEV_TOKEN", "").strip()
    if not token and os.environ.get("CI") != "true":
        token = getpass.getpass("MDM_DEV_TOKEN (hidden input): ").strip()
    if len(token) < 32:
        raise RuntimeError("BLOCKED: configure repository Actions secret MDM_DEV_TOKEN; no solve performed")
    hello = request("initialize", {
        "protocolVersion": VERSION,
        "capabilities": {},
        "clientInfo": {"name": "mdm-https-verifier", "version": "1.0"}
    })
    if hello.get("protocolVersion") != VERSION:
        raise RuntimeError("Unexpected protocol version")
    request("notifications/initialized", notification=True)
    names = {item["name"] for item in request("tools/list")["tools"]}
    expected = {"get_solver_capabilities", "solve_tet4_static", "upload_step",
                "submit_pro_fea", "get_pro_job", "read_pro_artifact", "delete_pro_job"}
    if not expected <= names:
        raise RuntimeError("Expected tools missing")
    caps = call("get_solver_capabilities", {})
    if caps["professional"]["professional_static"] != "AVAILABLE":
        raise RuntimeError("Professional solver not available")
    print("PASS: HTTPS MCP initialization and 7 tools")
    jid = call("submit_pro_fea", {"benchmark": True})["job_id"]
    state = None
    try:
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline:
            state = call("get_pro_job", {"job_id": jid})
            if state["state"] != "RUNNING":
                break
            time.sleep(2)
        if not state or state["state"] != "COMPLETED_NUMERICAL_CANDIDATE":
            raise RuntimeError("Real solver job did not complete")
        summary = state["summary"]
        stress = summary["max_von_mises_MPa"]
        displacement = summary["max_displacement_mm"]
        if not abs(stress - 10) < 1e-4 or not abs(displacement - 0.0106066017178) < 1e-7:
            raise RuntimeError("Analytical benchmark mismatch")
        print("PASS: actual solver", stress, "MPa,", displacement, "mm")
        hashes = {}
        for name in ("stress.svg", "displacement.svg", "job.frd"):
            data = bytearray()
            offset = 0
            while offset is not None:
                item = call("read_pro_artifact", {"job_id": jid, "name": name, "offset": offset})
                if item["offset"] != offset or item["bytes"] > 16 * 1024**2:
                    raise RuntimeError("Invalid artifact metadata")
                data.extend(base64.b64decode(item["base64"], validate=True))
                if len(data) > item["bytes"]:
                    raise RuntimeError("Invalid artifact length")
                nxt = item["next_offset"]
                if nxt is not None and (nxt != len(data) or nxt <= offset):
                    raise RuntimeError("Invalid next offset")
                offset = nxt
            digest = hashlib.sha256(data).hexdigest()
            if len(data) != item["bytes"] or digest != item["sha256"]:
                raise RuntimeError("Artifact hash mismatch")
            hashes[name] = digest
        print("PASS: actual result file hashes", json.dumps(hashes))
    finally:
        if state and state["state"] != "RUNNING":
            if call("delete_pro_job", {"job_id": jid}).get("deleted") is not True:
                raise RuntimeError("Benchmark cleanup failed")
            print("PASS: benchmark cleanup")
    print("REAL_RENDER_HTTPS_BENCHMARK_OK")


if __name__ == "__main__":
    verify(public_only='--public-only' in sys.argv[1:])
