import json, shutil
from pathlib import Path
import numpy as np
import pytest
from cloud.pro_fea import run,convergence,read_dat,validate,plane,boundary


def spec():
    return {'units':'N-mm-MPa','mesh_size_mm':.4,'E_MPa':1000,'poisson':.25,'plane_tol_mm':1e-6,'constraints':[{'axis':a,'value_mm':0,'dofs':[i+1]} for i,a in enumerate('xyz')],'loads':[{'axis':'x','value_mm':1,'force_N':[10,0,0]}]}


def test_invalid_spec():
    s=spec(); s['units']='SI'
    with pytest.raises(ValueError): validate(s)
    s=spec(); s['E_MPa']=float('nan')
    with pytest.raises(ValueError): validate(s)


def test_plane_misses():
    xyz=np.eye(4,3); faces=boundary([[0,1,2,3]])
    with pytest.raises(ValueError): plane(xyz,faces,{'axis':'x','value_mm':3},1e-6)


def test_dat_missing(tmp_path):
    p=tmp_path/'job.dat'; p.write_text('displacements (vx,vy,vz) for set NALL and time 1.0\n\n1 0 0 0\n')
    with pytest.raises(ValueError): read_dat(p,1,1)


def make_cube(path):
    import gmsh
    gmsh.initialize([], readConfigFiles=False)
    try:
        gmsh.model.add('benchmark'); gmsh.model.occ.addBox(0,0,0,1,1,1); gmsh.model.occ.synchronize(); gmsh.write(str(path))
    finally: gmsh.finalize()


def test_real_step_ccx(tmp_path):
    # Deliberately do not skip absent dependencies in CI.
    import gmsh
    assert shutil.which('ccx'), 'ccx not installed'
    step=tmp_path/'cube.step'; make_cube(step)
    r=convergence(step,spec(),tmp_path/'convergence',[.5,.3,.18],.02)
    assert r['status']=='MESH_CHANGE_WITHIN_TOLERANCE'
    for i,row in enumerate(r['levels'],1):
        assert row['max_von_mises_MPa']==pytest.approx(10,rel=1e-5)
        assert row['max_displacement_mm']==pytest.approx(.0106066017178,rel=1e-5)
        assert row['compliance_Nmm']==pytest.approx(.1,rel=1e-5)
        detail=json.loads((tmp_path/'convergence'/f'level_{i}'/'report.json').read_text())
        assert all(detail['checks'].values())
        assert np.allclose(detail['reaction_N'],[-10,0,0],atol=1e-4)
        assert np.allclose(detail['stress_max_MPa'],[10,0,0,0,0,0],atol=1e-4)
    print('REAL_SOLVER_BENCHMARK='+json.dumps(r,sort_keys=True))
    target=Path('benchmark-output'); target.mkdir(exist_ok=True)
    shutil.copytree(tmp_path/'convergence',target/'convergence',dirs_exist_ok=True)
    shutil.copy2(step,target/'cube.step')
