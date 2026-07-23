# JobRadar Vue migration

`frontend/` is the independently built Vue 3 application for `/jobs-next`. The Python service remains the sole API, session and data-isolation boundary.

## Local development

1. Start Python from the repository root with the required secrets and `SECURE_COOKIE=0 python3 app/job_radar.py serve`.
2. Run `pnpm install` and `pnpm dev` in this directory.
3. Sign in at the Python origin, then open the Vite URL ending in `/jobs-next`.

## Production build

`pnpm build` runs the TypeScript check and writes hashed assets plus `index.html` to `app/static/next/`. Python injects the current session CSRF token into the built shell and serves it at `/jobs-next`.

Set `JOBRADAR_ENABLE_JOBS_NEXT=0` to disable the new route immediately. `/jobs` and `/job/:id` remain unchanged as the rollback implementation.

## API boundary

- `GET /api/v2/session`
- `GET /api/v2/jobs`
- `GET /api/v2/jobs/:id`
- `GET /api/v2/job-filters`
- `GET|POST /api/v2/applications`
- `PUT /api/v2/applications/:jobId`
- `GET|PUT /api/v2/profile`
- `GET /api/v2/admin/openings/stats` (admin only)
- `GET /api/v2/admin/openings` (admin only)
- `POST /api/v2/admin/openings/extract` (admin + CSRF)
- `POST /api/v2/admin/openings/ai-extract` (admin + CSRF; returns 503 without configured DeepSeek)
- `PUT /api/v2/admin/openings/:openingId` (admin + CSRF)

All endpoints use the existing HttpOnly Cookie session. Writes require the existing CSRF token and retain the existing per-user rate limits and audit events.
