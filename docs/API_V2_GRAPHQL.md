# GraphQL API

An optional, mostly read-only GraphQL endpoint next to the REST API (`/api/`; see
[Multi-Organization REST API Access](api-multi-org.md) for API keys and scopes).

## Endpoint

```
POST /api/v2/graphql/
```

It is only mounted when the optional dependencies are installed
(`pip install --require-hashes -r requirements-lock.txt -r requirements-graphql-lock.txt`, hash-locked). `update.sh` installs them on native
installs; the Docker image does not include them. The in-browser GraphiQL IDE is
served at the same URL only when `DEBUG=True`.

There is no page for GraphQL in the application: a production install serves only the `POST` endpoint,
and the GraphiQL explorer appears only when `DEBUG=True`. What an administrator can see in the app is how the
network rules treat it: **Administration → Security → API Access Control** lists *GraphQL API*
(`/api/v2/graphql/`) as one of its endpoint groups, and **Test an address** checks a source address against it.

<!-- guide-figure: guide-x3-graphql-access -->
![Test an address for the GraphQL API endpoint group, showing the decision and the rules that apply](images/guides/guide-x3-graphql-access.png "Test an address: how the API network rules treat a GraphQL request.")

1. The address to test.
2. Endpoint group: GraphQL API (/api/v2/graphql/) is one of the groups network rules cover.
3. The decision for that address, with the global mode and the rules that matched.
<!-- /guide-figure -->

## Authentication and scoping

The endpoint uses your normal **web session** (sign in first, including 2FA), so
requests need Django's CSRF token in the `X-CSRFToken` header. **API keys are not
accepted**, and there is no token or JWT sign-in. For scripts and integrations, use
the REST API with an API key.

Every query returns only data from organizations you belong to (MSP staff and
superusers see all organizations). The module view permissions apply (**View
assets**, **View passwords**, **View documents**). Other users' personal vault
entries are never listed, and password entries expose metadata only. Mutations
check your role in the target organization (`assets_create`, `assets_edit`,
`assets_delete`, `docs_create`).

Documents and diagrams follow the web app's publish rules. Lists and single
lookups return published items, including archived ones. Drafts and documents
pending review are included only where you can edit them: **Edit documents**
(`docs_edit`) in their organization, or **Edit KB articles** for global KB
articles. Use `isPublished`, `isDraft` and `isArchived` to tell them apart.

Unlike the REST API, GraphQL has no rate limit of its own. The network rules and per-address limits of
[API Access Control](API_ACCESS_CONTROL.md) do apply to it, because it is one of the covered endpoint groups.

## Queries

Lists are plain lists (no paging or Relay connections). Arguments in brackets are
optional.

| Query | Returns |
|-------|---------|
| `me` | The signed-in user |
| `user(id)`, `users` | Users you can see |
| `organization(id)`, `organizations`, `myOrganization` | Organizations, with `assetCount` and `passwordCount` |
| `asset(id)`, `assets(organizationId)` | Assets |
| `assetTypes` | Asset types |
| `password(id)`, `passwords(organizationId)` | Vault entry metadata: title, username, URL, type. Never the secret. |
| `document(id)`, `documents(organizationId)` | Documents, including the body |
| `diagram(id)`, `diagrams(organizationId)` | Diagrams, including the diagram XML |
| `location(id)`, `locations` | Locations |
| `websiteMonitor(id)`, `websiteMonitors(organizationId)` | Website monitors: URL, status, last check, status code, response time, SSL and domain expiry |
| `expirations(organizationId)`, `expiringSoon(days = 30)` | Tracked expirations, with `daysUntilExpiry` |
| `dashboardStats` | Counts of organizations, assets, passwords, documents, diagrams and active monitors |

Use the GraphiQL schema explorer (in development) for every field of every type.

## Mutations

| Mutation | Arguments |
|----------|-----------|
| `createAsset` | `name!`, `organizationId!`, `assetType`, `manufacturer`, `model`, `serialNumber` |
| `updateAsset` | `id!`, `name`, `manufacturer`, `model`, `serialNumber` |
| `deleteAsset` | `id!` |
| `createDocument` | `title!`, `content!`, `organizationId!` |

Each returns `success` and `errors`, plus the `asset` or `document` it created or
changed. `createDocument` publishes the document only if you have **Publish
documents** (`docs_publish`) in that organization. Otherwise it is saved as a
draft, and `message` says so.

## Examples

```graphql
query {
  me { username }
  websiteMonitors {
    name
    url
    status
    lastCheckedAt
    sslExpiresAt
    organization { name }
  }
}
```

```graphql
query ($org: Int) {
  assets(organizationId: $org) {
    id
    name
    assetType
    serialNumber
  }
}
```

```graphql
mutation {
  createAsset(name: "Core Switch", organizationId: 3, assetType: "switch") {
    success
    errors
    asset { id name }
  }
}
```

From a page in the app (same session), send the CSRF token with the request:

```javascript
const csrf = document.cookie.match(/csrftoken=([^;]+)/)[1];
const res = await fetch('/api/v2/graphql/', {
  method: 'POST',
  credentials: 'same-origin',
  headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
  body: JSON.stringify({ query: '{ me { username } }' }),
});
console.log(await res.json());
```

## Errors

Errors come back in the standard GraphQL shape:

```json
{
  "data": null,
  "errors": [
    {
      "message": "Authentication required",
      "locations": [{"line": 2, "column": 3}],
      "path": ["assets"]
    }
  ]
}
```

## Support

- **Issues**: https://github.com/agit8or1/clientst0r/issues
