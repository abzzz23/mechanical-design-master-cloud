"""Real localhost HTTP smoke test against a running Docker service."""
import base64, hashlib, json, os, time, urllib.request
url='http://127.0.0.1:10000/mcp'
def rpc(method,params=None):
    data=json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params or {}}).encode()
    req=urllib.request.Request(url,data=data,headers={'Authorization':'Bearer '+os.environ['MDM_DEV_TOKEN'],'Accept':'application/json, text/event-stream','Content-Type':'application/json','MCP-Protocol-Version':'2025-11-25'})
    with urllib.request.urlopen(req,timeout=10) as response:
        return json.load(response)['result']
def call(name,args):
    r=rpc('tools/call',{'name':name,'arguments':args})
    assert not r['isError'],r
    return r['structuredContent']
assert rpc('initialize',{'protocolVersion':'2025-11-25'})['protocolVersion']=='2025-11-25'
assert len(rpc('tools/list')['tools'])==7
assert call('get_solver_capabilities',{})['professional']['professional_static']=='AVAILABLE'
jid=call('submit_pro_fea',{'benchmark':True})['job_id']
deadline=time.monotonic()+100
while time.monotonic()<deadline:
    r=call('get_pro_job',{'job_id':jid})
    if r['state']!='RUNNING': break
    time.sleep(.5)
assert r['state']=='COMPLETED_NUMERICAL_CANDIDATE',r
assert abs(r['summary']['max_von_mises_MPa']-10)<1e-4,r
assert abs(r['summary']['max_displacement_mm']-.0106066017178)<1e-7,r
for name in ['stress.svg','displacement.svg','job.frd']:
    data=b''; offset=0
    while offset is not None:
        item=call('read_pro_artifact',{'job_id':jid,'name':name,'offset':offset})
        data+=base64.b64decode(item['base64']); offset=item['next_offset']
    assert len(data)==item['bytes'] and hashlib.sha256(data).hexdigest()==item['sha256']
assert call('delete_pro_job',{'job_id':jid})['deleted']
print('REAL_CONTAINER_HTTP_BENCHMARK_OK',r['summary']['max_von_mises_MPa'],r['summary']['max_displacement_mm'])
