"""Single-solid STEP -> Gmsh TET4 -> CalculiX linear static, in N/mm/MPa.
Local/CI CLI only: untrusted STEP parsing needs separate sandbox before public use.
"""
from pathlib import Path
from collections import Counter
import argparse, hashlib, json, math, os, re, shutil, subprocess
import numpy as np


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def num(v):
    v=float(v)
    if not math.isfinite(v): raise ValueError('Nonfinite parameter')
    return v


def validate(spec):
    if set(spec) != {'units','mesh_size_mm','E_MPa','poisson','constraints','loads','plane_tol_mm'} or spec['units']!='N-mm-MPa':
        raise ValueError('Explicit N-mm-MPa and exact spec keys required')
    h,E,nu,tol=map(num,(spec['mesh_size_mm'],spec['E_MPa'],spec['poisson'],spec['plane_tol_mm']))
    if h<=0 or E<=0 or not 0<=nu<.5 or not 0<tol<h/10: raise ValueError('Invalid material/mesh/tolerance')
    if not spec['constraints'] or not spec['loads']: raise ValueError('Constraints and loads required')
    for key in ['constraints','loads']:
        for s in spec[key]:
            if set(s)!={'axis','value_mm', 'dofs' if key=='constraints' else 'force_N'} or s['axis'] not in ('x','y','z'): raise ValueError('Invalid plane definition')
            num(s['value_mm'])
            if key=='constraints':
                if not s['dofs'] or any(type(d)!=int or d not in (1,2,3) for d in s['dofs']): raise ValueError('DOFs 1,2,3 required')
            else:
                f=np.array([num(x) for x in s['force_N']]);
                if f.shape!=(3,) or np.linalg.norm(f)==0: raise ValueError('Nonzero XYZ force required')
    return h,E,nu,tol


def mesh_step(step,out,h):
    import gmsh
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.option.setNumber('General.NumThreads',1)
        gmsh.option.setString('Geometry.OCCTargetUnit','MM')
        gmsh.model.add('mdm')
        gmsh.model.occ.importShapes(str(step.resolve()))
        gmsh.model.occ.synchronize()
        volumes=gmsh.model.getEntities(3)
        if len(volumes)!=1: raise ValueError('Exactly one closed solid required; no assembly/contact support')
        vol=gmsh.model.occ.getMass(*volumes[0]); bounds=gmsh.model.getBoundingBox(*volumes[0]); span=max(np.array(bounds[3:])-bounds[:3])
        if not math.isfinite(vol) or vol<=0 or span/h>100: raise ValueError('Invalid solid or mesh resolution too fine')
        gmsh.option.setNumber('Mesh.MeshSizeMin',h)
        gmsh.option.setNumber('Mesh.MeshSizeMax',h)
        gmsh.option.setNumber('Mesh.ElementOrder',1)
        gmsh.model.mesh.generate(3)
        types,etags,conn=gmsh.model.mesh.getElements(3)
        if list(types)!=[4]: raise ValueError('Expected only first-order TET4')
        ntags,coords,_=gmsh.model.mesh.getNodes()
        tags=list(map(int,ntags)); xyz=np.asarray(coords).reshape(-1,3)
        if len(tags)>20000 or len(etags[0])>100000: raise ValueError('CLI mesh limit exceeded')
        lookup={tag:i for i,tag in enumerate(tags)}
        tet=np.array([lookup[int(n)] for n in conn[0]],dtype=int).reshape(-1,4)
        if len(tet)==0 or set(tet.flat)!=set(range(len(tags))): raise ValueError('Empty mesh or orphan nodes')
        q=np.asarray(gmsh.model.mesh.getElementQualities(etags[0],'minSICN'))
        if not np.isfinite(q).all() or q.min()<=0.01: raise ValueError('Invalid/low-quality mesh (minSICN <= .01)')
        det=np.linalg.det(xyz[tet[:,1:]]-xyz[tet[:,0,None]])
        if np.any(det<=0): raise ValueError('Inverted or degenerate tetra')
        mesh_vol=float(det.sum()/6)
        gmsh.write(str(out/'mesh.msh'))
        return xyz,tet,dict(gmsh_version=gmsh.__version__,cad_volume_mm3=vol,mesh_volume_mm3=mesh_vol,relative_volume_error=abs(mesh_vol-vol)/vol,bbox_mm=list(bounds),nodes=len(xyz),elements=len(tet),minSICN=float(q.min()),meanSICN=float(q.mean()))
    finally: gmsh.finalize()


def boundary(tet):
    faces=Counter(tuple(sorted(t[i] for i in ids)) for t in tet for ids in ((0,1,2),(0,1,3),(0,2,3),(1,2,3)))
    if any(c>2 for c in faces.values()): raise ValueError('Nonmanifold tetra mesh')
    return np.array([f for f,c in faces.items() if c==1],dtype=int)


def plane(xyz,faces,s,tol):
    j='xyz'.index(s['axis']); target=num(s['value_mm'])
    tris=faces[np.all(np.abs(xyz[faces,j]-target)<=tol,axis=1)]
    if not len(tris): raise ValueError('Plane selects no boundary triangles')
    p=xyz[tris]; areas=np.linalg.norm(np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0]),axis=1)/2
    if not np.isfinite(areas).all() or areas.sum()<=0: raise ValueError('Invalid boundary area')
    return tris,areas


def build_deck(xyz,tet,spec,out):
    _,E,nu,tol=validate(spec); faces=boundary(tet); fixed=set(); f=np.zeros_like(xyz); selections=[]
    for s in spec['constraints']:
        tris,area=plane(xyz,faces,s,tol); nodes=np.unique(tris)
        fixed.update((int(i),d-1) for i in nodes for d in s['dofs'])
        selections.append(dict(kind='constraint',definition=s,nodes=len(nodes),area_mm2=float(area.sum())))
    for s in spec['loads']:
        tris,area=plane(xyz,faces,s,tol); force=np.array(s['force_N'],float)
        for tri,a in zip(tris,area): f[tri]+=force*(a/area.sum()/3)
        selections.append(dict(kind='load',definition=s,nodes=len(np.unique(tris)),area_mm2=float(area.sum())))
    if any(abs(f[i,d])>1e-12 for i,d in fixed): raise ValueError('Load acts on constrained DOF')
    if np.linalg.norm(f)==0: raise ValueError('Net nodal loads cancel')
    centered=xyz-xyz.mean(axis=0); centered/=max(np.ptp(xyz,axis=0))
    rigid=np.array([np.r_[np.eye(3)[d],np.cross(centered[i],np.eye(3)[d])] for i,d in fixed])
    if np.linalg.matrix_rank(rigid)<6: raise ValueError('Rigid body modes not constrained')
    rows=['*HEADING','MDM single solid static','*NODE,NSET=NALL']
    rows += [f'{i+1},'+','.join(f'{v:.16g}' for v in p) for i,p in enumerate(xyz)]
    rows += ['*ELEMENT,TYPE=C3D4,ELSET=EALL']+[f'{i+1},'+','.join(str(n+1) for n in t) for i,t in enumerate(tet)]
    rows += ['*MATERIAL,NAME=MAT','*ELASTIC',f'{E:.16g},{nu:.16g}','*SOLID SECTION,ELSET=EALL,MATERIAL=MAT','*BOUNDARY']
    rows += [f'{i+1},{d+1},{d+1},0' for i,d in sorted(fixed)]
    rows += ['*STEP','*STATIC','1.,1.','*CLOAD']
    rows += [f'{i+1},{d+1},{v:.16g}' for i,p in enumerate(f) for d,v in enumerate(p) if v!=0]
    rows += ['*NODE PRINT,NSET=NALL,GLOBAL=YES','U,RF','*EL PRINT,ELSET=EALL,GLOBAL=YES','S','*NODE FILE','U,RF','*EL FILE','S','*END STEP']
    (out/'job.inp').write_text('\n'.join(rows)+'\n',encoding='ascii')
    return f,fixed,selections


def read_dat(path,nnode,nelem):
    # CCX text tables: U/RF on nodes, S at C3D4 integration point 1.
    tables={}; kind=None
    for line in path.read_text(errors='strict').splitlines():
        s=line.strip(); low=s.lower()
        if low.startswith(('displacements (','forces (','stresses (')):
            kind=low.split()[0]; tables[kind]={}
            m=re.search(r'time\s+([0-9.eEdD+\-]+)',s,re.I)
            if not m or abs(float(m[1].replace('D','E').replace('d','e'))-1)>1e-6: raise ValueError('Unexpected output time')
            continue
        if not s: continue
        p=s.split()
        if kind and p[0].isdigit():
            count=8 if kind=='stresses' else 4
            if len(p)!=count: raise ValueError('Unexpected DAT row format: '+s[:100])
            if kind=='stresses' and int(p[1])!=1: raise ValueError('Unexpected integration point')
            i=int(p[0]); values=[float(x.replace('D','E')) for x in p[2 if kind=='stresses' else 1:]]
            if i in tables[kind]: raise ValueError('Duplicate result ID')
            tables[kind][i]=values
        else: kind=None
    output=[]
    for kind,n in [('displacements',nnode),('forces',nnode),('stresses',nelem)]:
        t=tables.get(kind,{})
        if set(t)!=set(range(1,n+1)): raise ValueError('Missing/incomplete '+kind+' DAT output')
        a=np.array([t[i] for i in range(1,n+1)])
        if not np.isfinite(a).all(): raise ValueError('Nonfinite result')
        output.append(a)
    return output


def vm(s):
    a,b,c,xy,xz,yz=s.T
    return np.sqrt(.5*((a-b)**2+(b-c)**2+(c-a)**2)+3*(xy**2+xz**2+yz**2))


def vtk(out,xyz,tet,u,s,vmises):
    with (out/'results.vtk').open('w') as f:
        f.write(f'# vtk DataFile Version 3.0\nMDM N-mm-MPa\nASCII\nDATASET UNSTRUCTURED_GRID\nPOINTS {len(xyz)} double\n')
        np.savetxt(f,xyz); f.write(f'CELLS {len(tet)} {5*len(tet)}\n'); np.savetxt(f,np.c_[np.full(len(tet),4),tet],fmt='%d')
        f.write(f'CELL_TYPES {len(tet)}\n'); np.savetxt(f,np.full(len(tet),10),fmt='%d')
        f.write(f'POINT_DATA {len(xyz)}\nVECTORS displacement_mm double\n'); np.savetxt(f,u)
        f.write(f'CELL_DATA {len(tet)}\nSCALARS von_mises_MPa double 1\nLOOKUP_TABLE default\n'); np.savetxt(f,vmises)
        for i,name in enumerate(['Sxx','Syy','Szz','Sxy','Sxz','Syz']):
            f.write(f'SCALARS {name}_MPa double 1\nLOOKUP_TABLE default\n'); np.savetxt(f,s[:,i])


def run(step,spec,out):
    step=Path(step).resolve(); out=Path(out).resolve(); h,_,_,_=validate(spec)
    if not step.is_file() or step.suffix.lower() not in ('.step','.stp') or not 0<step.stat().st_size<=20*1024*1024: raise ValueError('STEP file required, <=20 MiB')
    exe=shutil.which('ccx')
    if not exe: raise RuntimeError('CalculiX ccx not installed')
    out.mkdir(parents=True,exist_ok=False)
    source_hash=digest(step); (out/'spec.json').write_text(json.dumps(spec,indent=2,allow_nan=False)+'\n')
    xyz,tet,mesh=mesh_step(step,out,h); f,fixed,selection=build_deck(xyz,tet,spec,out)
    if digest(step)!=source_hash: raise RuntimeError('STEP changed during mesh')
    with (out/'solver.log').open('w') as log:
        p=subprocess.run([exe,'-i','job'],cwd=out,stdout=log,stderr=subprocess.STDOUT,timeout=120,env={**os.environ,'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1'})
    log=(out/'solver.log').read_text(errors='replace'); upper=log.upper()
    if p.returncode or '*ERROR' in upper or '*FATAL' in upper or 'JOB FINISHED' not in upper: raise RuntimeError('CCX failed; inspect solver.log')
    if not (out/'job.frd').is_file() or (out/'job.frd').stat().st_size==0: raise RuntimeError('Missing FRD')
    u,rf,s=read_dat(out/'job.dat',len(xyz),len(tet)); mises=vm(s)
    # CCX RF is total external nodal force including CLOAD. Subtract applied force.
    reactions=rf-f; free=reactions.copy()
    for i,d in fixed: free[i,d]=0
    scale=float(np.linalg.norm(f,axis=1).sum()); length=max(np.ptp(xyz,axis=0))
    balance=rf.sum(axis=0); moment=np.cross(xyz-xyz.mean(axis=0),rf).sum(axis=0)
    free_error=float(np.linalg.norm(free)/scale)
    checks={'force_balance':float(np.linalg.norm(balance)/scale)<1e-4,'moment_balance':float(np.linalg.norm(moment)/(scale*length))<1e-4,'free_dof_balance':free_error<1e-4,'fixed_displacement':max(abs(u[i,d]) for i,d in fixed)<1e-9,'volume_agreement':mesh['relative_volume_error']<.05}
    work=float(np.sum(f*u)); checks['positive_work']=work>0
    checks={k:bool(v) for k,v in checks.items()}
    vtk(out,xyz,tet,u,s,mises)
    report={'status':'SOLVED_CANDIDATE' if all(checks.values()) else 'FAILED_NUMERICAL_CHECKS','units':'N-mm-MPa','source_sha256':source_hash,'mesh':mesh,'selections':selection,'checks':checks,'force_balance_N':balance.tolist(),'moment_balance_Nmm':moment.tolist(),'free_dof_relative_error':free_error,'reaction_N':reactions.sum(axis=0).tolist(),'applied_force_N':f.sum(axis=0).tolist(),'max_displacement_mm':float(np.linalg.norm(u,axis=1).max()),'max_von_mises_MPa':float(mises.max()),'compliance_Nmm':work,'stress_min_MPa':s.min(axis=0).tolist(),'stress_max_MPa':s.max(axis=0).tolist(),'solver_banner':log[:500],'files':{n:digest(out/n) for n in ['spec.json','mesh.msh','job.inp','job.dat','job.frd','solver.log','results.vtk']},'limitations':['Single solid, isotropic linear elasticity, C3D4, planar boundary regions, nodal consistent traction; no contact or nonlinear analysis.','Numerical checks are not engineering approval. Peak stress may be singular.']}
    (out/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    if not all(checks.values()): raise RuntimeError('Numerical checks failed; see report.json')
    return report


def convergence(step,spec,out,sizes,tol):
    sizes=[num(x) for x in sizes]; tol=num(tol)
    if len(sizes)<3 or not all(a>b>0 for a,b in zip(sizes,sizes[1:])) or not 0<tol<1: raise ValueError('Need >=3 decreasing positive sizes and relative tolerance in (0,1)')
    out=Path(out); out.mkdir(parents=True,exist_ok=False); rows=[]
    for i,h in enumerate(sizes):
        r=run(step,{**spec,'mesh_size_mm':h},out/f'level_{i+1}'); rows.append({'size_mm':h,'elements':r['mesh']['elements'],'nodes':r['mesh']['nodes'],'max_displacement_mm':r['max_displacement_mm'],'max_von_mises_MPa':r['max_von_mises_MPa'],'compliance_Nmm':r['compliance_Nmm'],'source_sha256':r['source_sha256']})
    if len({r['source_sha256'] for r in rows})!=1 or not all(a['elements']<b['elements'] for a,b in zip(rows,rows[1:])): raise ValueError('Geometry changed or mesh not refined')
    metrics=['max_displacement_mm','max_von_mises_MPa','compliance_Nmm']; changes=[{k:abs(a[k]-b[k])/max(abs(b[k]),1e-30) for k in metrics} for a,b in zip(rows,rows[1:])]
    result={'status':'MESH_CHANGE_WITHIN_TOLERANCE' if all(v<=tol for c in changes[-2:] for v in c.values()) else 'NOT_CONVERGED','relative_tolerance':tol,'levels':rows,'relative_changes':changes,'warning':'Changes are numerical indicators, not proof of asymptotic convergence or physical validity; inspect singular stress.'}
    (out/'convergence.json').write_text(json.dumps(result,indent=2)+'\n'); return result


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('step',type=Path); p.add_argument('spec',type=Path); p.add_argument('out',type=Path); p.add_argument('--sizes',nargs='+',type=float); p.add_argument('--tol',type=float,default=.05); a=p.parse_args(); spec=json.loads(a.spec.read_text()); print(json.dumps(convergence(a.step,spec,a.out,a.sizes,a.tol) if a.sizes else run(a.step,spec,a.out),indent=2))
