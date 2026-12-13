"""`python -m bot probe`: prueba las fuentes gratuitas (y las pagas si hay clave) contra los datos de hoy."""

from __future__ import annotations

from typing import Any

import httpx

from .clock import Clock
from .config import Settings


def _line(ok: bool, text: str) -> str:
    return f"{'OK ' if ok else 'XX '} {text}"


def run_probe(settings: Settings) -> list[str]:
    clock = Clock(settings.timezone)
    today = clock.today_local()
    out = [f"Prueba de fuentes — {today.isoformat()} (hora PY)"]

    from .sources.espn import ESPN
    espn = ESPN(settings.leagues)
    out.append("\n[ESPN gratis] partidos por liga (hoy y próximos 7 días · tabla):")
    from datetime import timedelta
    for slug, lid in espn.map.items():
        name = next((lg["name"] for lg in settings.leagues if int(lg["id"]) == lid), slug)
        try:
            today_n = len(espn.fixtures_by_date_slug(slug, today))
            week = [f for d in range(1, 8) for f in espn.fixtures_by_date_slug(slug, today + timedelta(days=d))]
            past = [f for d in range(1, 15) for f in espn.fixtures_by_date_slug(slug, today - timedelta(days=d))]
            last = max((f["fixture"]["date"][:10] for f in past if f["goals"]["home"] is not None), default="-")
            nxt = min((f["fixture"]["date"][:10] for f in week), default="-")
            table = espn.standings(lid, None)
            rows = sum(len(g) for t in table for g in t["league"]["standings"])
            out.append(_line(True, f"{name}: {today_n} hoy · próximos 7 días: {len(week)} (primero {nxt}) · "
                                   f"últimos 14 días: {len(past)} (último resultado {last}) · tabla: {rows} equipos"))
        except Exception as exc:  # noqa: BLE001
            out.append(_line(False, f"{name}: {exc}"))

    from .sources.thesportsdb import TheSportsDB
    tsdb = TheSportsDB(settings.leagues, settings.secret("THESPORTSDB_KEY") or "123")
    out.append("\n[TheSportsDB] verificación de IDs de liga (nombre que devuelve la API):")
    import time as _t
    for lg in settings.leagues:
        if not lg.get("tsdb_id"):
            continue
        try:
            r = httpx.get(f"https://www.thesportsdb.com/api/v1/json/{settings.secret('THESPORTSDB_KEY') or '123'}"
                          f"/lookupleague.php", params={"id": lg["tsdb_id"]}, timeout=20)
            got = ((r.json() or {}).get("leagues") or [{}])[0] if r.status_code == 200 else {}
            out.append(_line(bool(got), f"{lg['name']} ({lg['tsdb_id']}) → {got.get('strLeague', 'HTTP ' + str(r.status_code))}"
                                        f" · {got.get('strCountry', '')}"))
        except Exception as exc:  # noqa: BLE001
            out.append(_line(False, f"{lg['name']}: {type(exc).__name__}"))
        _t.sleep(2.5)

    out.append("\n[TheSportsDB gratis] partidos de hoy por liga:")
    import time
    for lg in settings.leagues:
        if not lg.get("tsdb_id"):
            continue
        time.sleep(7)   # 3 pedidos por liga; el plan gratis permite 30 por minuto
        try:
            ev = tsdb._get("eventsday.php", {"d": today.isoformat(), "l": lg["tsdb_id"]}).get("events") or []
            past = tsdb._get("eventspastleague.php", {"id": lg["tsdb_id"]}).get("events") or []
            last = max((e.get("dateEvent") or "" for e in past), default="-")
            nxt_ev = tsdb._get("eventsnextleague.php", {"id": lg["tsdb_id"]}).get("events") or []
            nxt = min((e.get("dateEvent") or "9999" for e in nxt_ev), default="-")
            with_score = sum(1 for e in past if e.get("intHomeScore") not in (None, ""))
            out.append(_line(True, f"{lg['name']}: {len(ev)} hoy · último resultado: {last} "
                                   f"({with_score}/{len(past)} con marcador) · próximo cargado: {nxt}"))
        except Exception as exc:  # noqa: BLE001
            out.append(_line(False, f"{lg['name']}: {exc}"))

    if settings.secret("API_FOOTBALL_KEY"):
        from .sources.apifootball import ApiFootball
        api = ApiFootball(settings.secret("API_FOOTBALL_KEY"), str(settings.get("apifootball", "base_url")))
        try:
            status: Any = api.get("status", {})
            fx = api.fixtures_by_date(today, settings.timezone)
            ids = {int(lg["id"]) for lg in settings.leagues}
            mine = [f for f in fx if int((f.get("league") or {}).get("id", 0)) in ids]
            out.append("\n[API-Football]")
            out.append(_line(True, f"cuenta: {status}"[:200]))
            out.append(_line(bool(fx), f"hoy: {len(fx)} partidos en total, {len(mine)} de tus ligas "
                                       f"(si da 0 con el plan Free, probablemente no incluye la temporada actual)"))
            for season in (2026, 2027):
                try:
                    last = api.get("fixtures", {"league": 250, "season": season, "last": 3})
                    nxt = api.get("fixtures", {"league": 250, "season": season, "next": 3})
                    out.append(_line(bool(last or nxt), f"Paraguay temporada {season}: últimos {len(last or [])} · "
                                                        f"próximos {len(nxt or [])}"))
                except Exception as exc:  # noqa: BLE001
                    out.append(_line(False, f"Paraguay temporada {season}: {exc}"[:200]))
        except Exception as exc:  # noqa: BLE001
            out.append(_line(False, f"API-Football: {exc}"))

    tg = settings.secret("TELEGRAM_BOT_TOKEN")
    if tg:
        out.append("\n[Telegram]")
        try:
            base = f"https://api.telegram.org/bot{tg}"
            me = httpx.get(f"{base}/getMe", timeout=15).json().get("result", {})
            out.append(_line(bool(me), f"bot: @{me.get('username', '?')}"))
            wh = httpx.get(f"{base}/getWebhookInfo", timeout=15).json().get("result", {})
            from urllib.parse import urlparse
            host = urlparse(str(wh.get("url") or "")).hostname
            out.append(_line(not host, f"webhook: {'configurado en ' + host if host else 'ninguno (bien para el polling)'}"))
            if wh.get("last_error_message"):
                out.append(_line(False, f"último error del webhook: {str(wh['last_error_message'])[:120]}"))
            # sin offset: no confirma nada, solo mira cuántos eventos están esperando
            ups = httpx.get(f"{base}/getUpdates", params={"timeout": 0}, timeout=15)
            body = ups.json()
            res = body.get("result", []) if ups.status_code == 200 else []
            kinds = sorted({k for u in res for k in u if k != "update_id"})
            out.append(_line(ups.status_code == 200, f"getUpdates HTTP {ups.status_code}: {len(res)} en espera {kinds}"
                                                     + ("" if ups.status_code == 200 else f" · {body.get('description', '')}")))
        except Exception as exc:  # noqa: BLE001
            out.append(_line(False, f"Telegram: {type(exc).__name__}"))

    out.append("\n[Feeds RSS]")
    client = httpx.Client(timeout=10, follow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 (compatible; football-news-bot/1.0)"})
    for f in settings.feeds:
        try:
            r = client.get(f["url"])
            out.append(_line(r.status_code == 200 and b"<item" in r.content, f"{f['name']}: HTTP {r.status_code}"))
        except httpx.HTTPError as exc:
            out.append(_line(False, f"{f['name']}: {type(exc).__name__}"))

    out.append(f"\n[IA] proveedor: {settings.llm_provider}")
    if settings.llm_provider == "gemini" and settings.secret("GEMINI_API_KEY"):
        model = settings.get("ai", "model_gemini", "gemini-3.8-flash")
        r = client.get(f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
                       headers={"x-goog-api-key": settings.secret("GEMINI_API_KEY")})
        out.append(_line(r.status_code == 200, f"Gemini {model}: HTTP {r.status_code}"))
    return out
