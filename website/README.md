# bsonix website

Landing page and docs, served at https://bsonix.automod.xyz. Next.js with [Fumadocs](https://fumadocs.dev).

```bash
bun install
bun dev          # http://localhost:3000
bun run build
```

## Writing docs

Pages are MDX files in `content/docs`. `content/docs/meta.json` sets the sidebar order and groups; a new page
needs an entry there. Components available in pages: `Callout`, `Cards`/`Card`, `Steps`/`Step`, `Tabs`/`Tab`.

New bsonix features ship with their docs page in the same pull request.

## Deploying

Vercel project settings:

- Root directory: `website`
- Framework: Next.js (detected), install with Bun (detected from `bun.lock`)
- Domain: `bsonix.automod.xyz`, a CNAME to `cname.vercel-dns.com`
- `NEXT_PUBLIC_SITE_URL` only if the site moves to another domain (used for canonical URLs, sitemap and
  social images)
