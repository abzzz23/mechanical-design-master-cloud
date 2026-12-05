# Mechanical Design Master v1.6.0-dev

Development milestone, not a public plugin release. Existing v1.5.0 private plugin stays unchanged. Only new backend code is in this public repository.

## Actual solver
A bounded NumPy 3D linear-elastic isotropic TET4 stiffness assembly and displacement solve, in N/mm/MPa. Input is a supplied conforming mesh (not STEP). Zero-based node indices and DOFs, zero prescribed displacement, one material, nodal forces. Outputs per-node displacement/reactions, per-element engineering strain/stress and von Mises stress, force/moment balance, residual and strain energy. Results are numerical candidates only; mesh topology/overlap, real boundary conditions, convergence, strength and manufacturing need independent review. Limits: 300 nodes, 1500 tetrahedra. Not suitable for incompressible materials, contact, fatigue, nonlinear analysis or actual large assemblies.

## Run locally
Python 3.12 recommended. Install `python -m pip install -r requirements-test.txt`, then `OPENBLAS_NUM_THREADS=1 python -m pytest -q cloud/test_cloud.py`. Use `export MDM_DEV_TOKEN=$(python -c 'import secrets; print(secrets.token_urlsafe(32))')`, then `uvicorn cloud.server:app --host 127.0.0.1 --port 8000`. Keep the token private. The endpoint is `/mcp`; `/healthz` only checks process/configuration. No public access without token. `docker build -t mdm-cloud-dev .` and `docker run --rm -e MDM_DEV_TOKEN -p 127.0.0.1:10000:10000 mdm-cloud-dev` are deployment instructions, not evidence of a successful build.

## MCP limitations
A restricted stateless JSON-RPC/Streamable HTTP prototype for legacy revisions 2025-03-26, 2025-06-18 and 2025-11-25. POST only, no SSE, two tools, single development bearer secret, rejects browser Origin, caps requests, one concurrent solve and one-second rate limit. No official SDK/Inspector, 2026 protocol, OAuth, public multi-user tenancy, uploaded STEP, or ChatGPT connection validated. Do not expose this as a public compute service. Future production version must use a verified official MCP SDK, supported OAuth, tenant-scoped storage/quotas, isolated workers, deadlines, audits, and verified provider authorization. No arbitrary commands or file fetching. No external provider or paid resource provisioned.

## Deployment
Render Blueprint is a free-plan development configuration; confirm available plans and validate before applying. Set MDM_DEV_TOKEN in Render secret configuration. Never share the developer token with other users. No automatic deployment on commit. Container build and Render deployment are not yet verified. CalculiX, Gmsh, SimScale, CFD, thermal, multibody and electromagnetic are NOT_CONFIGURED. The next milestone is actual STEP meshing and independent solver comparison followed by authenticated MCP integration.
