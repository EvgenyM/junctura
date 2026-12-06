#!/usr/bin/env python3
"""
Render the junctura service topology as a Mermaid `flowchart` block.

Source of truth is the union of all compose files that comprise the
deployed stack: `compose-dev.yml`, `compose-vllm.yml` (alternative LLM
backend), and `docker-compose.monitoring.yml` (always loaded by
`./start.sh`). We don't parse YAML directly — instead we shell out to
`docker compose -f <each> config --format json`, which resolves all
`${VAR}` interpolations and gives us a stable JSON shape that needs no
third-party Python deps.

Splicing into the target doc happens in scripts/render_arch.sh —
this script is just the renderer.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COMPOSE_FILES = [
    REPO_ROOT / "compose-dev.yml",
    REPO_ROOT / "compose-vllm.yml",
    REPO_ROOT / "docker-compose.monitoring.yml",
]

# Image-prefix patterns that mark a service as a "data store" (cylinder
# shape, the universally-recognized DB symbol). Keep this conservative:
# Loki and Prometheus are technically TSDBs but architecturally read as
# services, not databases. `minio/minio` is the server (DB);
# `minio/mc` is the client (NOT a DB) — match the server precisely.
_DB_IMAGE_PATTERNS = (
    "postgres:", "postgres ",
    "minio/minio:", "minio/minio ",
    "redis:", "redis ",
    "mysql:", "mysql ",
    "mariadb:", "mariadb ",
    "mongo:", "mongodb:",
    "elasticsearch:",
)

# Curated runtime "uses" relationships that compose doesn't declare —
# typically because the dependency isn't a startup-ordering concern
# (e.g. an HTTP endpoint called during request processing, not at boot).
# Auto-deriving this from `environment` is too noisy: most junctura
# services pull `env/config.env` via `env_file:`, which mentions every
# infrastructural endpoint, so the merged env makes every service look
# like it talks to every other.
#
# Keyed by compose service name (NOT container_name). Each pair is
# rendered as a dotted "uses" arrow only if both endpoints exist in
# the merged config and the pair isn't already a depends_on edge.
_RUNTIME_USES: dict[str, list[str]] = {
    # summarizer calls ollama via OLLAMA_ENDPOINT at runtime; no
    # depends_on (ollama has no healthcheck). vLLM is covered by
    # compose-vllm.yml's explicit depends_on.
    "media-summarizer": ["ollama"],
}

# Themed groupings for the topology diagram. Curated by hand because the
# right grouping is editorial (not derivable from compose). Order here
# is the top-to-bottom rendering order. Services not in any group fall
# into a final "other" subgraph (so adding a new service degrades
# gracefully — it just shows up in "other" until someone classifies it).
#
# Keys are compose service names (NOT container_names).
_SERVICE_GROUPS: list[tuple[str, list[str]]] = [
    ("core pipeline", [
        "junctura-web",
        "media-extractor",
        "media-transcriber",
        "media-summarizer",
        "media-processing-broker",
    ]),
    ("data plane", [
        "postgres",
        "pgbouncer",
        "minio",
        "minio-init",
        "junctura-backup",
    ]),
    ("LLM backends", [
        "ollama",
        "vllm",
    ]),
    ("metrics & logs", [
        "prometheus",
        "alertmanager",
        "grafana",
        "loki",
        "promtail",
        "node-exporter",
        "cadvisor",
        "dcgm-exporter",
        "postgres-exporter",
        "pgbouncer-exporter",
        "ollama-exporter",
    ]),
    ("error tracking", [
        "glitchtip-db",
        "glitchtip-redis",
        "glitchtip-migrate",
        "glitchtip-web",
        "glitchtip-worker",
        "glitchtip-bootstrap",
    ]),
]


def load_compose(compose_paths: list[Path]) -> dict:
    """Return interpolated compose definition (all profiles enabled,
    union of all input files) as a dict.

    Profile-gated services (e.g. `junctura-backup`) are excluded by
    default; we enumerate all profiles via `--profiles` and re-run
    config with each enabled, so the diagram covers the full topology.

    The only required interpolation in our compose files is
    `${COOKIES_HOST_PATH:?...}`; we set a sentinel value to satisfy the
    `:?` check. Other unset env vars emit warnings on stderr (we drop
    them) but use empty strings, which is fine for diagram purposes.
    """
    env = {**os.environ, "COOKIES_HOST_PATH": os.environ.get("COOKIES_HOST_PATH", "/dev/null")}
    file_args: list[str] = []
    for p in compose_paths:
        if not p.exists():
            sys.exit(f"compose file not found: {p}")
        file_args += ["-f", str(p)]

    profiles_proc = subprocess.run(
        ["docker", "compose", *file_args, "config", "--profiles"],
        capture_output=True, text=True, env=env, cwd=REPO_ROOT,
    )
    if profiles_proc.returncode != 0:
        sys.stderr.write(profiles_proc.stderr)
        sys.exit(f"docker compose config --profiles failed (exit {profiles_proc.returncode})")
    profiles = [p for p in profiles_proc.stdout.split() if p]

    cmd = ["docker", "compose", *file_args]
    for p in profiles:
        cmd += ["--profile", p]
    cmd += ["config", "--format", "json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=REPO_ROOT)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        sys.exit(f"docker compose config failed (exit {proc.returncode})")
    return json.loads(proc.stdout)


# -- Service classification ---------------------------------------------------

def display_id(service_name: str, svc: dict) -> str:
    """Node id for Mermaid. Prefer container_name (matches `docker ps`)."""
    return svc.get("container_name") or service_name


def is_database(svc: dict) -> bool:
    """True if the service's image marks it as a data store (cylinder shape)."""
    img = (svc.get("image") or "").lower()
    return any(img.startswith(p) for p in _DB_IMAGE_PATTERNS)


def is_gpu(svc: dict) -> bool:
    deploy = svc.get("deploy") or {}
    reservations = (deploy.get("resources") or {}).get("reservations") or {}
    devices = reservations.get("devices") or []
    return any("gpu" in (d.get("capabilities") or []) for d in devices)


def host_ports(svc: dict) -> list[str]:
    """Sorted list of unique host ports as strings."""
    out: set[str] = set()
    for p in svc.get("ports") or []:
        published = p.get("published")
        if published is not None and published != "":
            out.add(str(published))
    return sorted(out, key=lambda s: int(s) if s.isdigit() else 0)


def is_profile_gated(svc: dict) -> bool:
    return bool(svc.get("profiles"))


def named_volumes(svc: dict) -> list[str]:
    """Named-volume sources mounted into this service (skip bind/tmpfs)."""
    out: list[str] = []
    for v in svc.get("volumes") or []:
        if v.get("type") == "volume":
            src = v.get("source")
            if src:
                out.append(src)
    return out


def depends_on(svc: dict) -> list[str]:
    """List of target service names (condition stripped — orchestration
    detail, not architectural)."""
    deps = svc.get("depends_on") or {}
    if isinstance(deps, list):
        return list(deps)
    return list(deps.keys())


# -- Curated runtime edges ----------------------------------------------------

def curated_runtime_edges(
    services: dict[str, dict],
    nid: dict[str, str],
) -> list[tuple[str, str]]:
    """Return (src_id, dst_id) pairs from `_RUNTIME_USES`, filtered to
    pairs whose endpoints both exist in the merged compose config."""
    edges: list[tuple[str, str]] = []
    for src_name, targets in _RUNTIME_USES.items():
        if src_name not in services:
            continue
        for tgt_name in targets:
            if tgt_name in services:
                edges.append((nid[src_name], nid[tgt_name]))
    return edges


# -- Mermaid emission ---------------------------------------------------------

def _service_shape(label: str, svc: dict) -> str:
    """Cylinder for databases, rectangle for everything else."""
    if is_database(svc):
        return f'[("{label}")]'
    return f'["{label}"]'


def _build_label(node_id: str, gpu: bool, ports: list[str]) -> str:
    bits: list[str] = [node_id]
    if gpu:
        bits[0] = f"{node_id} [gpu]"
    if ports:
        bits.append(":" + ", :".join(ports))
    return "<br/>".join(bits)


def _subgraph_id(group_name: str) -> str:
    """Mermaid subgraph IDs must be valid identifiers."""
    out = []
    for ch in group_name:
        out.append(ch if ch.isalnum() else "_")
    return "g_" + "".join(out)


def render(compose: dict) -> str:
    services: dict[str, dict] = compose.get("services") or {}
    volumes: dict[str, dict] = compose.get("volumes") or {}

    nid: dict[str, str] = {name: display_id(name, svc) for name, svc in services.items()}
    ordered_volumes = sorted(volumes.keys())

    # Bucket services by curated group, with an "other" fallback for
    # any service we haven't classified.
    grouped: list[tuple[str, list[str]]] = [(g, []) for g, _ in _SERVICE_GROUPS]
    name_to_group: dict[str, list[str]] = {}
    for gname, members in grouped:
        name_to_group[gname] = members
    declared_members: set[str] = {
        m for _, members in _SERVICE_GROUPS for m in members
    }
    others: list[str] = []
    for sname in services:
        if sname in declared_members:
            for gname, members in _SERVICE_GROUPS:
                if sname in members:
                    name_to_group[gname].append(sname)
                    break
        else:
            others.append(sname)
    if others:
        grouped.append(("other", others))

    lines: list[str] = [
        "```mermaid",
        '%%{init: {"flowchart": {"defaultRenderer": "elk"}}}%%',
        "flowchart TD",
    ]

    placed: set[str] = set()
    for gname, members in grouped:
        if not members:
            continue
        sg_id = _subgraph_id(gname)
        lines.append(f'    subgraph {sg_id}["{gname}"]')
        # Force vertical stacking inside each subgraph — without this,
        # dagre lays nodes out horizontally to minimize edge crossings,
        # which on a dense graph produces a wide-narrow strip.
        lines.append("        direction TB")
        for sname in sorted(members, key=lambda n: nid[n]):
            svc = services[sname]
            label = _build_label(nid[sname], is_gpu(svc), host_ports(svc))
            shape = _service_shape(label, svc)
            line = f"        {nid[sname]}{shape}"
            if is_profile_gated(svc):
                line += ":::profile"
            lines.append(line)
            placed.add(nid[sname])
        lines.append("    end")

    # Volume nodes (subroutine boxes — distinct from DB cylinders).
    if ordered_volumes:
        lines.append("")
        lines.append('    subgraph vols["named volumes"]')
        lines.append("        direction TB")
        for v in ordered_volumes:
            lines.append(f'        {v}[["{v}"]]')
        lines.append("    end")

    # depends_on edges (solid arrow, no label).
    dep_edges: set[tuple[str, str]] = set()
    for sname, svc in services.items():
        for target_name in depends_on(svc):
            if target_name in nid:
                dep_edges.add((nid[sname], nid[target_name]))
    if dep_edges:
        lines.append("")
        for src, dst in sorted(dep_edges):
            lines.append(f"    {src} --> {dst}")

    # Runtime "uses" edges (dotted arrow), curated. Suppressed when
    # depends_on already covers the pair — keeps the diagram tidy.
    use_edges = curated_runtime_edges(services, nid)
    use_only = [(s, d) for (s, d) in use_edges if (s, d) not in dep_edges]
    if use_only:
        lines.append("")
        for src, dst in use_only:
            lines.append(f"    {src} -.-> {dst}")

    # Volume mount edges (solid line, no arrowhead — visually distinct
    # from depends_on arrows and runtime dotted arrows).
    vol_edges: list[tuple[str, str]] = []
    for sname, svc in services.items():
        for vol in named_volumes(svc):
            vol_edges.append((nid[sname], vol))
    if vol_edges:
        lines.append("")
        for src, dst in sorted(vol_edges):
            lines.append(f"    {src} --- {dst}")

    if any(is_profile_gated(svc) for _, svc in services.items()):
        lines.append("")
        lines.append("    classDef profile stroke-dasharray:5 5")

    lines.append("```")
    return "\n".join(lines)


def main(argv: Iterable[str]) -> int:
    args = list(argv)
    if args:
        compose_paths = [Path(a) for a in args]
    else:
        compose_paths = DEFAULT_COMPOSE_FILES
    compose = load_compose(compose_paths)
    print(render(compose))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
