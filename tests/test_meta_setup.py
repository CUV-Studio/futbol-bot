"""meta-setup y token-check: sin red real, sin filtrar valores sensibles a los logs."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import respx

from bot.meta_setup import run_meta_setup, run_token_check

G = "https://graph.facebook.com/v24.0"
TG = "https://api.telegram.org/botTG_TOKEN_123/sendMessage"
NOW = datetime(2026, 12, 13, 12, tzinfo=UTC)
ENV = {
    "GITHUB_ACTIONS": "true",
    "META_APP_ID": "111222333",
    "META_APP_SECRET": "app_secret_xyz",
    "META_SHORT_TOKEN": "SHORT_tok_abc",
    "META_PAGE_NAME": "Cancha Sur",
    "TELEGRAM_BOT_TOKEN": "TG_TOKEN_123",
    "TELEGRAM_CHAT_ID": "987654",
}
SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "instagram_basic",
          "instagram_content_publish", "business_management"]


def _mock_graph(pages: list[dict[str, object]]) -> None:
    respx.get(f"{G}/oauth/access_token").mock(return_value=httpx.Response(200, json={
        "access_token": "LONG_user_tok", "token_type": "bearer", "expires_in": 5183944}))
    respx.get(f"{G}/me/accounts").mock(return_value=httpx.Response(200, json={"data": pages}))
    respx.get(f"{G}/debug_token").mock(return_value=httpx.Response(200, json={"data": {
        "is_valid": True, "type": "PAGE", "expires_at": 0,
        "data_access_expires_at": int((NOW + timedelta(days=90)).timestamp()), "scopes": SCOPES}}))


@respx.mock
def test_meta_setup_envia_valores_solo_por_telegram_y_enmascara() -> None:
    _mock_graph([
        {"id": "555", "name": "Otra Página", "access_token": "PAGE_other"},
        {"id": "777", "name": "Cancha  SUR", "access_token": "PAGE_tok_secret",
         "instagram_business_account": {"id": "1784000", "username": "canchasur"}},
    ])
    tg = respx.post(TG).mock(return_value=httpx.Response(200, json={"ok": True}))
    out: list[str] = []
    rc = run_meta_setup(dict(ENV), http=httpx.Client(), emit=out.append, now=NOW)
    assert rc == 0
    body = json.loads(tg.calls.last.request.content)
    assert body["chat_id"] == "987654"
    assert "FB_PAGE_ID = 777" in body["text"]
    assert "IG_USER_ID = 1784000 (@canchasur)" in body["text"]
    assert "PAGE_tok_secret" in body["text"]
    assert "vence: nunca" in body["text"]
    masked = {line.removeprefix("::add-mask::") for line in out if line.startswith("::add-mask::")}
    assert {"LONG_user_tok", "PAGE_tok_secret", "app_secret_xyz", "SHORT_tok_abc", "777", "1784000"} <= masked
    visible = "\n".join(line for line in out if not line.startswith("::add-mask::"))
    for secret in ("LONG_user_tok", "PAGE_tok_secret", "app_secret_xyz", "SHORT_tok_abc", "777", "1784000"):
        assert secret not in visible
    assert visible.startswith("OK")


@respx.mock
def test_meta_setup_pagina_no_encontrada_avisa_sin_tokens() -> None:
    _mock_graph([{"id": "555", "name": "Otra Página", "access_token": "PAGE_other"}])
    tg = respx.post(TG).mock(return_value=httpx.Response(200, json={"ok": True}))
    out: list[str] = []
    assert run_meta_setup(dict(ENV), http=httpx.Client(), emit=out.append, now=NOW) == 1
    text = json.loads(tg.calls.last.request.content)["text"]
    assert "Cancha Sur" in text and "Otra Página" in text and "PAGE_other" not in text


def test_meta_setup_sin_telegram_no_hace_nada() -> None:
    env = {k: v for k, v in ENV.items() if not k.startswith("TELEGRAM")}
    out: list[str] = []
    assert run_meta_setup(env, http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
                          emit=out.append) == 1


@respx.mock
def test_token_check_avisa_si_el_acceso_a_datos_vence_pronto() -> None:
    respx.get(f"{G}/debug_token").mock(return_value=httpx.Response(200, json={"data": {
        "is_valid": True, "type": "PAGE", "expires_at": 0,
        "data_access_expires_at": int((NOW + timedelta(days=5)).timestamp()), "scopes": SCOPES}}))
    tg = respx.post(TG).mock(return_value=httpx.Response(200, json={"ok": True}))
    env = {"META_ACCESS_TOKEN": "PAGE_tok_secret", "TELEGRAM_BOT_TOKEN": "TG_TOKEN_123", "TELEGRAM_CHAT_ID": "987654",
           "META_APP_ID": "111222333", "META_APP_SECRET": "app_secret_xyz", "PUBLISH_TARGETS": ""}
    out: list[str] = []
    assert run_token_check(env, http=httpx.Client(), emit=out.append, now=NOW) == 1
    text = json.loads(tg.calls.last.request.content)["text"]
    assert "acceso a datos vence en 5 días" in text and "meta-setup" in text
    assert "PAGE_tok_secret" not in text
    assert respx.calls[0].request.url.params["access_token"] == "111222333|app_secret_xyz"


@respx.mock
def test_token_check_invalido_y_ok() -> None:
    route = respx.get(f"{G}/debug_token")
    route.mock(return_value=httpx.Response(200, json={"data": {"is_valid": False, "scopes": []}}))
    tg = respx.post(TG).mock(return_value=httpx.Response(200, json={"ok": True}))
    env = {"META_ACCESS_TOKEN": "PAGE_tok_secret", "TELEGRAM_BOT_TOKEN": "TG_TOKEN_123", "TELEGRAM_CHAT_ID": "987654",
           "FB_PAGE_ID": "777", "IG_USER_ID": "1784000"}
    respx.get(f"{G}/777").mock(return_value=httpx.Response(200, json={
        "name": "Cancha Sur", "instagram_business_account": {"id": "1784000"}}))
    respx.get(f"{G}/1784000").mock(return_value=httpx.Response(200, json={"username": "cancha.sur"}))
    respx.get(f"{G}/1784000/content_publishing_limit").mock(return_value=httpx.Response(200, json={
        "data": [{"quota_usage": 0, "config": {"quota_total": 100}}]}))
    out: list[str] = []
    assert run_token_check(env, http=httpx.Client(), emit=lambda _: None, now=NOW) == 1
    assert "NO es válido" in json.loads(tg.calls.last.request.content)["text"]
    route.mock(return_value=httpx.Response(200, json={"data": {
        "is_valid": True, "type": "PAGE", "expires_at": 0, "scopes": SCOPES}}))
    assert run_token_check(env, http=httpx.Client(), emit=out.append, now=NOW) == 0
    assert "Instagram OK: @cancha.sur" in out and "Página OK: Cancha Sur" in out
    assert not any("777" in o or "1784000" in o for o in out)
    assert json.loads(tg.calls.last.request.content)["text"].startswith("✅")
