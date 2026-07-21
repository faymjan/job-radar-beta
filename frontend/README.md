# JobRadar Vue migration

`frontend/` is the independently built Vue 3 application for `/jobs-next`. The Python service remains the sole API, session and data-isolation boundary.

## Local development

1. Start Python with `SECURE_COOKIE=0 python3 app/job_radar.py serve`.
2. Run `npm install` and `npm run dev` in this directory.
3. Sign in at the Python origin, then open the Vite URL ending in `/jobs-next`.

## Production build

`npm run build` writes hashed assets and `index.html` to `app/static/next/`. Python injects the current session CSRF token into the built shell and serves it at `/jobs-next`.

Set `JOBRADAR_ENABLE_JOBS_NEXT=0` to disable the new route immediately. `/jobs` and `/job/:id` remain unchanged as the rollback implementation.

## API boundary

- `GET /api/v2/session`
- `GET /api/v2/jobs`
- `GET /api/v2/jobs/:id`
- `GET /api/v2/job-filters`
- `GET|POST /api/v2/applications`
- `PUT /api/v2/applications/:jobId`
- `GET|PUT /api/v2/profile`

All endpoints use the existing HttpOnly Cookie session. Writes require the existing CSRF token and retain the existing per-user rate limits and audit events.
