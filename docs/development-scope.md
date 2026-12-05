# Cloud simulation MVP

The existing private Mechanical Design Master v1.5.0 remains the source of truth for CAD and its knowledge base. This public development branch contains only new backend code; no private knowledge, CAD models, keys or customer data are copied.

First milestone: execute bounded, small linear elastic TET4 finite element cases with explicit material, loads, constraints and units; verify numerical equilibrium and a benchmark, not manufacturing safety. Remote deployment, OAuth, STEP ingestion/meshing, CalculiX, SimScale, CFD, thermal, electromagnetic and multibody solvers are separate validation milestones. No arbitrary scripts, solver decks or untrusted network URLs accepted by the first remote service.

Do not merge to main or enable public compute until reviewed. No paid services provisioned without explicit approval.
