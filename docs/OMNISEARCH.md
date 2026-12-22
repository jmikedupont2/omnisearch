# OmniSearch — tiles, websites, and SPARQL under a committed cost plan

OmniSearch is a built-in pastebin surface (`src/omnisearch.rs` in
`~/projects/pastebin`). It starts from the pastebin's live mount table: every
healthy tile/website mount is a source, except `omnisearch` itself. The same
page is served at `/omnisearch` and as the `omnisearch` tile at
`/tile/omnisearch` (`deploy/tile-mounts/omnisearch.json`).

## API contract for a tile/website

A source may implement the standard ZOS/pastebin search API:

```http
GET /tile/<name>/api/search?q=<query>
```

Return JSON with a `results` array:

```json
{
  "results": [
    {
      "title": "Result title",
      "preview": "Short excerpt",
      "url": "/tile/<name>/...",
      "score": 1.0
    }
  ]
}
```

`preview` (or `excerpt`/`description`), `url`, `score`, and other fields are
normalized into the omnisearch result shape, with `source` set to the mount
name. A source that returns a non-2xx, non-JSON, or JSON without a `results`
array is treated as not implementing the API.

If the API is absent or fails, omnisearch uses the default fallback: it renders
the mount's root page and follows same-mount HTML links (bounded by the page
budget), strips scripts/styles/markup, and searches the visible text. Relative
links are resolved against the mount; assets (images, CSS, JS, archives) are
skipped. Every result records whether it came from `api` or `html`, plus the
page count fetched.

## Query planner and commitment

Before any source is contacted, the planner builds an explicit costed plan:

- For each source: an `api:<name>` probe step (`search_api`, path `api/search`)
  and a conditional `html:<name>` fallback step (`html_pages`).
- When SPARQL is enabled (default): a `sparql:letta` step querying
  `KANT_SPARQL_URL` (default `http://127.0.0.1:8088/api/sparql`).
- Costs are simple deterministic query-step units (`provider_base_cost` by
  provider kind, plus `max_pages` for HTML fallback, plus 2 for SPARQL); total
  cost and every step are in the plan.

The pre-execution plan is serialized and hashed with SHA-256. The hash is the
**commitment**; `plan_id` is `omni-<first 16 hex chars>`. The plan is written
atomically to `KANT_OMNISEARCH_PLAN_DIR` (default
`/mnt/data3/kant/omnisearch-plans`) as `<plan_id>.json`. Execution does not
change the commitment: the returned plan adds observed `status`, `actual_ms`,
`mode`, `api_status`, `api_implemented`, `pages_fetched`, `error_count`, and
SPARQL result counts/errors, while the hash remains over the pre-execution plan.

Every result, including SPARQL rows, carries:

```json
"cost_plan": {
  "plan_id": "omni-...",
  "commitment": "sha256:...",
  "step_id": "api:<name> | html:<name> | sparql:letta",
  "estimated_cost": 3,
  "actual_ms": 12,
  "executed": true
}
```

The stored plan is the committed pre-execution plan; read it with
`GET /api/omnisearch/plan/<plan_id>`.

## SPARQL step

The planner's SPARQL step queries the local Letta IPLD memory endpoint with a
`SELECT` over `https://dasl.org/letta/memory#path`, `#description`, `#cid`, and
`#size`, filtered by the query string, and adds bindings as results with
`source: "sparql"`. A SPARQL failure is recorded on the plan step and in the
response's `sparql.error`; it does not fail the source search.

## Endpoints

| route | purpose |
|---|---|
| `GET /api/omnisearch?q=...` | plan, execute, and return results + executed plan |
| `GET /api/omnisearch/plan/{plan_id}` | read a committed plan from the plan directory |
| `GET /omnisearch` | browser UI: sources, plan summary, results, cost-plan links |
| `GET /tile/omnisearch` | the same page as a builtin tile |

Query parameters on `/api/omnisearch`:

- `q` (required)
- `source=a,b` or `sources=a,b` — restrict to named mounts
- `limit` (1–200, default 50)
- `per_source` (1–20, default `KANT_OMNISEARCH_PER_SOURCE` = 3)
- `pages` (1–12, default `KANT_OMNISEARCH_HTML_PAGES` = 3)
- `sparql=0` — skip the SPARQL step (default on)
- `plan_only=1` — return the committed plan without executing sources

Environment variables:

- `KANT_OMNISEARCH_PLAN_DIR` — committed plan directory (default `/mnt/data3/kant/omnisearch-plans`)
- `KANT_SPARQL_URL` — SPARQL endpoint (default `http://127.0.0.1:8088/api/sparql`)
- `KANT_OMNISEARCH_SELF` — base URL used to render builtin mounts via self-HTTP (default `http://127.0.0.1:8090`)
- `KANT_OMNISEARCH_CONCURRENCY` (1–64, default 24)
- `KANT_OMNISEARCH_API_TIMEOUT_MS` (default 1500)
- `KANT_OMNISEARCH_FETCH_TIMEOUT_MS` (default 1800)
- `KANT_OMNISEARCH_BUILTIN_TIMEOUT_MS` (default 1500)
- `KANT_OMNISEARCH_SPARQL_TIMEOUT_MS` (default 4000)

Builtin mounts are rendered through self-HTTP because
`MountTable::call` returns `Err("builtin:<route>")` for builtin providers.

## Examples

```sh
# Plan and execute across every mount (plus SPARQL):
curl -s 'http://127.0.0.1:8090/api/omnisearch?q=rust&limit=10'

# Just the committed plan, no execution:
curl -s 'http://127.0.0.1:8090/api/omnisearch?q=rust&plan_only=1'

# Read a committed plan back:
curl -s 'http://127.0.0.1:8090/api/omnisearch/plan/<plan_id>'

# One source only:
curl -s 'http://127.0.0.1:8090/api/omnisearch?q=lean&source=sparql-digest-groups'

# Browser/tile page:
curl -s http://127.0.0.1:8090/tile/omnisearch
```

## Deployment

The versioned mount is `deploy/tile-mounts/omnisearch.json`; install it to
`$KANT_TILE_MOUNTS` (`/mnt/data3/kant/pastebin-cidrefs/tiles/mounts/`).The binary must be rebuilt from `~/projects/pastebin` and installed as
`/mnt/data3/kant/pastebin-tiles-bin/kant-pastebin` for `kant-pastebin.service`.
The plan directory must exist and be writable by the service user (`kant`):

```sh
install -d -o kant -g kant /mnt/data3/kant/omnisearch-plans
```

The tile host reloads mounts by directory fingerprint; no restart is needed for
the mount document, but the rebuilt binary needs a service restart.

The earlier predicate ABI work for ZOS plugins is documented separately in
`deploy/zos-plugins/PREDICATES.md`.
