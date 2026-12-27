# Frontend Next.js

This directory is reserved for the Next.js frontend. The visual interface is not implemented yet.

When the frontend is added, use Next.js with this directory as the Vercel project root directory and configure:

- `NEXT_PUBLIC_API_URL`: public base URL of the deployed FastAPI backend, including `/api` when using the Vercel Python entrypoint.
- No `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL`, `GOOGLE_API_KEY`, or `HMAC_SECRET_SALT` in Next.js public environment variables.

The backend and frontend can then be deployed as two Vercel projects from this repository.
