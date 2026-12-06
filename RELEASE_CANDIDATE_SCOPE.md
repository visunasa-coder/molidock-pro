# MoliDock Pro initial release scope

The initial release exposes five scientific workspaces: Molecular Docking, Bioinformatics, Drug Discovery, Molecular Modelling, and Vaccine Design and Immunoinformatics.

RDPLMI is **deferred by explicit product-owner decision**. Its source, router implementations, database models/tables, migrations, research records, tests, backups, and prior checkpoints remain preserved. The release switch controls exposure; it does not remove or migrate RDPLMI data.

## Release controls

- Backend: set `RELEASE_RDPLMI_ENABLED=false`. Production settings also default the feature off when the setting is omitted. Render is explicitly configured with the feature off.
- Frontend: the committed `frontend/.env.production` sets `VITE_RELEASE_RDPLMI_ENABLED=false`. A production build omits RDPLMI from the workspace catalog and navigation even if an API response unexpectedly includes it.
- Development: the backend feature defaults on outside production; Vite development mode keeps the frontend feature visible. This preserves existing development work.
- Backend enforcement: the RDPLMI routers and RDPLMI-specific research attachment route are not mounted when disabled. Capability metadata is filtered. Cross-workspace RDPLMI transfers and candidate lineage are rejected.

To re-enable RDPLMI for a future non-public release, set both backend and frontend release switches to `true` in the intended environment and rebuild/restart both services. Do not run a database migration for this flag.

## Release readiness boundary

This scope document and feature gate do not certify the product for production. Scientific execution, browser acceptance, PostgreSQL migration compatibility, durable artifacts, hosted scientific worker capacity, security review, billing sandbox acceptance, and coordinated deployment remain separate acceptance requirements. See the timestamped release checkpoint under `backend/verification/`.
