"""
Render the canonical data model as a Mermaid ERD.

Source of truth is `web/core/models.py`. This command introspects the models
and emits a Mermaid `erDiagram` block — run it whenever you touch the model
so `docs/architecture/data-model.md` stays in lockstep.

Usage:
    python manage.py render_erd               # print to stdout
    python manage.py render_erd --write       # update the doc in place
    python manage.py render_erd --check       # exit 1 if the doc would change

`--check` is the CI/pre-commit gate: it rewrites the rendered block into a
buffer and compares with what's currently in the file. Drift → non-zero exit.
"""
import sys
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import models as djm


APP_LABEL = "core"
DEFAULT_DOC_PATH = (
    Path(settings.BASE_DIR).parent / "docs" / "architecture" / "data-model.md"
)
MARKER_START = "<!-- ERD_AUTOGEN_START -->"
MARKER_END = "<!-- ERD_AUTOGEN_END -->"

_SCALAR_TYPES = [
    (djm.UUIDField, "uuid"),
    (djm.BigIntegerField, "bigint"),
    (djm.IntegerField, "int"),
    (djm.FloatField, "float"),
    (djm.BooleanField, "bool"),
    (djm.DateTimeField, "datetime"),
    (djm.JSONField, "json"),
    (djm.SlugField, "string"),
    (djm.CharField, "string"),
    (djm.TextField, "text"),
]


def _field_type(field: djm.Field) -> str:
    if isinstance(field, (djm.ForeignKey, djm.OneToOneField)):
        return "uuid"
    for cls, name in _SCALAR_TYPES:
        if isinstance(field, cls):
            return name
    return "string"


def _field_name(field: djm.Field) -> str:
    if isinstance(field, (djm.ForeignKey, djm.OneToOneField)):
        return field.attname  # "<name>_id"
    return field.name


def _field_flag(field: djm.Field) -> str:
    if field.primary_key:
        return "PK"
    if isinstance(field, (djm.ForeignKey, djm.OneToOneField)):
        return "FK"
    if getattr(field, "unique", False):
        return "UK"
    return ""


def _field_note(field: djm.Field, model: type) -> str:
    bits: list[str] = []
    if isinstance(field, (djm.ForeignKey, djm.OneToOneField)):
        if field.null:
            bits.append("nullable")
        if field.related_model is model:
            bits.append("self-FK")
    else:
        if field.null and not field.primary_key:
            bits.append("nullable")
        choices = getattr(field, "choices", None)
        if choices:
            values = [v for v, _ in choices]
            head = ", ".join(values[:6])
            tail = ", …" if len(values) > 6 else ""
            bits.append(f"enum: {head}{tail}")
    return "; ".join(bits)


def _concrete_fields(model):
    for field in model._meta.get_fields():
        if field.auto_created and not field.concrete:
            continue
        if field.many_to_many:
            continue
        if not field.concrete:
            continue
        yield field


def _render_entity(model) -> str:
    lines = [f"    {model.__name__} {{"]
    for field in _concrete_fields(model):
        tname = _field_type(field)
        fname = _field_name(field)
        flag = _field_flag(field)
        note = _field_note(field, model)
        flag_tok = f" {flag}" if flag else ""
        note_tok = f' "{note}"' if note else ""
        lines.append(f"        {tname} {fname}{flag_tok}{note_tok}")
    lines.append("    }")
    return "\n".join(lines)


def _fk_label(field: djm.ForeignKey) -> str:
    """FK edge reads as parent→child. Use the reverse accessor (what the
    parent calls the collection) so it reads naturally."""
    remote = field.remote_field
    related_name = getattr(remote, "related_name", None)
    if related_name and related_name != "+":
        return related_name
    return field.name


def _render_relationships(models) -> list[str]:
    lines: list[str] = []
    seen_m2m: set[tuple] = set()
    for model in models:
        for field in model._meta.get_fields():
            if not field.concrete:
                continue
            if isinstance(field, djm.ForeignKey):
                target = field.related_model
                if target is model:
                    lines.append(
                        f'    {model.__name__} ||--o| {model.__name__} : '
                        f'"{field.name} (self-FK)"'
                    )
                else:
                    lines.append(
                        f'    {target.__name__} ||--o{{ {model.__name__} : '
                        f'"{_fk_label(field)}"'
                    )
            elif isinstance(field, djm.ManyToManyField):
                # Skip M2Ms with an explicit through model — the through's
                # FKs already describe the relationship, and the through
                # model typically carries meaningful attributes (e.g. role).
                through = field.remote_field.through
                if through is not None and not through._meta.auto_created:
                    continue
                target = field.related_model
                key = tuple(sorted([model.__name__, target.__name__, field.name]))
                if key in seen_m2m:
                    continue
                seen_m2m.add(key)
                lines.append(
                    f'    {model.__name__} }}o--o{{ {target.__name__} : '
                    f'"{field.name}"'
                )
    return lines


def render_mermaid() -> str:
    models = list(apps.get_app_config(APP_LABEL).get_models())
    # Stable declaration order = models.py order.
    out = ["```mermaid", "erDiagram"]
    out.extend(_render_relationships(models))
    out.append("")
    for model in models:
        out.append(_render_entity(model))
        out.append("")
    while out and out[-1] == "":
        out.pop()
    out.append("```")
    return "\n".join(out)


def _splice(doc: str, block: str, doc_path: Path) -> str:
    if MARKER_START not in doc or MARKER_END not in doc:
        raise RuntimeError(
            f"Markers {MARKER_START!r} / {MARKER_END!r} missing from {doc_path}"
        )
    before, rest = doc.split(MARKER_START, 1)
    _, after = rest.split(MARKER_END, 1)
    return f"{before}{MARKER_START}\n{block}\n{MARKER_END}{after}"


class Command(BaseCommand):
    help = "Render the canonical data-model ERD from web/core/models.py."

    def add_arguments(self, parser):
        parser.add_argument(
            "--write", action="store_true",
            help="Rewrite the ERD block in the target doc.",
        )
        parser.add_argument(
            "--check", action="store_true",
            help="Exit 1 if the target doc's ERD block would change. For CI.",
        )
        parser.add_argument(
            "--path", type=Path, default=DEFAULT_DOC_PATH,
            help=f"Target doc path (default: {DEFAULT_DOC_PATH}).",
        )

    def handle(self, *args, write: bool = False, check: bool = False,
               path: Path = DEFAULT_DOC_PATH, **_):
        block = render_mermaid()
        if check:
            current = path.read_text()
            expected = _splice(current, block, path)
            if current != expected:
                self.stderr.write(self.style.ERROR(
                    f"ERD is stale. Run: python manage.py render_erd --write\n"
                    f"Target file: {path}"
                ))
                sys.exit(1)
            self.stdout.write(self.style.SUCCESS("ERD is up to date."))
            return
        if write:
            current = path.read_text()
            updated = _splice(current, block, path)
            if current == updated:
                self.stdout.write("ERD already up to date; no changes.")
                return
            path.write_text(updated)
            self.stdout.write(self.style.SUCCESS(f"Updated {path}"))
            return
        self.stdout.write(block)
