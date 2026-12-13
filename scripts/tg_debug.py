"""Diagnóstico: escucha hasta 10 minutos los eventos que Telegram le entrega al bot (sin confirmarlos ni mostrar contenido)."""
import os
import time

import httpx

tok = os.environ["TELEGRAM_BOT_TOKEN"]
base = f"https://api.telegram.org/bot{tok}"
me = httpx.get(f"{base}/getMe", timeout=20).json().get("result", {})
wh = httpx.get(f"{base}/getWebhookInfo", timeout=20).json().get("result", {})
print(f"bot @{me.get('username')} · webhook: {'sí' if wh.get('url') else 'no'} · pendientes: {wh.get('pending_update_count')}",
      flush=True)
end = time.time() + float(os.environ.get("LISTEN_SECONDS", "600"))
seen: set[int] = set()
while time.time() < end:
    r = httpx.get(f"{base}/getUpdates", params={"timeout": 50, "allowed_updates": '["message","callback_query"]'},
                  timeout=70)
    body = r.json()
    for u in body.get("result", []) if body.get("ok") else []:
        if u["update_id"] in seen:
            continue
        seen.add(u["update_id"])
        kind = [k for k in u if k != "update_id"][0]
        extra = ""
        if kind == "callback_query":
            extra = f" data={str(u[kind].get('data', ''))[:3]}… chat={u[kind].get('message', {}).get('chat', {}).get('type')}"
        print(f"{time.strftime('%H:%M:%S')} evento {kind}{extra}", flush=True)
    if not body.get("ok"):
        print("error:", body.get("description"), flush=True)
        time.sleep(5)
print(f"fin: {len(seen)} eventos", flush=True)
