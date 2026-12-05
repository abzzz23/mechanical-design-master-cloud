import copy
import numpy as np
import pytest
from starlette.testclient import TestClient
from cloud.fea import solve
from cloud import server


def cube():
    x=[[0,0,0],[1,0,0],[1,1,0],[0,1,0],[0,0,1],[1,0,1],[1,1,1],[0,1,1]]
    t=[[0,1,2,6],[0,2,3,6],[0,3,7,6],[0,7,4,6],[0,4,5,6],[0,5,1,6]]
    f=[[0.,0.,0.] for _ in x]
    for i,w in [(1,2),(2,1),(5,1),(6,2)]: f[i][0]=10*w/6
    return {'units':'N-mm-MPa','nodes':x,'tets':t,'E_MPa':1000,'poisson':.25,
            'fixed_dofs':[[i,j] for i,p in enumerate(x) for j in range(3) if p[j]==0],'forces_N':f}


def test_affine_cube():
    s=cube(); r=solve(s); u=np.asarray(s['nodes'])*[.01,-.0025,-.0025]
    assert np.allclose(r['displacement_mm'],u,atol=1e-12)
    assert np.allclose(r['stress_MPa'],[[10,0,0,0,0,0]]*6,atol=1e-10)
    assert r['max_von_mises_MPa']==pytest.approx(10)
    assert np.allclose(r['force_balance_N'],0,atol=1e-10)
    assert np.allclose(r['moment_balance_Nmm'],0,atol=1e-10)
    assert r['strain_energy_Nmm']==pytest.approx(.05)
    assert r['relative_free_residual']<1e-12


def test_rotation_and_translation():
    s=cube(); s['nodes']=(np.asarray(s['nodes'])[:,[1,2,0]]+[5,-4,7]).tolist()
    s['forces_N']=np.asarray(s['forces_N'])[:,[1,2,0]].tolist()
    s['fixed_dofs']=[[i,(j+2)%3] for i,j in s['fixed_dofs']]
    r=solve(s); assert np.allclose(r['stress_MPa'],[[0,0,10,0,0,0]]*6,atol=1e-10)


@pytest.mark.parametrize('change',[{'units':'SI'},{'poisson':.5},{'E_MPa':float('nan')},
 {'fixed_dofs':[[0,0]]},{'tets':[[0,0,1,2]]},{'tets':[[0,1,2,99]]},{'forces_N':[[0,0,0]]*8}])
def test_reject(change):
    s=cube(); s.update(change)
    with pytest.raises(ValueError): solve(s)


def test_http(monkeypatch):
    monkeypatch.setenv('MDM_DEV_TOKEN','a'*32); monkeypatch.setattr(server,'LAST_RUN',0)
    c=TestClient(server.app); h={'Authorization':'Bearer '+'a'*32,'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-11-25'}
    def rpc(method,params=None):
        return c.post('/mcp',headers=h,json={'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})
    assert c.get('/healthz').json()['configured']
    assert c.post('/mcp',json={}).status_code==401
    assert rpc('initialize',{'protocolVersion':'2025-11-25'}).json()['result']['protocolVersion']=='2025-11-25'
    assert len(rpc('tools/list').json()['result']['tools'])==2
    assert rpc('tools/call',{'name':'get_solver_capabilities'}).json()['result']['structuredContent']['cfd']=='NOT_CONFIGURED'
    r=rpc('tools/call',{'name':'solve_tet4_static','arguments':cube()}).json()['result']
    assert not r['isError'] and r['structuredContent']['max_von_mises_MPa']==pytest.approx(10)
    assert len(r['structuredContent']['input_sha256'])==64
    assert rpc('tools/call',{'name':'solve_tet4_static','arguments':cube()}).json()['result']['isError']
    assert c.post('/mcp',headers={**h,'Origin':'https://evil.example'},json={}).status_code==403
    assert c.post('/mcp',headers={**h,'Content-Type':'application/json'},content=b'x'*(server.LIMIT+1)).status_code==413
    assert c.get('/mcp',headers=h).status_code==405
    monkeypatch.delenv('MDM_DEV_TOKEN'); assert rpc('tools/list').status_code==503
