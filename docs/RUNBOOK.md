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
