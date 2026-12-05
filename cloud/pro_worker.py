"""Bounded single-user solver worker. Process limits are not a security sandbox."""
import os, sys, json, resource
from pathlib import Path
resource.setrlimit(resource.RLIMIT_CPU,(45,46))
resource.setrlimit(resource.RLIMIT_AS,(1536*1024**2,1536*1024**2))
resource.setrlimit(resource.RLIMIT_FSIZE,(16*1024**2,16*1024**2))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
from cloud.pro_fea import run, convergence
from cloud.contours import render
def main():
    root=Path.cwd()
    data=json.loads((root/'request.json').read_text())
    step=root/'input.step'
    if data['benchmark']:
        import gmsh
        gmsh.initialize([],readConfigFiles=False)
        try:
            gmsh.model.add('cube'); gmsh.model.occ.addBox(0,0,0,1,1,1)
            gmsh.model.occ.synchronize(); gmsh.write(str(step))
        finally: gmsh.finalize()
    if data.get('sizes'):
        r=convergence(step,data['spec'],root/'result',data['sizes'],data['tolerance'])
        folder=root/'result'/('level_'+str(len(data['sizes'])))
    else:
        r=run(step,data['spec'],root/'result'); folder=root/'result'
    render(folder/'results.vtk',folder)
    (root/'summary.json').write_text(json.dumps(r,allow_nan=False))
if __name__=='__main__': main()
