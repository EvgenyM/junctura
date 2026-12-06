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

- Several services have no authentication of their own: the web app's
  API, Ollama, Prometheus, Loki, Alertmanager and the metrics exporters.
  Their ports listen on `127.0.0.1` by default; widening `PUBLISH_ADDRESS`
  (`env/config.env`) to `0.0.0.0` or a LAN address exposes them to that
  whole network, and host firewalls such as ufw don't filter
  Docker-published ports. To use the stack from another machine, prefer
  an SSH tunnel: see [network exposure](docs/guides/configuration.md#network-exposure).
- RabbitMQ's only user comes from `BROKER_USER` / `BROKER_PW`. Left unset,
  it falls back to `guest` / `guest`, which the official image accepts
  from any network: set your own.
- CORS allows all origins (`web/junctura/settings.py`).
- `/metrics` is unauthenticated (`web/junctura/urls.py`).
- The summary viewer serves model-generated HTML without sanitising it
  (`web/core/views.py`).
