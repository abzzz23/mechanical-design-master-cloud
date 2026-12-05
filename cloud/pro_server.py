"""Restricted stateless MCP HTTP service with optional OAuth resource-server auth."""
import hashlib
import json
import os
import threading
import time
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.concurrency import run_in_threadpool
from cloud.fea import solve, MAX_NODES, MAX_ELEMENTS
from cloud import jobs, oauth_auth

VERSIONS = ('2025-03-26','2025-06-18','2025-11-25')
LIMIT = 800 * 1024
LOCK = threading.Lock()
LAST_RUN = 0.0
SCHEMA = {'type':'object','additionalProperties':False,'required':['units','nodes','tets','E_MPa','poisson','fixed_dofs','forces_N'],'properties':{
    'units':{'const':'N-mm-MPa'},'nodes':{'type':'array','maxItems':MAX_NODES,'items':{'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}}},
    'tets':{'type':'array','maxItems':MAX_ELEMENTS,'items':{'type':'array','minItems':4,'maxItems':4,'items':{'type':'integer'}}},
    'E_MPa':{'type':'number'},'poisson':{'type':'number'},
    'fixed_dofs':{'type':'array','maxItems':3*MAX_NODES,'items':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'integer'}}},
    'forces_N':{'type':'array','maxItems':MAX_NODES,'items':{'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}}}}}
TOOLS = [{'name':'get_solver_capabilities','description':'Use this to inspect available solver engines and limits. Public read-only capability query.','inputSchema':{'type':'object','additionalProperties':False},'annotations':{'readOnlyHint':True}},
         {'name':'solve_tet4_static','description':'Use this for small supplied conforming TET4 meshes. Requires OAuth scope mdm:solve. Zero-based node indices; DOFs 0=x 1=y 2=z; nodal forces in N. Returns numerical candidate, not certified analysis.','inputSchema':SCHEMA,'annotations':{'readOnlyHint':True,'openWorldHint':False}}]
TOOLS = TOOLS + jobs.TOOLS
for item in TOOLS:
    item['_meta'] = {'securitySchemes': ([{'type':'noauth'}] if item['name']=='get_solver_capabilities'
                                          else [{'type':'oauth2','scopes':[oauth_auth.SCOPE]}])}

def capabilities():
    return {'linear_static_tet4':'AVAILABLE','limits':{'nodes':MAX_NODES,'elements':MAX_ELEMENTS},
            'gmsh':jobs.caps()['professional_static'],'calculix':jobs.caps()['professional_static'],'simscale':'NOT_CONFIGURED','cfd':'NOT_CONFIGURED',
            'thermal':'NOT_CONFIGURED','multibody':'NOT_CONFIGURED','electromagnetic':'NOT_CONFIGURED',
            'professional':jobs.caps(),'step_meshing':'APPROVED_ONLY','auth':'OAuth 2.1 subject-scoped multi-user access when enabled; developer bearer only in OAuth-disabled mode'}

def _call(name,args,principal):
    global LAST_RUN
    if name == 'get_solver_capabilities':
        if args: raise ValueError('No arguments expected')
        return capabilities()
    if name in {t['name'] for t in jobs.TOOLS}: return jobs.call(name,args,principal)
    if name != 'solve_tet4_static': raise ValueError('Unknown tool')
    if set(args) != set(SCHEMA['required']): raise ValueError('Missing or unexpected input fields')
    if not LOCK.acquire(blocking=False): raise ValueError('Solver busy')
    try:
        if time.monotonic()-LAST_RUN < 1: raise ValueError('Rate limited; retry later')
        LAST_RUN = time.monotonic()
        result = solve(args)
        result['input_sha256'] = hashlib.sha256(json.dumps(args,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        return result
    finally: LOCK.release()

def call(name,args,principal):
    if name=='solve_tet4_static':
        with jobs.LOCK:
            if any(v['state']=='RUNNING' for v in jobs.JOBS.values()): raise ValueError('Solver busy')
            return _call(name,args,principal)
    return _call(name,args,principal)

async def health(request):
    try:
        config = await run_in_threadpool(oauth_auth.load_config)
    except Exception:
        config = None
    configured = config is not None or len(os.environ.get('MDM_DEV_TOKEN','')) >= 32
    mode = 'oauth' if config is not None else 'developer-token' if configured else 'unconfigured'
    return JSONResponse({'service':'mdm-cloud','version':'1.6.0-dev','configured':configured,'auth_mode':mode})

async def oauth_metadata(request):
    try: config = await run_in_threadpool(oauth_auth.load_config)
    except Exception: return Response(status_code=503)
    if not config: return Response(status_code=404)
    return JSONResponse(oauth_auth.metadata(config))

async def mcp(request):
    if request.headers.get('origin'): return Response(status_code=403)
    if request.method != 'POST': return Response(status_code=405,headers={'Allow':'POST'})
    if request.headers.get('content-type','').split(';')[0].strip() != 'application/json': return Response(status_code=415)
    if 'application/json' not in request.headers.get('accept',''): return Response(status_code=406)
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>LIMIT: return Response(status_code=413)
    def err(code,message,id=None): return JSONResponse({'jsonrpc':'2.0','id':id,'error':{'code':code,'message':message}})
    try: q=json.loads(raw)
    except (ValueError,UnicodeError): return err(-32700,'Parse error')
    if not isinstance(q,dict) or q.get('jsonrpc')!='2.0' or not isinstance(q.get('method'),str): return err(-32600,'Invalid request')
    id=q.get('id'); method=q['method']; params=q.get('params',{})
    if 'id' not in q: return Response(status_code=202)
    if not isinstance(id,(str,int)) or isinstance(id,bool): return err(-32600,'Invalid id')
    if not isinstance(params,dict): return err(-32602,'Invalid params',id)
    if method!='initialize' and request.headers.get('mcp-protocol-version','2025-03-26') not in VERSIONS: return Response(status_code=400)
    if method=='initialize':
        v=params.get('protocolVersion'); result={'protocolVersion':v if v in VERSIONS else VERSIONS[-1],'capabilities':{'tools':{}},'serverInfo':{'name':'mdm-cloud','version':'1.6.0-dev'}}
    elif method=='ping': result={}
    elif method=='tools/list': result={'tools':TOOLS}
    elif method=='tools/call':
        name=params.get('name')
        try:
            args=params.get('arguments',{})
            if not isinstance(args,dict): raise ValueError('Arguments must be an object')
            principal = 'public'
            if name != 'get_solver_capabilities':
                try:
                    config = await run_in_threadpool(oauth_auth.load_config)
                except Exception:
                    return Response(status_code=503)
                dev_token = os.environ.get('MDM_DEV_TOKEN','')
                if config is None and len(dev_token)<32:
                    return Response(status_code=503)
                principal = await run_in_threadpool(oauth_auth.authenticate, request.headers.get('authorization',''), config, dev_token)
                if not principal:
                    result={'content':[{'type':'text','text':'Authentication required. Link an authorized account and retry.'}],
                            'isError':True,'_meta':{'mcp/www_authenticate':[oauth_auth.challenge(config)]}}
                    return JSONResponse({'jsonrpc':'2.0','id':id,'result':result},headers={'WWW-Authenticate':oauth_auth.challenge(config)})
            data=await run_in_threadpool(call,name,args,principal)
            result={'content':[{'type':'text','text':json.dumps(data,allow_nan=False)}],'structuredContent':data,'isError':False}
        except (ValueError,KeyError,TypeError,OverflowError,ArithmeticError) as exc:
            result={'content':[{'type':'text','text':str(exc)}],'isError':True}
        except Exception:
            result={'content':[{'type':'text','text':'Solver failed; no result available'}],'isError':True}
    else: return err(-32601,'Method not found',id)
    return JSONResponse({'jsonrpc':'2.0','id':id,'result':result})

app = Starlette(routes=[Route('/healthz',health),Route('/.well-known/oauth-protected-resource/mcp',oauth_metadata),Route('/.well-known/oauth-protected-resource',oauth_metadata),Route('/mcp',mcp,methods=['POST','GET','DELETE'])])
