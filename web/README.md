# Relay Support Agents: web app

The customer chat (`/chat`) and the approvals console (`/console`), built with Next.js, TypeScript, Tailwind CSS and shadcn/ui. Both talk to the agent API (`make api`); nothing here calls a model.

## Run it locally

From the repository root, with Postgres up, migrated and seeded (`make up seed local-users`):

```bash
make mcp     # the MCP server
make api     # the agent API; LLM_MODE=scripted runs the demo for free
make web     # this app on http://localhost:3000
```

Set `NEXT_PUBLIC_API_URL` if the API isn't on `http://127.0.0.1:8000`.

## Checks

```bash
npm run lint
npm run build
npm run e2e   # Playwright: starts the MCP server, the API (scripted) and this app
```

Every reply from the agents is rendered as plain text: no HTML, Markdown images or links are interpreted.
