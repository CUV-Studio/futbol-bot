# Runbook

| Situación | Qué hacer |
|---|---|
| 🚨 Token inválido o vencido | Graph API Explorer → token corto nuevo → secreto `META_SHORT_TOKEN` → Actions → **meta-setup** → actualizar `META_ACCESS_TOKEN` con lo que llega por Telegram (README 3b). El bot reintenta solo en el próximo run. |
| 🚨 Falta un permiso | Regenerar el token marcando el permiso que indica el aviso. |
| Workflow desactivado | Actions → bot → *Enable workflow*. Revisar que `keepalive.yml` esté activo. |
| Sin datos de partidos | `python -m bot probe`. Si TheSportsDB no trae tu liga, cambiar `SPORTS_PROVIDER=apifootball` (y crear `API_FOOTBALL_KEY`). |
| Cuota de API-Football agotada | Con menos de 15 pedidos restantes el bot solo hace resultados importantes. Esperar al día siguiente o pasar a Pro. |
| Post duplicado o con error | Borrarlo a mano en IG/FB. Si hay que evitar que se reintente, agregar una línea a `published.jsonl` en la rama `bot-state` con su `dedupe_key`. |
| Pausar todo ya | Variable `PAUSED=true` (no hace falta tocar código). |
| Cambiar ligas o feeds | Editar `config/leagues.yaml` / `config/feeds.yaml` y hacer commit en `main`. |
| Imágenes que Meta no acepta | Pasar a `MEDIA_HOST=cloudinary` y crear `CLOUDINARY_URL`. |
| Rotar Cloudinary | Generar una API key nueva en Cloudinary y actualizar `CLOUDINARY_URL`. |
| Estado corrupto | El bot restaura solo la versión anterior desde git y avisa. Si no puede, revisar `state.json` en la rama `bot-state`. |
| Invitaciones de collab pendientes | Que @lacuadrapy acepte desde Instagram. Si nunca llegan, revisar que la cuenta permita colaboraciones. |


## Modo aprobación (`PUBLISH_MODE=approval`, el modo por defecto)

**Cómo funciona.** El bot corre cada 15 minutos:
1. Arma la pieza (texto e imágenes) y te la manda a Telegram: primero el carrusel y después el caption, con los
   botones **✅ Aprobar** y **❌ Rechazar**. Cada pieza llega una sola vez.
2. En la corrida siguiente lee qué tocaste. GitHub no puede recibir avisos de Telegram en el momento, así que el bot
   los consulta con `getUpdates`. Por eso, desde que aprobás hasta que se publica pasan hasta 15 minutos.
3. Lo aprobado se publica en IG y FB. Lo rechazado se descarta. Lo que no respondés vence a las 12 h, o antes si la
   pieza caduca (una noticia de último momento dura 3 h). Lo vencido no se publica.

**Límites:** hay como máximo 4 piezas esperando respuesta a la vez, y mientras tanto no se generan más. También hay
un máximo de 14 pedidos por día. Se cambian en `config/settings.yaml` → `approval`.

**Seguridad:** solo cuentan los botones tocados desde `TELEGRAM_CHAT_ID`. El último update leído se guarda en
`bot-state` (`tg_update_offset`), así que ningún botón se procesa dos veces.

**DRY_RUN:** las piezas llegan con botones "de práctica". Tocarlos no publica nada y el bot te contesta
"simulación".

**Pasar a automático:** cambiá la variable `PUBLISH_MODE` a `auto`.

**Problemas frecuentes:**
- Toqué ✅ y no se publicó: esperá la próxima corrida (≈15 min). Fuera de horario (02:00–07:00) o con el cooldown
  activo, sale después.
- Nunca reacciona a los botones: verificá que el bot de Telegram no tenga un webhook configurado. Con webhook,
  `getUpdates` no funciona. Abrí `https://api.telegram.org/bot<TOKEN>/deleteWebhook` una vez.

## Aprobación mixta (prendida solo para resultados desde el 15-dic-2026)
Los resultados de partido se publican sin pedir ✅ cuando aprobaste al menos 8 de las últimas 10 y ninguna de las
últimas 5 se rechazó por el texto (máx. 8 por día). Datos, historias, noticias, jornadas, relatos y pedidos siempre
piden ✅. Cada publicación automática llega a Telegram con su código: `❌ #código` (o "no" respondiendo) la marca como
rechazada y pausa el automático. Apagar del todo: variable `APROBACION_MIXTA=false`.
Comandos: "pausa auto", "reanudar auto", "estado auto". Ajustes en `config/settings.yaml → aprobacion_mixta`.
