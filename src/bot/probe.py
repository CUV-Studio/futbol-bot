"""`python -m bot probe`: prueba las fuentes gratuitas (y las pagas si hay clave) contra los datos de hoy."""

from __future__ import annotations

from typing import Any

import httpx

from .clock import Clock
from .config import Settings, load_yaml


def _line(ok: bool, text: str) -> str:
    return f"{'OK ' if ok else 'XX '} {text}"


def probe_apifootball(settings: Settings, today: Any) -> list[str]:
    """Qué cubre la cuenta de API-Football (plan, temporada actual, eventos, asistencias, escudos, fotos).

    Gasta ~8 consultas de las 100 diarias. Nunca imprime la clave ni los datos personales de la cuenta.
    """
    base = str(settings.get("apifootball", "base_url"))
    key = settings.secret("API_FOOTBALL_KEY")
    client = httpx.Client(timeout=20, headers={"x-apisports-key": key})
    out = ["\n[API-Football]"]

    def call(path: str, params: dict[str, Any]) -> tuple[list[Any], str, str]:
        r = client.get(f"{base}/{path}", params=params)
        rem = r.headers.get("x-ratelimit-requests-remaining", "?")
        if r.status_code != 200:
            return [], f"HTTP {r.status_code}", rem
        body = r.json()
        err = body.get("errors")
        resp = body.get("response")
        return (resp if isinstance(resp, list) else [resp] if resp else []), (str(err)[:220] if err else ""), rem

    try:
        st, err, _ = call("status", {})
        acc = st[0] if st else {}
        sub, req = acc.get("subscription") or {}, acc.get("requests") or {}
        out.append(_line(bool(acc) and not err, f"plan: {sub.get('plan', '?')} · activo: {sub.get('active', '?')} · "
                                                f"usadas hoy: {req.get('current', '?')}/{req.get('limit_day', '?')} {err}"))
        fx, err, rem = call("fixtures", {"date": today.isoformat(), "timezone": settings.timezone})
        ids = {int(lg["id"]) for lg in settings.leagues}
        mine = [f for f in fx if int((f.get("league") or {}).get("id", 0)) in ids]
        out.append(_line(bool(fx), f"partidos de hoy: {len(fx)} en total, {len(mine)} de tus ligas {err}"))
        for league, season in ((39, 2026), (39, 2025), (250, 2026)):
            got, err, rem = call("fixtures", {"league": league, "season": season, "last": 2})
            out.append(_line(bool(got), f"liga {league} temporada {season}: {len(got)} resultados {err}"))
        # Un partido terminado de hoy (o de la temporada que sí responde) para ver el detalle.
        done = [f for f in (mine or fx) if (f.get("fixture") or {}).get("status", {}).get("short") in ("FT", "AET", "PEN")]
        if not done:
            got, _, _ = call("fixtures", {"league": 39, "season": 2024, "last": 1})
            done = got
        if done:
            fid = int(done[0]["fixture"]["id"])
            det, err, rem = call("fixtures", {"id": fid})
            d = det[0] if det else {}
            evs = d.get("events") or []
            goals = [e for e in evs if e.get("type") == "Goal"]
            assists = [e for e in goals if (e.get("assist") or {}).get("name")]
            cards = [e for e in evs if e.get("type") == "Card"]
            teams = d.get("teams") or {}
            name = f"{(teams.get('home') or {}).get('name')} - {(teams.get('away') or {}).get('name')}"
            out.append(_line(bool(d), f"detalle {name} ({(d.get('fixture') or {}).get('date', '')[:10]}): "
                                      f"{len(goals)} goles, {len(assists)} con asistencia, {len(cards)} tarjetas, "
                                      f"estadísticas: {len(d.get('statistics') or [])} equipos, "
                                      f"alineaciones: {len(d.get('lineups') or [])} {err}"))
            logo = str((teams.get("home") or {}).get("logo") or "")
            out.append(_line(bool(logo), f"escudo: {'sí, ' + logo.split('/')[2] if logo else 'no'}"))
            pl, err, rem = call("fixtures/players", {"fixture": fid})
            players = [p for t in pl for p in (t.get("players") or [])]
            photos = [p for p in players if (p.get("player") or {}).get("photo")]
            rated = [p for p in players if ((p.get("statistics") or [{}])[0].get("games") or {}).get("rating")]
            out.append(_line(bool(players), f"jugadores del partido: {len(players)}, con foto: {len(photos)}, "
                                            f"con minutos/nota: {len(rated)} {err}"))
        out.append(_line(True, f"consultas que quedan hoy: {rem}"))
    except Exception as exc:  # noqa: BLE001
        out.append(_line(False, f"API-Football: {type(exc).__name__}"))
    return out


def run_probe(settings: Settings) -> list[str]:
    clock = Clock(settings.timezone)
    today = clock.today_local()
    out = [f"Prueba de fuentes — {today.isoformat()} (hora PY)"]

    # ESPN: responde 403 desde GitHub Actions (13-dic-2026), no se prueba.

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
        time.sleep(0)   # 3 pedidos por liga; el plan gratis permite 30 por minuto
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
        out += probe_apifootball(settings, today)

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
    # también los desactivados: así se prueban candidatos antes de activarlos
    for f in load_yaml("feeds.yaml").get("feeds", []):
        try:
            r = client.get(f["url"])
            ok = r.status_code == 200 and (b"<item" in r.content or b"<entry" in r.content)
            extra = "" if ok else f" · {r.headers.get('content-type', '?')[:40]} · {str(r.url)[:90]}"
            out.append(_line(ok, f"{f['name']}{'' if f.get('enabled', True) else ' (off)'}: HTTP {r.status_code}{extra}"))
        except httpx.HTTPError as exc:
            out.append(_line(False, f"{f['name']}: {type(exc).__name__}"))

    out.append(f"\n[IA] proveedor: {settings.llm_provider}")
    if settings.llm_provider == "gemini" and settings.secret("GEMINI_API_KEY"):
        model = settings.get("ai", "model_gemini", "gemini-3.8-flash")
        r = client.get(f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
                       headers={"x-goog-api-key": settings.secret("GEMINI_API_KEY")})
        out.append(_line(r.status_code == 200, f"Gemini {model}: HTTP {r.status_code}"))
    return out
