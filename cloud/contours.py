"""Surface-only orthographic SVG from actual legacy VTK TET4 result fields."""
from collections import Counter
import numpy as np
from pathlib import Path

def render(path,out):
    lines=Path(path).read_text().splitlines()
    def section(prefix):
        return next(i for i,l in enumerate(lines) if l.startswith(prefix))
    p=section('POINTS '); n=int(lines[p].split()[1])
    xyz=np.array([list(map(float,l.split())) for l in lines[p+1:p+n+1]])
    c=section('CELLS '); m=int(lines[c].split()[1])
    tet=np.array([list(map(int,l.split()[1:])) for l in lines[c+1:c+m+1]])
    d=section('VECTORS displacement_mm '); u=np.array([list(map(float,l.split())) for l in lines[d+1:d+n+1]])
    s=section('SCALARS von_mises_MPa '); stress=np.array([float(l) for l in lines[s+2:s+m+2]])
    if not (xyz.shape==(n,3) and tet.shape==(m,4) and u.shape==(n,3) and np.isfinite(xyz).all() and np.isfinite(u).all() and np.isfinite(stress).all()): raise ValueError('Invalid VTK data')
    owners={}
    for i,t in enumerate(tet):
        for ids in ((0,1,2),(0,1,3),(0,2,3),(1,2,3)):
            face=tuple(sorted(int(t[k]) for k in ids)); owners.setdefault(face,[]).append(i)
    faces=[(f,v[0]) for f,v in owners.items() if len(v)==1]
    if not faces or len(faces)>12000: raise ValueError('Surface exceeds plot limit')
    a=np.array([1.,-1.,0.]); a/=np.linalg.norm(a)
    b=np.array([-1.,-1.,2.]); b/=np.linalg.norm(b)
    z=np.cross(a,b); xy=np.c_[xyz@a,xyz@b]; xy-=xy.min(axis=0)
    scale=440/max(float(np.ptp(xy,axis=0).max()),1e-20); xy*=scale
    xy[:,0]+=45; xy[:,1]=500-xy[:,1]
    faces.sort(key=lambda x:float((xyz[list(x[0])]@z).mean()))
    def color(t):
        t=max(0,min(1,float(t))); return '#%02x%02x%02x'%(int(255*t),int(180*(1-abs(2*t-1))),int(255*(1-t)))
    for name,values,unit,element in [('stress',stress,'MPa',True),('displacement',np.linalg.norm(u,axis=1),'mm',False)]:
        lo=float(values.min()); hi=float(values.max()); span=hi-lo; uniform=span<=1e-8*max(abs(lo),abs(hi),1e-20)
        parts=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 650 570"><rect width="650" height="570" fill="white"/>',
               f'<text x="20" y="25" font-size="16">{name} ({unit}) - undeformed exterior</text>']
        for f,i in faces:
            v=values[i] if element else values[list(f)].mean()
            pts=' '.join(f'{xy[k,0]:.3f},{xy[k,1]:.3f}' for k in f)
            parts.append(f'<polygon points="{pts}" fill="{color((v-lo)/span if not uniform else .5)}" stroke="#444" stroke-width=".25"/>')
        for k in range(80):
            parts.append(f'<rect x="{45+5*k}" y="525" width="5.2" height="12" fill="{color(.5 if uniform else k/79)}"/>')
        parts.append(f'<text x="45" y="553" font-size="13">{lo:.6g}</text><text x="445" y="553" font-size="13" text-anchor="end">{hi:.6g} {unit}</text></svg>')
        (Path(out)/(name+'.svg')).write_text(''.join(parts))
