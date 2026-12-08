# HTTP API

The FastAPI app (`BE/src/.../api/main.py` and the routers it includes) serves everything the UI uses under
`/api`. This page is generated from the app's OpenAPI schema on every docs build. The description of a route
is the first paragraph of its handler's docstring, so write one when you add a route.

While the backend runs, the interactive Swagger UI is at <http://127.0.0.1:8010/docs> and the raw schema at
<http://127.0.0.1:8010/openapi.json>.

Conventions:

- Sessions are cookie based; every route except sign-in, the public home page data and health needs one.
- `/api/admin/*` routes need the `platform_admin` role.
- A chat turn is `POST /api/conversations/{id}/messages`, answered as a Server-Sent Events stream (see
  {doc}`../architecture/chat-turn`).

```{http-routes}
```
