"""
Vuelve a cargar los correos de `contenido_emails/*.md` en la base de datos.

Al arrancar el servidor se cargan solos la primera vez. Usa este script cuando
cambies el texto de algún .md y quieras que el embudo use la versión nueva:

    python import_email_sequences.py --force

Opciones:
    --force             Regenera todo aunque ya estuviera cargado (pisa lo
                        editado en el panel en esos correos).
    --sin-newsletter    Las 24 newsletters solo van a la biblioteca de
                        plantillas, no al embudo.
    --vista-previa DIR  No toca la base de datos: guarda los HTML en DIR
                        para revisarlos en el navegador.
"""

import argparse
import os
import sys

os.environ.setdefault("EMAIL_SEQUENCES_AUTO_IMPORT", "false")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--sin-newsletter", action="store_true")
    parser.add_argument("--vista-previa", metavar="DIR")
    args = parser.parse_args()

    from app.email_sequences_import import build_email_html, load_all_emails

    if args.vista_previa:
        os.makedirs(args.vista_previa, exist_ok=True)
        emails = load_all_emails()
        for e in emails:
            with open(os.path.join(args.vista_previa, e.filename), "w", encoding="utf-8") as f:
                f.write(build_email_html(e))
        print(f"{len(emails)} correos guardados en {args.vista_previa}")
        for e in emails:
            print(f"  Día {e.funnel_day:>3} · {e.filename} · {e.subject}")
        return 0

    from app import create_app
    from app.email_sequences_import import sync_email_sequences

    app = create_app()
    with app.app_context():
        result = sync_email_sequences(
            force=args.force, newsletter_in_funnel=not args.sin_newsletter
        )
    if result["status"] == "skipped":
        print("Ya estaban cargados. Usa --force para regenerarlos desde los .md.")
    elif result["status"] == "no_files":
        print("No se encuentran los .md en contenido_emails/.")
        return 1
    else:
        print(
            f"Listo: {result['templates']} plantillas, {result['steps_created']} días nuevos, "
            f"{result['steps_updated']} días actualizados, "
            f"{result['leads_scheduled']} envíos programados a leads en curso."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
