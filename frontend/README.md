# Product frontend (Prism)

This package is the **Kontxt product app** (login, dashboard, projects, connectors).

The **marketing landing + waitlist** lives in a separate repository: `web`  
(local path: `../web` next to the Prism monorepo).

## Local development

```bash
# from repo root
cp frontend/.env.example frontend/.env.local
# set NEXT_PUBLIC_API_URL to your backend

cd frontend
npm install
npm run dev   # http://localhost:3001
```

| App | Port | Repo |
|-----|------|------|
| Marketing | 3000 | `web` |
| Product | 3001 | Prism `frontend/` |

## Safety

- Do **not** merge this product-only branch to production marketing hosting until `web` is deployed and DNS points at it.
- See `../web/CUTOVER.md` (or `web/CUTOVER.md` beside Prism).
