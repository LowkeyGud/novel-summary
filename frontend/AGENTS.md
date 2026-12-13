# frontend/ — React 19 + TypeScript + Vite

## Commands
- Build: `pnpm --dir frontend build`
- Dev: `pnpm --dir frontend dev` (sidecar must already be running)

## Rules
- No `any`, no `@ts-ignore`, no non-null assertions on API data. Use `contracts/entities.ts`.
- All HTTP goes through `src/lib/api.ts`. All mock/live switching goes through `src/lib/dataService.ts`.
- Components are presentational. Data fetching lives in views or hooks.
- New shared components go in `src/components/`; view-specific styles go in `src/styles/views.css`.
- Reader font size and theme persist in `localStorage` under `ns.reader.font-size` and `ns.theme`.
- Settings "Test Connection" calls `GET /api/summarizer/provider-check` only. Never open a browser from the UI.
