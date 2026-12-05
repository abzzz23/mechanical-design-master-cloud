"""Authenticated single-operator job manager. No arbitrary paths, decks, URLs or code."""
import base64, binascii, hashlib, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time, uuid
from pathlib import Path
from cloud.pro_fea import validate
ROOT=Path(tempfile.mkdtemp(prefix='mdm-jobs-'))
LOCK=threading.RLock()
JOBS={}; UPLOADS={}
MAX_STEP=512*1024; MAX_JOBS_PER_USER=4; MAX_JOBS_TOTAL=12; MAX_UPLOADS_PER_USER=4; MAX_UPLOADS_TOTAL=12; TTL=1800; MAX_ARTIFACT=16*1024**2
NAMES={'summary.json','report.json','results.vtk','job.frd','job.dat','job.inp','mesh.msh','solver.log','stress.svg','displacement.svg','convergence.json'}
SPEC={'units':'N-mm-MPa','mesh_size_mm':.4,'E_MPa':1000,'poisson':.25,'plane_tol_mm':1e-6,'constraints':[{'axis':a,'value_mm':0,'dofs':[i+1]} for i,a in enumerate('xyz')],'loads':[{'axis':'x','value_mm':1,'force_N':[10,0,0]}]}
def schema(properties,required=()):
    return {'type':'object','properties':properties,'required':list(required),'additionalProperties':False}
def tool(name,desc,props,required=(),read=False):
    return {'name':name,'description':desc,'inputSchema':schema(props,required),'annotations':{'readOnlyHint':read,'openWorldHint':False}}
S={'type':'string'}
TOOLS=[
tool('upload_step','Upload approved STEP bytes as base64 (max 512 KiB). SHA-256 allowlist required.',{'base64':S,'sha256':S},('base64','sha256')),
tool('submit_pro_fea','Start actual Gmsh/CalculiX single-solid static analysis. Benchmark uses built-in cube. User model requires approved upload and explicit spec. Optional exactly 3 descending mesh sizes.',{'benchmark':{'type':'boolean'},'upload_id':S,'spec':{'type':'object'},'sizes':{'type':'array','items':{'type':'number'},'maxItems':3},'tolerance':{'type':'number'}},('benchmark',)),
tool('get_pro_job','Read job state and result summary; not engineering approval.',{'job_id':S},('job_id',),True),
tool('read_pro_artifact','Read an allowlisted result file in base64 chunks, with SHA-256 and next offset.',{'job_id':S,'name':S,'offset':{'type':'integer','minimum':0}},('job_id','name'),True),
tool('delete_pro_job','Delete a finished job and all its files.',{'job_id':S},('job_id',))]
def caps():
    import importlib.util
    ok=bool(shutil.which('ccx') and importlib.util.find_spec('gmsh'))
    return {'professional_static':'AVAILABLE' if ok else 'NOT_CONFIGURED','step_upload':'APPROVAL_REQUIRED','max_step_bytes':MAX_STEP,'concurrency':1,'retained_jobs_per_user':MAX_JOBS_PER_USER,'retained_jobs_total':MAX_JOBS_TOTAL,'uploads_per_user':MAX_UPLOADS_PER_USER,'concurrency':1,'ttl_seconds':TTL,'auth':'OAuth subject-scoped jobs; only allowlisted STEP uploads'}
def cleanup():
    now=time.time()
    for k,v in list(UPLOADS.items()):
        if now-v['created']>TTL:
            v['path'].unlink(missing_ok=True); del UPLOADS[k]
    for k,v in list(JOBS.items()):
        if v['state']!='RUNNING' and now-v['created']>TTL:
            shutil.rmtree(v['path'],ignore_errors=True); del JOBS[k]
def monitor(job,proc):
    try:
        code=proc.wait(timeout=90)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid,signal.SIGKILL); proc.wait(); code=-1
    with LOCK:
        p=job['path']; summary=p/'summary.json'
        total=sum(f.stat().st_size for f in p.rglob('*') if f.is_file())
        if code==0 and summary.is_file() and total<=48*1024**2:
            try:
                job['summary']=json.loads(summary.read_text()); job['state']='COMPLETED_NUMERICAL_CANDIDATE'
            except ValueError: job['state']='FAILED'
        else: job['state']='FAILED'
        if job['state']=='FAILED':
            # Only immutable synthetic benchmark logs may go to deployment diagnostics.
            if job.get('benchmark'):
                try:
                    print('MDM_BENCHMARK_FAILED returncode='+str(code),flush=True)
                    for logfile in [p/'worker.log', *p.glob('result/**/solver.log')]:
                        if logfile.is_file():
                            with logfile.open('rb') as f:
                                f.seek(max(0,logfile.stat().st_size-6000))
                                print(f.read(6000).decode(errors='replace'),flush=True)
                except OSError: pass
            shutil.rmtree(p,ignore_errors=True)
        job['finished']=time.time()
def call(name,args,principal):
    if not isinstance(args,dict): raise ValueError('Object required')
    with LOCK:
        cleanup()
        if name=='upload_step':
            if set(args)!={'base64','sha256'} or not isinstance(args['base64'],str) or len(args['base64'])>4*((MAX_STEP+2)//3): raise ValueError('Invalid or oversized STEP upload')
            try: data=base64.b64decode(args['base64'],validate=True)
            except (ValueError,binascii.Error): raise ValueError('Invalid base64')
            digest=hashlib.sha256(data).hexdigest()
            approved=set(os.environ.get('MDM_APPROVED_STEP_SHA256','').split(','))
            if len(data)>MAX_STEP or digest!=args['sha256'] or digest not in approved or not data.startswith(b'ISO-10303-21;') or b'END-ISO-10303-21;' not in data[-100:]: raise ValueError('STEP not approved or invalid')
            if len(UPLOADS)>=MAX_UPLOADS_TOTAL or sum(1 for v in UPLOADS.values() if v['owner']==principal)>=MAX_UPLOADS_PER_USER: raise ValueError('Upload quota exceeded')
            uid=uuid.uuid4().hex; p=ROOT/(uid+'.step'); p.write_bytes(data)
            UPLOADS[uid]={'owner':principal,'path':p,'created':time.time(),'sha256':digest}
            return {'upload_id':uid,'sha256':digest,'bytes':len(data)}
        if name=='submit_pro_fea':
            if set(args)-{'benchmark','upload_id','spec','sizes','tolerance'} or type(args.get('benchmark'))!=bool: raise ValueError('Explicit benchmark boolean required')
            if not caps()['professional_static']=='AVAILABLE': raise ValueError('Professional solvers not configured')
            if len(JOBS)>=MAX_JOBS_TOTAL or sum(1 for v in JOBS.values() if v['owner']==principal)>=MAX_JOBS_PER_USER or any(v['state']=='RUNNING' for v in JOBS.values()): raise ValueError('Job quota or solver busy')
            benchmark=args['benchmark']
            if benchmark:
                if 'spec' in args or 'upload_id' in args: raise ValueError('Benchmark uses immutable cube specification')
                spec=SPEC; src=None
            else:
                upload=UPLOADS.get(args.get('upload_id'))
                if not upload or upload['owner']!=principal: raise ValueError('Unknown approved upload')
                src=upload['path']; spec=args.get('spec')
                if not isinstance(spec,dict): raise ValueError('Explicit spec required')
            validate(spec)
            if len(spec['constraints'])>12 or len(spec['loads'])>12: raise ValueError('Too many regions')
            sizes=args.get('sizes')
            tol=args.get('tolerance',.05)
            if sizes is not None:
                if not isinstance(sizes,list) or len(sizes)!=3 or not all(type(x) in (int,float) for x in sizes) or not sizes[0]>sizes[1]>sizes[2]>0 or not 0<float(tol)<1: raise ValueError('Exactly three decreasing sizes and valid tolerance required')
                for h in sizes: validate({**spec,'mesh_size_mm':h})
            jid=uuid.uuid4().hex; p=ROOT/jid; p.mkdir(mode=0o700)
            try:
                if src: shutil.copyfile(src,p/'input.step')
                (p/'request.json').write_text(json.dumps({'benchmark':benchmark,'spec':spec,'sizes':sizes,'tolerance':tol},allow_nan=False))
                env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'PYTHONPATH':str(Path(__file__).resolve().parent.parent),'HOME':str(p),'TMPDIR':str(p),'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','PYTHONDONTWRITEBYTECODE':'1'}
                with (p/'worker.log').open('wb') as log:
                    proc=subprocess.Popen([sys.executable,'-m','cloud.pro_worker'],cwd=p,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            except Exception:
                shutil.rmtree(p,ignore_errors=True); raise
            job={'owner':principal,'path':p,'state':'RUNNING','created':time.time(),'sizes':sizes,'benchmark':benchmark}
            JOBS[jid]=job; threading.Thread(target=monitor,args=(job,proc),daemon=True).start()
            return {'job_id':jid,'state':job['state']}
        jid=args.get('job_id')
        if not isinstance(jid,str) or jid not in JOBS or JOBS[jid]['owner']!=principal: raise ValueError('Unknown job')
        job=JOBS[jid]
        if name=='get_pro_job':
            if set(args)!={'job_id'}: raise ValueError('Unexpected fields')
            return {'job_id':jid,'state':job['state'],'summary':job.get('summary'),'artifacts':sorted(n for n in NAMES if artifact(job,n).is_file()) if job['state']=='COMPLETED_NUMERICAL_CANDIDATE' else []}
        if name=='delete_pro_job':
            if set(args)!={'job_id'} or job['state']=='RUNNING': raise ValueError('Cannot delete active job')
            shutil.rmtree(job['path'],ignore_errors=True); del JOBS[jid]; return {'deleted':True}
        if name=='read_pro_artifact':
            if set(args)-{'job_id','name','offset'} or args.get('name') not in NAMES or job['state']!='COMPLETED_NUMERICAL_CANDIDATE': raise ValueError('Artifact unavailable')
            p=artifact(job,args['name']); offset=args.get('offset',0)
            if not p.is_file() or p.stat().st_size>MAX_ARTIFACT or type(offset)!=int or not 0<=offset<=p.stat().st_size: raise ValueError('Invalid artifact or offset')
            data=p.read_bytes(); chunk=data[offset:offset+49152]; end=offset+len(chunk)
            return {'name':p.name,'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data),'offset':offset,'next_offset':end if end<len(data) else None,'base64':base64.b64encode(chunk).decode()}
        raise ValueError('Unknown tool')
def artifact(job,n):
    root=job['path']
    if n=='summary.json': return root/n
    if n=='convergence.json': return root/'result'/n
    return root/'result'/('level_'+str(len(job['sizes'])) if job['sizes'] else '')/n
