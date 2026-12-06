#!/usr/bin/env python3
"""Render the launch-inventory autogen section.

Parses ``start.sh`` and ``.sops.yaml`` to enumerate every file, secret,
env-var, and compose include that the junctura stack pulls in at boot,
then splices the result into ``docs/architecture/launch-inventory.md``
between the ``<!-- INVENTORY_AUTOGEN_* -->`` markers.

    python3 scripts/render_launch_inventory.py            # --write (default)
    python3 scripts/render_launch_inventory.py --check    # exit 1 if stale
    python3 scripts/render_launch_inventory.py --emit     # print block to stdout

Pure stdlib — no PyYAML, no Docker, no stack-up requirement.

Parsing strategy: regex against the well-known shapes in start.sh
(`source env/...`, `sops --decrypt ... env/...`, `cat > .env << EOF`,
`COMPOSE_FILES="..."`, the `vllm` overlay block). If any pattern stops
matching after a refactor, this script fails loudly; the pre-commit
drift gate then surfaces the regression on the same commit.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
START_SH = REPO_ROOT / "start.sh"
SOPS_YAML = REPO_ROOT / ".sops.yaml"
DOC_PATH = REPO_ROOT / "docs/architecture/launch-inventory.md"
MARKER_START = "<!-- INVENTORY_AUTOGEN_START -->"
MARKER_END = "<!-- INVENTORY_AUTOGEN_END -->"


def _read(path: Path) -> str:
    if not path.exists():
        sys.exit(f"render_launch_inventory: {path.relative_to(REPO_ROOT)} not found")
    return path.read_text()


def parse_dotenv_heredoc(text: str) -> list[tuple[str, str]]:
    """Pull ``VAR=$(cmd)`` lines out of the ``cat > .env << EOF ... EOF`` block."""
    m = re.search(r"cat > \.env <<\s*EOF\n(.*?)\nEOF", text, re.DOTALL)
    if not m:
        sys.exit("render_launch_inventory: could not locate .env heredoc in start.sh")
    rows: list[tuple[str, str]] = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        var, _, val = line.partition("=")
        rows.append((var, val))
    return rows


def parse_sourced_env_files(text: str) -> list[str]:
    """Find ``source env/<file>`` invocations (the plaintext-config layer)."""
    return sorted(set(re.findall(r"^\s*source\s+(env/[^\s]+)", text, re.MULTILINE)))


def parse_sops_decrypts(text: str) -> list[dict]:
    """Match every ``sops --decrypt ... env/<file>`` call and infer the target.

    Skip lines wrapped in ``echo`` — those are error-hint strings, not
    real invocations. Two real shapes today:

    1. Captured into a shell variable then ``eval``'d (secrets.env.sops).
    2. Redirected to a host file path (cookies.sops).
    """
    decrypts: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("#") or line.startswith("echo "):
            continue
        if "sops --decrypt" not in line and "sops\t--decrypt" not in line:
            continue

        m1 = re.search(
            r'(\w+)="\$\(sops\s+--decrypt[^)]*\s+(env/[^\s")]+)"?\)',
            line,
        )
        if m1:
            key = (m1.group(2), f"var:{m1.group(1)}")
            if key not in seen:
                seen.add(key)
                decrypts.append(
                    {
                        "file": m1.group(2),
                        "target": f"shell var `${m1.group(1)}` → eval into env (in-memory)",
                    }
                )
            continue

        m2 = re.search(
            r'sops\s+--decrypt[^\n]*\s+(env/[^\s]+)\s+>\s*"?([^\s"]+)"?',
            line,
        )
        if m2:
            key = (m2.group(1), f"file:{m2.group(2)}")
            if key not in seen:
                seen.add(key)
                decrypts.append(
                    {
                        "file": m2.group(1),
                        "target": f"host file `{m2.group(2)}`",
                    }
                )

    decrypts.sort(key=lambda d: d["file"])
    return decrypts


def parse_compose_includes(text: str) -> list[dict]:
    """Tease apart the always-on compose files from the ``vllm``-arg overlay."""
    rows: list[dict] = []

    base = re.search(r'COMPOSE_FILES="([^"]+)"', text)
    if not base:
        sys.exit("render_launch_inventory: could not locate base COMPOSE_FILES in start.sh")
    for f in re.findall(r"-f\s+(\S+)", base.group(1)):
        rows.append({"file": f, "always": True, "trigger": "—"})

    overlay = re.search(
        r'\[\[\s*"\$\{1:-\}"\s*==\s*"vllm"\s*\]\][^\n]*\n(?:[^\n]*\n){0,4}?\s*COMPOSE_FILES="\$COMPOSE_FILES\s+-f\s+(\S+)"',
        text,
    )
    if not overlay:
        sys.exit("render_launch_inventory: could not locate vllm overlay in start.sh")
    rows.append({"file": overlay.group(1), "always": False, "trigger": "`./start.sh vllm …`"})

    return rows


def parse_exports(text: str) -> list[tuple[str, str]]:
    """Find host-side ``export VAR=...`` lines so the inventory can call out
    what start.sh exports beyond the env files (e.g. ``GPG_TTY``,
    ``COOKIES_HOST_PATH``)."""
    rows: list[tuple[str, str]] = []
    for m in re.finditer(r"^\s*export\s+([A-Z_][A-Z0-9_]*)(?:=(\S+))?", text, re.MULTILINE):
        var, val = m.group(1), m.group(2) or "(value set on a previous line)"
        rows.append((var, val))
    # Pick up the COOKIES_HOST_PATH derivation explicitly — it's set on its own
    # line and then exported via a bare `export VAR` later.
    cookies = re.search(
        r"COOKIES_HOST_PATH=\"([^\"]+)\"",
        text,
    )
    if cookies:
        rows = [(v, val if v != "COOKIES_HOST_PATH" else cookies.group(1)) for v, val in rows]
    return sorted(set(rows))


def parse_sops_routing(yaml_text: str) -> list[dict]:
    """Tiny line-parser for ``.sops.yaml`` ``creation_rules`` (no PyYAML).

    Only rules with a non-empty ``path_regex`` are returned — drops the
    bare ``creation_rules:`` header.
    """
    rules: list[dict] = []
    current: dict = {}
    for raw in yaml_text.splitlines():
        line = raw.rstrip()
        if line.startswith("  - "):
            if current.get("path_regex"):
                rules.append(current)
            current = {}
            line = line[4:]
        else:
            line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        current[key.strip()] = val.strip()
    if current.get("path_regex"):
        rules.append(current)
    return rules


def fmt_table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return f"_(none)_\n"
    out = ["| " + " | ".join(headers) + " |"]
    out.append("|" + "|".join(["---"] * len(headers)) + "|")
    for row in rows:
        out.append("| " + " | ".join(row) + " |")
    return "\n".join(out) + "\n"


def render() -> str:
    start_text = _read(START_SH)
    sops_text = _read(SOPS_YAML)

    dotenv_rows = parse_dotenv_heredoc(start_text)
    sourced = parse_sourced_env_files(start_text)
    decrypts = parse_sops_decrypts(start_text)
    compose = parse_compose_includes(start_text)
    exports = parse_exports(start_text)
    sops_rules = parse_sops_routing(sops_text)

    parts: list[str] = []
    parts.append(
        "_This section is auto-generated by `scripts/render_launch_inventory.py` "
        "from `start.sh` and `.sops.yaml`. Do not edit by hand — regenerate with "
        "`python3 scripts/render_launch_inventory.py`._\n"
    )

    parts.append("### Compose files included\n")
    parts.append(
        fmt_table(
            ["File", "Always", "Trigger"],
            [[r["file"], "yes" if r["always"] else "no", r["trigger"]] for r in compose],
        )
    )

    parts.append("### Generated `.env` (rewritten each launch)\n")
    parts.append(
        fmt_table(
            ["Variable", "Source"],
            [[v, f"`{val}`"] for v, val in dotenv_rows],
        )
    )

    parts.append("### Plaintext env files sourced\n")
    parts.append(
        fmt_table(
            ["File", "Notes"],
            [[f"`{f}`", "committed; non-secret deployment knobs"] for f in sourced],
        )
    )

    parts.append("### Encrypted files decrypted via `sops`\n")
    parts.append(
        fmt_table(
            ["File", "Decryption target"],
            [[f"`{d['file']}`", d["target"]] for d in decrypts],
        )
    )

    parts.append("### `.sops.yaml` routing\n")
    parts.append(
        fmt_table(
            ["path_regex", "PGP recipient"],
            [
                [f"`{r.get('path_regex', '?')}`", f"`{r.get('pgp', '?')}`"]
                for r in sops_rules
            ],
        )
    )

    parts.append("### Host-side env vars exported by `start.sh`\n")
    parts.append(
        "These are set by `start.sh` itself (separate from `env/config.env` "
        "and the decrypted secrets) and inherited by every `docker compose` "
        "invocation.\n\n"
    )
    parts.append(
        fmt_table(
            ["Variable", "Value / derivation"],
            [[v, f"`{val}`"] for v, val in exports],
        )
    )

    return "\n".join(parts).rstrip() + "\n"


def splice(embed: str) -> tuple[str, str]:
    """Splice ``embed`` between the AUTOGEN markers in launch-inventory.md.

    Returns ``(current_doc, updated_doc)`` so the caller can decide
    whether to write or just compare for drift.
    """
    current = DOC_PATH.read_text()
    if MARKER_START not in current or MARKER_END not in current:
        sys.exit(
            f"ERROR: markers {MARKER_START!r}/{MARKER_END!r} missing from {DOC_PATH}"
        )
    before, rest = current.split(MARKER_START, 1)
    _, after = rest.split(MARKER_END, 1)
    updated = f"{before}{MARKER_START}\n{embed}{MARKER_END}{after}"
    return current, updated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--write",
        action="store_true",
        help="Update launch-inventory.md in place (default).",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if the autogen block is stale; touch nothing.",
    )
    mode.add_argument(
        "--emit",
        action="store_true",
        help="Print the rendered block to stdout (no file I/O).",
    )
    args = parser.parse_args()

    embed = render()
    if args.emit:
        sys.stdout.write(embed)
        return 0

    current, updated = splice(embed)
    if args.check:
        if current != updated:
            sys.stderr.write(
                f"Launch inventory is stale: {DOC_PATH.relative_to(REPO_ROOT)}\n"
                "Run python3 scripts/render_launch_inventory.py and commit the result.\n"
            )
            return 1
        print("Launch inventory is up to date.")
        return 0

    # Default: --write
    if current == updated:
        print("Launch inventory already up to date; no changes.")
    else:
        DOC_PATH.write_text(updated)
        print(f"Updated {DOC_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
