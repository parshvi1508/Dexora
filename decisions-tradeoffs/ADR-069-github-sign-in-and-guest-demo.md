# ADR-069: GitHub sign-in, sessions as expiring keys, and a guest demo

**Status**: Accepted (30 December 2026). Changes ADR-067, which had tenants but no logins.

## Context
The hosted copy asked every visitor for an admin key they did not have. SPEC 24 left accounts out of v1, which is right for a self-hosted server and wrong for a public link.

## Decision
- Sign in with GitHub (OAuth with state and PKCE, no scopes). The first sign-in makes a tenant `gh-<user id>`.
- A browser session is a row in `api_keys` that expires, sent in an HttpOnly, SameSite=Lax cookie. A request with the cookie must come from our own page (`Origin`).
- **Why?** in such a tenant uses the tenant's own model key, encrypted with `SECRET_KEY`. Providers are a fixed list.
- A visitor without an account can run a demo agent. The server pays, within limits that are counted in Postgres before each call. Only runs that the server made itself can use its key.

## Alternatives
- **Email and password**: passwords, resets and mail to run, for the same result.
- **Neon Auth or another hosted login**: less code, but every self-hosted server would need it too.
- **JWT sessions**: no database read, but no way to end one early. We read the key row on every request anyway.
- **Recorded demo**: costs nothing and proves nothing.

## Trade-offs
GitHub is the only provider. If `SECRET_KEY` changes, stored model keys cannot be read and must be entered again. On the free Groq plan (100 requests a day per model) the demo lasts for about five visitors a day. The operator can read what workspaces record.
