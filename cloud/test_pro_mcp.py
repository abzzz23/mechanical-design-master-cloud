import base64, hashlib, json, time, shutil
import pytest
from starlette.testclient import TestClient
from cloud import pro_server, jobs
from cloud.test_pro_fea import make_cube

def client(monkeypatch):
    monkeypatch.setenv('MDM_DEV_TOKEN','t'*40)
    c=TestClient(pro_server.app)
    headers={'Authorization':'Bearer '+'t'*40,'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-11-25'}
    def rpc(method,params=None):
        return c.post('/mcp',headers=headers,json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})
    def tool(name,args):
        return rpc('tools/call',{'name':name,'arguments':args}).json()['result']
    return c,rpc,tool

def test_guards(monkeypatch):
    c,rpc,tool=client(monkeypatch)
    bad=c.post('/mcp',headers={'Accept':'application/json, text/event-stream'},json={})
    assert bad.status_code==200 and 'error' in bad.json()
    assert rpc('initialize',{'protocolVersion':'2025-11-25'}).status_code==200
    tools=rpc('tools/list').json()['result']['tools']
    assert len(tools)==7
    assert tool('upload_step',{'base64':'bad','sha256':'bad'})['isError']
    assert tool('get_pro_job',{'job_id':'../../etc/passwd'})['isError']
    assert tool('read_pro_artifact',{'job_id':'bad','name':'../../etc/passwd'})['isError']

def test_real_http_job(monkeypatch,tmp_path):
    import gmsh
    assert shutil.which('ccx')
    c,rpc,tool=client(monkeypatch)
    p=tmp_path/'cube.step'; make_cube(p)
    raw=p.read_bytes(); digest=hashlib.sha256(raw).hexdigest()
    args={'base64':base64.b64encode(raw).decode(),'sha256':digest}
    assert tool('upload_step',args)['isError']
    monkeypatch.setenv('MDM_APPROVED_STEP_SHA256',digest)
    upload=tool('upload_step',args)['structuredContent']['upload_id']
    result=tool('submit_pro_fea',{'benchmark':False,'upload_id':upload,'spec':jobs.SPEC,'sizes':[.5,.3,.18],'tolerance':.02})
    assert not result['isError'],result
    jid=result['structuredContent']['job_id']
    end=time.monotonic()+95
    while time.monotonic()<end:
        state=tool('get_pro_job',{'job_id':jid})['structuredContent']
        if state['state']!='RUNNING': break
        time.sleep(.25)
    assert state['state']=='COMPLETED_NUMERICAL_CANDIDATE',state
    assert state['summary']['status']=='MESH_CHANGE_WITHIN_TOLERANCE'
    assert state['summary']['levels'][-1]['max_von_mises_MPa']==pytest.approx(10,rel=1e-5)
    for name in ['stress.svg','displacement.svg','results.vtk','job.frd','summary.json']:
        data=b''; offset=0
        while offset is not None:
            item=tool('read_pro_artifact',{'job_id':jid,'name':name,'offset':offset})['structuredContent']
            data+=base64.b64decode(item['base64']); offset=item['next_offset']
        assert len(data)==item['bytes'] and hashlib.sha256(data).hexdigest()==item['sha256']
        if name.endswith('.svg'): assert b'<polygon' in data and b'undeformed exterior' in data
        if name=='stress.svg':
            import re
            assert len(set(re.findall(rb'<polygon[^>]*fill=\"([^\"]+)',data)))==1
            from pathlib import Path
            Path('benchmark-output').mkdir(exist_ok=True); Path('benchmark-output/stress.svg').write_bytes(data)
        if name=='displacement.svg':
            from pathlib import Path
            Path('benchmark-output/displacement.svg').write_bytes(data)
    assert tool('read_pro_artifact',{'job_id':jid,'name':'../request.json'})['isError']
    assert tool('delete_pro_job',{'job_id':jid})['structuredContent']['deleted']
