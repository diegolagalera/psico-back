"""
Carga automática de las secuencias de correo escritas en Markdown.

Lee los archivos de `backend/contenido_emails/`:
  - secuencia-leads-20-correos.md   → 20 correos de bienvenida
  - newsletter-semanal-24-correos.md → 24 newsletters semanales

Por cada correo genera la plantilla HTML (texto sencillo, sin estilos), la guarda
en la biblioteca de plantillas y la coloca en su día del embudo de nuevos leads.

Calendario (el «día N» del embudo se envía N × 24 h después del registro):
  - Secuencia: el «Día X» del documento va al día X + 1 del embudo
    (correo 1 → 24 h, correo 2 → 48 h, correo 3 → 72 h…).
  - Newsletter: la semana 1 va al día 44 y luego una cada 7 días.

Se ejecuta sola al arrancar el servidor, solo la primera vez (si ya están
cargadas no toca nada, para respetar lo que se edite desde el panel).
Para volver a cargarlas después de cambiar los .md:
    python import_email_sequences.py --force
"""

from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass

from app.marketing_models import (
    MarketingAutomationStep,
    MarketingTemplate,
)
from app.models import db

CONTENT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "contenido_emails")
)
LEADS_FILE = "secuencia-leads-20-correos.md"
NEWSLETTER_FILE = "newsletter-semanal-24-correos.md"

# Desplazamiento del calendario: el «Día 0» del documento sale a las 24 h.
LEADS_DAY_OFFSET = 1
NEWSLETTER_FIRST_DAY = 44
NEWSLETTER_EVERY_DAYS = 7

# Marca para saber si ya se importaron (nombre de archivo de la primera plantilla)
_IMPORT_MARKER = "secuencia-leads-01.html"


@dataclass
class ParsedEmail:
    kind: str  # 'leads' | 'newsletter'
    number: int
    funnel_day: int
    topic: str
    subject: str
    preheader: str
    body_md: str

    @property
    def filename(self) -> str:
        prefix = "secuencia-leads" if self.kind == "leads" else "newsletter-semana"
        return f"{prefix}-{self.number:02d}.html"

    @property
    def template_name(self) -> str:
        if self.kind == "leads":
            return f"Bienvenida {self.number:02d} · Día {self.funnel_day} · {self.topic}"
        return f"Newsletter semana {self.number:02d} · Día {self.funnel_day} · {self.topic}"

    @property
    def step_title(self) -> str:
        if self.kind == "leads":
            return f"Bienvenida {self.number} · {self.topic}"
        return f"Newsletter semana {self.number} · {self.topic}"


# ==============================================================================
# LECTURA DEL MARKDOWN
# ==============================================================================

_LEADS_HEADER = re.compile(r"^##\s+(\d+)\s*·\s*Día\s+(\d+)\s*·\s*(.+?)\s*$")
_NEWS_HEADER = re.compile(r"^##\s+Semana\s+(\d+)\s*·\s*(.+?)\s*$")
_SUBJECT = re.compile(r"^\*\*Asunto:\*\*\s*(.+?)\s*$")
_PREHEADER = re.compile(r"^\*\*Preheader:\*\*\s*(.+?)\s*$")


def parse_markdown_emails(text: str, kind: str) -> list[ParsedEmail]:
    """Divide el documento por sus `## …` y extrae asunto, preheader y cuerpo."""
    header_re = _LEADS_HEADER if kind == "leads" else _NEWS_HEADER
    emails: list[ParsedEmail] = []
    current: dict | None = None

    def _close():
        if not current:
            return
        body_lines = current["lines"]
        # Quitar el separador final '---' y líneas vacías sobrantes
        while body_lines and body_lines[-1].strip() in ("", "---"):
            body_lines.pop()
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        if not current.get("subject"):
            raise ValueError(f"Al correo «{current['topic']}» le falta el **Asunto:**")
        emails.append(
            ParsedEmail(
                kind=kind,
                number=current["number"],
                funnel_day=current["funnel_day"],
                topic=current["topic"],
                subject=current["subject"],
                preheader=current.get("preheader", ""),
                body_md="\n".join(body_lines),
            )
        )

    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("## "):
            _close()
            current = None
            m = header_re.match(line)
            if not m:
                continue  # p. ej. «## Notas para revisar»: no es un correo
            if kind == "leads":
                number, doc_day, topic = int(m.group(1)), int(m.group(2)), m.group(3)
                funnel_day = doc_day + LEADS_DAY_OFFSET
            else:
                number, topic = int(m.group(1)), m.group(2)
                funnel_day = NEWSLETTER_FIRST_DAY + (number - 1) * NEWSLETTER_EVERY_DAYS
            current = {
                "number": number,
                "funnel_day": funnel_day,
                "topic": topic.strip(),
                "lines": [],
            }
            continue
        if current is None:
            continue
        if not current.get("subject") and (m := _SUBJECT.match(line)):
            current["subject"] = m.group(1)
            continue
        if not current.get("preheader") and (m := _PREHEADER.match(line)):
            current["preheader"] = m.group(1)
            continue
        current["lines"].append(line)
    _close()
    return emails


# ==============================================================================
# MARKDOWN → HTML SENCILLO (solo texto, sin estilos ni decoración)
# ==============================================================================

_URL_RE = re.compile(r"https?://[^\s<]+")


def _inline(text: str) -> str:
    """Escapa el texto y aplica **negrita** y enlaces."""
    out = html.escape(text, quote=False)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"\[nombre\]", "[Nombre]", out, flags=re.IGNORECASE)

    def _link(m: re.Match) -> str:
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:)":
            trail = url[-1] + trail
            url = url[:-1]
        return f'<a href="{html.escape(url)}">{url}</a>{trail}'

    return _URL_RE.sub(_link, out)


def _render_block(block: str) -> str:
    lines = [l.strip() for l in block.splitlines() if l.strip()]
    if all(l.startswith("- ") for l in lines):
        return "<ul>" + "".join(f"<li>{_inline(l[2:])}</li>" for l in lines) + "</ul>"
    if all(re.match(r"^\d+\.\s", l) for l in lines):
        items = [_inline(re.sub(r"^\d+\.\s+", "", l)) for l in lines]
        return "<ol>" + "".join(f"<li>{i}</li>" for i in items) + "</ol>"
    return "<p>" + "<br>\n".join(_inline(l) for l in lines) + "</p>"


def build_email_html(email: ParsedEmail) -> str:
    """El correo tal cual está escrito: párrafos, saltos de línea, negritas y enlaces."""
    blocks = [b for b in re.split(r"\n\s*\n", email.body_md.strip()) if b.strip()]
    body = "\n".join(_render_block(b) for b in blocks)
    title = html.escape(email.subject, quote=False)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>{title}</title>
</head>
<body>
{body}
</body>
</html>
"""


# ==============================================================================
# GUARDADO EN BASE DE DATOS
# ==============================================================================


def load_all_emails(content_dir: str = CONTENT_DIR, include_newsletter: bool = True) -> list[ParsedEmail]:
    emails: list[ParsedEmail] = []
    sources = [(LEADS_FILE, "leads")]
    if include_newsletter:
        sources.append((NEWSLETTER_FILE, "newsletter"))
    for filename, kind in sources:
        path = os.path.join(content_dir, filename)
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            emails.extend(parse_markdown_emails(f.read(), kind))
    days = [e.funnel_day for e in emails]
    dupes = sorted({d for d in days if days.count(d) > 1})
    if dupes:
        raise ValueError(f"Hay dos correos el mismo día del embudo: {dupes}")
    return emails


def _renumber_steps() -> None:
    steps = MarketingAutomationStep.query.order_by(
        MarketingAutomationStep.delay_hours.asc(), MarketingAutomationStep.id.asc()
    ).all()
    for idx, s in enumerate(steps, start=1):
        s.step_order = idx


class _ImportLock:
    """
    Bloqueo entre los procesos de gunicorn (solo MySQL).
    Usa una conexión propia que se mantiene abierta hasta soltarlo: GET_LOCK
    pertenece a la conexión, y la de la sesión vuelve al pool en cada commit.
    """

    def __init__(self):
        self.conn = None

    def __enter__(self) -> bool:
        if db.engine.dialect.name != "mysql":
            return True
        from sqlalchemy import text

        self.conn = db.engine.connect()
        got = self.conn.execute(text("SELECT GET_LOCK('vat_email_sequences', 120)")).scalar()
        # Cerrar la transacción abierta de la sesión: en MySQL (REPEATABLE READ)
        # seguiría viendo la foto de antes y no notaría lo que importó el otro proceso.
        db.session.rollback()
        return bool(got)

    def __exit__(self, *exc):
        if self.conn is not None:
            from sqlalchemy import text

            try:
                self.conn.execute(text("SELECT RELEASE_LOCK('vat_email_sequences')"))
            except Exception:
                pass
            self.conn.close()
        return False


_GENERATED_PREFIXES = ("secuencia-leads-", "newsletter-semana-")


def repair_duplicates() -> dict:
    """
    Quita plantillas y días del embudo duplicados (p. ej. si dos procesos
    importaron a la vez) sin perder historial:
    - Plantillas generadas con el mismo archivo → se queda la más antigua.
    - Días con las mismas horas → se queda el de serie o el más antiguo; sus
      envíos se pasan al que queda y los repetidos para la misma persona se borran
      (si uno ya se había enviado, se conserva ese).
    """
    from app.marketing_models import MarketingAutomationQueue, MarketingCampaign

    fixed = {"templates_removed": 0, "steps_removed": 0, "queue_removed": 0, "queue_moved": 0}

    # --- Plantillas ---
    by_file: dict[str, list[MarketingTemplate]] = {}
    for tpl in MarketingTemplate.query.order_by(MarketingTemplate.id.asc()).all():
        name = tpl.original_filename or ""
        if name.startswith(_GENERATED_PREFIXES):
            by_file.setdefault(name, []).append(tpl)
    for tpls in by_file.values():
        keep, dupes = tpls[0], tpls[1:]
        for dup in dupes:
            MarketingAutomationStep.query.filter_by(template_id=dup.id).update(
                {"template_id": keep.id}, synchronize_session=False
            )
            MarketingCampaign.query.filter_by(template_id=dup.id).update(
                {"template_id": keep.id}, synchronize_session=False
            )
            db.session.delete(dup)
            fixed["templates_removed"] += 1

    # --- Días del embudo ---
    by_hours: dict[int, list[MarketingAutomationStep]] = {}
    for st in MarketingAutomationStep.query.order_by(MarketingAutomationStep.id.asc()).all():
        by_hours.setdefault(int(st.delay_hours or 0), []).append(st)
    done_states = ("sent",)
    for steps in by_hours.values():
        if len(steps) < 2:
            continue
        steps.sort(key=lambda s: (0 if s.is_default else 1, s.id))
        keep, dupes = steps[0], steps[1:]
        kept_rows = {
            r.email: r for r in MarketingAutomationQueue.query.filter_by(step_id=keep.id).all()
        }
        for dup in dupes:
            for row in MarketingAutomationQueue.query.filter_by(step_id=dup.id).all():
                existing = kept_rows.get(row.email)
                if existing is None:
                    row.step_id = keep.id
                    kept_rows[row.email] = row
                    fixed["queue_moved"] += 1
                elif row.status in done_states and existing.status not in done_states:
                    db.session.delete(existing)
                    db.session.flush()
                    row.step_id = keep.id
                    kept_rows[row.email] = row
                    fixed["queue_moved"] += 1
                    fixed["queue_removed"] += 1
                else:
                    db.session.delete(row)
                    fixed["queue_removed"] += 1
            db.session.flush()
            keep.total_sent = int(keep.total_sent or 0) + int(dup.total_sent or 0)
            keep.total_opened = int(keep.total_opened or 0) + int(dup.total_opened or 0)
            db.session.delete(dup)
            fixed["steps_removed"] += 1

    if fixed["templates_removed"] or fixed["steps_removed"]:
        db.session.flush()
        _renumber_steps()
        db.session.commit()
    return fixed


def sync_email_sequences(
    force: bool = False,
    newsletter_in_funnel: bool = True,
    content_dir: str = CONTENT_DIR,
) -> dict:
    """
    Crea/actualiza las plantillas y los días del embudo a partir de los .md.
    - Sin `force`: solo actúa la primera vez (si ya se importó, no toca nada).
    - Con `force`: vuelve a generar todo desde los .md (pisa lo editado en el panel
      en esos correos; los días añadidos a mano en otras fechas no se tocan).
    Las newsletters siempre se guardan en la biblioteca; con `newsletter_in_funnel`
    además se colocan en el embudo.
    """
    summary = {"status": "skipped", "templates": 0, "steps_created": 0,
               "steps_updated": 0, "leads_scheduled": 0}

    if not os.path.isfile(os.path.join(content_dir, LEADS_FILE)):
        summary["status"] = "no_files"
        return summary

    with _ImportLock() as locked:
        if not locked:
            return summary
        try:
            repaired = repair_duplicates()
            if repaired["templates_removed"] or repaired["steps_removed"]:
                summary["repaired"] = repaired
            if not force and MarketingTemplate.query.filter_by(original_filename=_IMPORT_MARKER).first():
                return summary
            return _do_import(summary, newsletter_in_funnel, content_dir)
        except Exception:
            db.session.rollback()
            raise


def _do_import(summary: dict, newsletter_in_funnel: bool, content_dir: str) -> dict:
    from app.marketing_service import enqueue_step_for_leads_in_progress

    emails = load_all_emails(content_dir, include_newsletter=True)
    new_steps: list[MarketingAutomationStep] = []

    for email in emails:
        html_body = build_email_html(email)

        tpl = MarketingTemplate.query.filter_by(original_filename=email.filename).first()
        if not tpl:
            tpl = MarketingTemplate(original_filename=email.filename)
            db.session.add(tpl)
        tpl.name = email.template_name
        tpl.subject = email.subject
        tpl.preheader = email.preheader
        tpl.category = "automation"
        tpl.html_content = html_body
        db.session.flush()
        summary["templates"] += 1

        if email.kind == "newsletter" and not newsletter_in_funnel:
            continue

        delay_hours = email.funnel_day * 24
        step = MarketingAutomationStep.query.filter_by(delay_hours=delay_hours).first()
        if step:
            summary["steps_updated"] += 1
        else:
            step = MarketingAutomationStep(
                delay_hours=delay_hours, step_order=0, is_active=True, is_default=False
            )
            db.session.add(step)
            new_steps.append(step)
            summary["steps_created"] += 1
        step.title = email.step_title
        step.subject = email.subject
        step.preheader = email.preheader
        step.template_id = tpl.id
        step.original_filename = email.filename
        step.html_content = html_body

    _renumber_steps()
    db.session.commit()

    # Los días nuevos también llegan a quien ya está dentro de la secuencia
    for step in new_steps:
        summary["leads_scheduled"] += enqueue_step_for_leads_in_progress(step)

    summary["status"] = "imported"
    return summary


def auto_import_on_startup() -> None:
    """Llamado al arrancar el servidor. Se puede desactivar con EMAIL_SEQUENCES_AUTO_IMPORT=false."""
    if os.getenv("EMAIL_SEQUENCES_AUTO_IMPORT", "true").lower() in ("false", "0", "no"):
        return
    in_funnel = os.getenv("EMAIL_NEWSLETTER_IN_FUNNEL", "true").lower() not in ("false", "0", "no")
    try:
        result = sync_email_sequences(force=False, newsletter_in_funnel=in_funnel)
        if result.get("repaired"):
            print(f"[EMAILS] Duplicados corregidos: {result['repaired']}")
        if result["status"] == "imported":
            print(
                f"[EMAILS] Secuencias importadas: {result['templates']} plantillas, "
                f"{result['steps_created']} días nuevos, {result['steps_updated']} días actualizados, "
                f"{result['leads_scheduled']} envíos programados a leads en curso."
            )
    except Exception as exc:
        print(f"[AVISO EMAILS] No se pudieron importar las secuencias: {exc}")
