# Disparador externo gratis (cron-job.org)

El reloj de GitHub (`schedule`) en repos nuevos corre cada 1-2 horas en vez de cada 15 minutos.
Un disparador externo llama a la API de GitHub cada 10 minutos para lanzar `bot.yml`.

1. Token (GitHub → Settings → Developer settings → Fine-grained tokens → Generate new token):
   - Repository access: **Only select repositories** → `CUV-Studio/futbol-bot`.
   - Permissions → Repository → **Actions: Read and write**. Nada más.
   - Expiración: 1 año (anotar la fecha para renovarlo).
2. cron-job.org → Create cronjob:
   - URL: `https://api.github.com/repos/CUV-Studio/futbol-bot/actions/workflows/bot.yml/dispatches`
   - Schedule: cada 10 minutos.
   - Advanced → Request method: **POST**.
   - Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
     `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`.
   - Request body: `{"ref":"main"}`
   - Respuesta esperada: HTTP 204.

Sin `inputs`, el run usa la variable `DRY_RUN` del repo. El token solo puede lanzar workflows de este repo.
Si se filtra, se revoca en GitHub y se crea otro.
