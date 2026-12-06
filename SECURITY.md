# Security policy

## Supported versions

Junctura is in early development and has no releases yet. Fixes land on
`main`; please check against the latest `main` before reporting.

## Reporting a vulnerability

Please **don't open a public issue** for a security problem. Report it
privately through GitHub: open the repository's **Security** tab and click
**Report a vulnerability**. Include what you found, how to reproduce it, and
the impact you expect.

Reports are handled on a best-effort basis. You'll get a reply in the
private advisory thread, and the fix and any public advisory are coordinated
with you there before details are disclosed.

## Deployment model and known gaps

Junctura is built to run on a single host you control, with its services
reachable only from that host or a network you trust. It is **not** hardened
for exposure beyond that yet. Known gaps, tracked in
[`docs/TODO.md`](docs/TODO.md):

- The full stack publishes its service ports on all network interfaces
  (Docker's default): the web app, Ollama's API, the MinIO console,
  RabbitMQ and the monitoring UIs. Firewall the host, or bind the ports to
  `127.0.0.1`, if other machines can reach it. The no-GPU local stack
  already binds to `127.0.0.1`.
- CORS allows all origins (`web/junctura/settings.py`).
- `/metrics` is unauthenticated (`web/junctura/urls.py`).
- The summary viewer serves model-generated HTML without sanitising it
  (`web/core/views.py`).
