"""Diagnóstico: cuántos eventos tiene Telegram en espera para el bot (sin confirmar nada ni mostrar contenido)."""
import os

import httpx

tok = os.environ["TELEGRAM_BOT_TOKEN"]
base = f"https://api.telegram.org/bot{tok}"
for label, params in (("todos", {"timeout": 0}),
                      ("todos los tipos", {"timeout": 0, "allowed_updates": '["message","callback_query","channel_post"]'})):
    r = httpx.get(f"{base}/getUpdates", params=params, timeout=20)
    body = r.json()
    res = body.get("result", []) if body.get("ok") else []
    kinds = [k for u in res for k in u if k != "update_id"]
    print(f"{label}: HTTP {r.status_code} ok={body.get('ok')} eventos={len(res)} tipos={sorted(set(kinds))} "
          f"desc={body.get('description', '')}")
chat = os.environ.get("TELEGRAM_CHAT_ID", "")
print("tipo de chat configurado:", "canal/grupo" if chat.startswith("-") else "privado")
