"""CLI: python -m bot run | dry-run | task <nombre> | check | probe | maintenance | check-workflows | demo |
weekly-report."""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import sys
from pathlib import Path

from .config import ConfigError, load_settings
from .logging_setup import setup_logging

log = logging.getLogger("bot")


def _guardar_estado_al_cancelar() -> None:
    """Si Actions cancela el job (timeout o relevo) llega SIGTERM/SIGINT: se lo convierte en excepción para que
    el `finally` de app.run guarde el estado y no se pierdan piezas ya enviadas a Telegram."""
    import signal

    def _stop(signum: int, _frame: object) -> None:
        raise KeyboardInterrupt(f"señal {signum}")

    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(ValueError, OSError):   # fuera del hilo principal
            signal.signal(sig, _stop)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="bot", description="Bot de fútbol para Instagram y Facebook")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="ejecución normal (la que llama el cron)")
    r.add_argument("--resume-only", action="store_true", help="solo avanza jobs pendientes (fase pesada)")
    sub.add_parser("dry-run", help="igual que run pero forzando DRY_RUN=true")
    t = sub.add_parser("task", help="fuerza una tarea: previa:<id> | post:<id> | historia | agenda")
    t.add_argument("name")
    sub.add_parser("check", help="valida configuración y secretos sin publicar")
    sub.add_parser("maintenance", help="token, limpieza de Cloudinary, poda del estado, collabs")
    sub.add_parser("check-workflows", help="verifica que bot.yml esté activo (keepalive)")
    wr = sub.add_parser("weekly-report", help="manda ya el reporte semanal de métricas por Telegram")
    wr.add_argument("--sample", action="store_true", help="reporte de muestra con datos inventados")
    sub.add_parser("fotos-cobertura", help="mide cuántas piezas recientes habrían ganado foto legal")
    sub.add_parser("probe", help="prueba las fuentes gratuitas/pagas con los partidos de hoy")
    sub.add_parser("meta-setup", help="token corto -> token de Página + FB_PAGE_ID/IG_USER_ID (solo por Telegram)")
    tc = sub.add_parser("token-check", help="verifica el token de Meta y avisa por Telegram")
    tc.add_argument("--quiet", action="store_true", help="no avisar por Telegram si está todo bien")
    d = sub.add_parser("demo", help="simulación completa offline con datos falsos (genera JPEG)")
    d.add_argument("--out", default="out/demo")
    d.add_argument("--ai", action="store_true", help="usar Claude de verdad si hay ANTHROPIC_API_KEY")
    d.add_argument("--telegram", action="store_true", help="mandar las vistas previas a Telegram (datos de demo)")
    args = p.parse_args(argv)
    _guardar_estado_al_cancelar()

    if args.cmd in ("meta-setup", "token-check"):
        # No cargan la configuración del bot: solo usan variables de entorno.
        from .config import SECRET_NAMES
        from .meta_setup import run_meta_setup, run_token_check
        setup_logging([v for n in [*SECRET_NAMES, "META_APP_ID", "TELEGRAM_CHAT_ID"]
                       if len(v := os.environ.get(n, "")) >= 6])
        if args.cmd == "meta-setup":
            return run_meta_setup()
        return run_token_check(report_ok=not args.quiet)

    try:
        if args.cmd == "dry-run":
            os.environ["DRY_RUN"] = "true"
        if args.cmd == "task":
            os.environ["FORCE_TASK"] = args.name
        settings = load_settings()
    except ConfigError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        return 2

    from . import app

    if args.cmd in ("run", "dry-run", "task"):
        return app.run(settings, resume_only=getattr(args, "resume_only", False))

    setup_logging(settings.secret_values())
    if args.cmd == "check":
        missing = settings.missing_secrets()
        print(f"DRY_RUN={settings.dry_run} PAUSED={settings.paused} TARGETS={sorted(settings.publish_targets)}")
        print(f"Ligas: {len(settings.leagues)} · Feeds: {len(settings.feeds)} · Historias: {len(settings.historias)}")
        print(f"Collaborators: {settings.collaborators or '-'} en {sorted(settings.collab_pillars)}")
        if missing:
            print("FALTAN secretos: " + ", ".join(missing))
            return 1
        print("Configuración OK")
        return 0
    if args.cmd == "maintenance":
        from .maintenance import run_maintenance
        ctx = app.build_context(settings)
        app.wire_clients(ctx)
        run_maintenance(ctx)
        ctx.store.checkpoint(ctx.state, "maintenance")
        return 0
    if args.cmd == "check-workflows":
        from .maintenance import check_workflows
        ctx = app.build_context(settings)
        check_workflows(ctx, os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", ""))
        ctx.store.checkpoint(ctx.state, "keepalive")
        return 0
    if args.cmd == "weekly-report":
        from .insights import sample_report, weekly_report
        ctx = app.build_context(settings)
        text = sample_report(ctx.now) if args.sample else weekly_report(ctx, save=False)
        print(text)
        ctx.notifier.send("INFO", text)
        return 0
    if args.cmd == "fotos-cobertura":
        from .cobertura_fotos import run as run_cobertura
        print("\n".join(run_cobertura(app.build_context(settings))))
        return 0
    if args.cmd == "probe":
        from .probe import run_probe
        print("\n".join(run_probe(settings)))
        return 0
    if args.cmd == "demo":
        from .demo_run import run_demo
        return run_demo(Path(args.out), use_ai=args.ai, telegram=args.telegram)
    return 1


if __name__ == "__main__":
    sys.exit(main())
