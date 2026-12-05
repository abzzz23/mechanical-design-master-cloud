"""Bounded educational 3-D small-strain isotropic TET4 solver, N/mm/MPa."""
import math
import numpy as np

MAX_NODES = 300
MAX_ELEMENTS = 1500


def array(value, dtype, width, limit):
    a = np.asarray(value)
    if a.ndim != 2 or a.shape[1] != width or not 1 <= len(a) <= limit:
        raise ValueError('Invalid array shape or size')
    if a.dtype.kind not in ('i', 'u', 'f') or (dtype is int and a.dtype.kind not in ('i', 'u')):
        raise ValueError('Invalid numeric type')
    a = a.astype(dtype)
    if not np.isfinite(a).all():
        raise ValueError('Non-finite input')
    return a


def solve(spec):
    if spec.get('units') != 'N-mm-MPa':
        raise ValueError('Explicit N-mm-MPa units required')
    x = array(spec['nodes'], float, 3, MAX_NODES)
    t = array(spec['tets'], int, 4, MAX_ELEMENTS)
    n = len(x)
    if np.max(np.abs(x)) > 1e6 or (t < 0).any() or (t >= n).any():
        raise ValueError('Coordinates or element indices out of range')
    if len({tuple(sorted(e)) for e in t}) != len(t) or len(set(t.ravel())) != n:
        raise ValueError('Duplicate elements or unused nodes')
    E, nu = float(spec['E_MPa']), float(spec['poisson'])
    if not math.isfinite(E) or not 0 < E <= 1e7 or not 0 <= nu < .49:
        raise ValueError('Invalid elastic properties')
    mu = E / (2 * (1 + nu)); lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    D = np.zeros((6, 6)); D[:3, :3] = lam
    D[:3, :3] += np.eye(3) * 2 * mu; D[3:, 3:] = np.eye(3) * mu
    K = np.zeros((3*n, 3*n)); records = []
    for e in t:
        p = x[e]; A = p[1:] - p[0]; scale = np.linalg.norm(A, axis=1).max()
        if scale <= 0 or abs(np.linalg.det(A / scale)) < 1e-9:
            raise ValueError('Degenerate or poor tetrahedron')
        V = abs(np.linalg.det(A)) / 6
        g = np.vstack((-np.linalg.inv(A).sum(axis=1), np.linalg.inv(A).T))
        B = np.zeros((6, 12))
        for j, (a,b,c) in enumerate(g):
            B[:,3*j:3*j+3] = [[a,0,0],[0,b,0],[0,0,c],[b,a,0],[0,c,b],[c,0,a]]
        ids = (3*e[:,None] + np.arange(3)).ravel()
        K[np.ix_(ids,ids)] += V * B.T @ D @ B
        records.append((ids,B,V))
    bc = array(spec['fixed_dofs'], int, 2, 3*n)
    if (bc[:,0] < 0).any() or (bc[:,0] >= n).any() or (bc[:,1] < 0).any() or (bc[:,1] > 2).any():
        raise ValueError('Invalid constrained DOF')
    fixed = np.unique(3*bc[:,0]+bc[:,1]); free = np.setdiff1d(np.arange(3*n),fixed)
    f = array(spec['forces_N'], float, 3, MAX_NODES).ravel()
    if len(f) != 3*n or not len(free) or not np.any(f[free]) or np.max(np.abs(f)) > 1e9:
        raise ValueError('Invalid loads or no loaded free DOF')
    M = K[np.ix_(free,free)]; eigen = np.linalg.eigvalsh(M)
    if not np.isfinite(eigen).all() or eigen[0] <= 1e-11 * eigen[-1]:
        raise ValueError('Singular or ill-conditioned stiffness; inspect constraints and mesh')
    u = np.zeros(3*n); u[free] = np.linalg.solve(M,f[free]); r = K @ u - f
    residual = np.linalg.norm(r[free]) / max(np.linalg.norm(f),1e-30)
    if not math.isfinite(residual) or residual > 1e-7:
        raise ValueError('Free DOF equilibrium failed')
    strain = np.array([B@u[ids] for ids,B,V in records]); stress = strain @ D.T
    a,b,c,d,e,h = stress.T
    vm = np.sqrt(((a-b)**2+(b-c)**2+(c-a)**2)/2+3*(d*d+e*e+h*h))
    reaction = np.zeros_like(r); reaction[fixed] = r[fixed]
    balance = (f+reaction).reshape(n,3).sum(axis=0)
    moment = np.cross(x-x[0],(f+reaction).reshape(n,3)).sum(axis=0)
    if not np.isfinite(np.r_[u,stress.ravel(),vm,reaction,balance,moment]).all():
        raise ValueError('Non-finite solution')
    return {'status':'SOLVED_NOT_VALIDATED','engine':'MDM linear TET4 NumPy','units':'N-mm-MPa',
            'nodes':n,'elements':len(t),'displacement_mm':u.reshape(n,3).tolist(),
            'strain_engineering':strain.tolist(),'stress_MPa':stress.tolist(),
            'stress_order':['xx','yy','zz','xy','yz','zx'],'von_mises_MPa':vm.tolist(),
            'max_displacement_mm':float(np.linalg.norm(u.reshape(n,3),axis=1).max()),
            'max_von_mises_MPa':float(vm.max()),'reaction_N':reaction.reshape(n,3).tolist(),
            'force_balance_N':balance.tolist(),'moment_balance_Nmm':moment.tolist(),
            'relative_free_residual':float(residual),'strain_energy_Nmm':float(u@K@u/2),
            'condition_estimate':float(eigen[-1]/eigen[0]),
            'limitations':'Single isotropic material; small strain; supplied conforming mesh, no contact, no mesh convergence or manufacturing approval.'}
