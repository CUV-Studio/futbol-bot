# Bot de fútbol para Instagram y Facebook ⚽🤖

Bot en Python que corre solo en **GitHub Actions** (cada 15 min, aunque tu PC esté apagada): junta partidos,
resultados y noticias, redacta los textos, genera posts y carruseles (HTML → JPEG con Playwright) y los publica
en **Instagram** y en tu **Página de Facebook** con la Graph API de Meta, invitando como colaboradora a
**@lacuadrapy** en Instagram.

> **Modo gratis por defecto.** Datos de TheSportsDB (clave pública), textos con Gemini (plan gratuito) o con
> plantillas sin IA, imágenes alojadas en el propio repo. Todo lo pago (API-Football Pro, Claude, Cloudinary)
> queda listo para activarse cambiando **una variable**, sin tocar código.

## Qué publica

| Pilar | Qué es | Cuándo |
|---|---|---|
| `POST_PARTIDO` | Carrusel de 4: marcador, goles, estadísticas, tabla | 10–35 min después del final |
| `PREVIA` | Imagen Matchday (equipos, hora PY, estadio) | Entre 2 h y 15 min antes del partido |
| `AGENDA` | Cartelera del día si hay más de 3 partidos importantes | A primera hora |
| `JORNADA` | Carrusel con varios resultados de la misma liga | Noches con muchos partidos |
| `NOTICIA` | Última hora desde RSS, filtrada por IA (necesita IA) | Cuando aparece |
| `HISTORIA_DATO` | Historias del banco curado `config/historias.yaml` | 11:00 y 17:00 PY |
| `LEGIONARIOS` ⭐ | “Legionarios del finde”: cómo les fue a los paraguayos en el exterior | Lunes 09:00 PY |

**¿Querés una pieza puntual?** Escribile al bot de Telegram `pedido: tema | dato | dato`, mandale un audio, mandale fotos con pie `foto: equipo | crédito: …` o usá
**Actions → pedido**. Llega para aprobar con ✅/❌ como cualquier otra. Guía para el celular: [docs/PEDIDOS.md](docs/PEDIDOS.md).

Reglas anti-spam: 45 min entre posts, silencio de 02:00 a 07:00 salvo resultados importantes, y **tope diario con
calentamiento de cuenta nueva**: 3 por día las primeras 2 semanas, después 5, y 8 solo en días con partidos
importantes (2 cupos reservados para resultados hasta las 18:00). Todo se ajusta en `config/settings.yaml`.

### Cambios tomados de la estrategia 100k (`estrategia/ESTRATEGIA-100K.md`)
| # | Propuesta | Qué se hizo |
|---|---|---|
| 1 | Pilar `LEGIONARIOS` | ✅ Hecho. Lunes 09:00 PY, carrusel con resultado del club y goles de cada jugador. **Completá `config/legionarios.yaml`** (club actual de cada jugador). Gratis: resultado y goles; minutos y calificación necesitan API-Football. |
| 2 | Tope 3 → 5 → 8 | ✅ Hecho (`planner.cap_ramp`). Cuenta desde el primer post real o desde la variable `LAUNCH_DATE` (AAAA-MM-DD). |
| 3 | 3 variantes de plantilla por pilar | ✅ Hecho: 3 temas de color y fondo (`render.themes`), se elige uno por pieza de forma estable. |
| 4 | CTA rotativa (envío / guardado / comentario) | ✅ Hecho: en el último slide y al final del caption (`render.ctas`). |
| 5 | Reporte semanal de Insights por Telegram | ✅ Hecho: lunes 09:30 PY, envíos/alcance y guardados/alcance por pilar, el post más y menos enviado. |
| 6 | Reels automáticos y Trial Reels | ⏳ Fase 2 (no incluido): requiere video (ffmpeg) y audio con licencia. Mientras tanto, Reels a mano. |

---

## Puesta en marcha (paso a paso)

### 1. El repositorio debe ser **público**
Settings → General → Danger Zone → *Change visibility* → **Public**. Hace falta por dos motivos:
- Los minutos de Actions son **gratis e ilimitados** solo en repos públicos (en privado no alcanzan).
- Las imágenes se sirven desde `raw.githubusercontent.com`, y Meta tiene que poder descargarlas.

No hay ningún secreto en el código: todo va en *Settings → Secrets*. El estado (`bot-state`) no tiene datos sensibles.

### 2. Habilitar Actions con permiso de escritura
Settings → Actions → General → *Workflow permissions* → **Read and write permissions** → Save.

### 3. Crear los **Secrets** (Settings → Secrets and variables → Actions → *New repository secret*)

| Secreto | Obligatorio | De dónde sale |
|---|---|---|
| `META_ACCESS_TOKEN` | Para publicar | Token de Página que te manda el workflow **meta-setup** por Telegram (ver 3b) |
| `IG_USER_ID` | Para publicar en IG | Te lo manda **meta-setup** por Telegram |
| `FB_PAGE_ID` | Para publicar en FB | Te lo manda **meta-setup** por Telegram |
| `META_APP_ID` | Para meta-setup | developers.facebook.com → tu app → Configuración → Básica → *Identificador de la app* |
| `META_APP_SECRET` | Para meta-setup | Misma pantalla → *Clave secreta de la app* |
| `META_SHORT_TOKEN` | Solo para meta-setup | Token corto del Graph API Explorer (ver 3b). Borralo después |
| `META_SYSTEM_USER_TOKEN` | Ya no hace falta | Reemplazado por `META_ACCESS_TOKEN`. Si algún día podés crear un usuario del sistema, sigue funcionando como alternativa |
| `TELEGRAM_BOT_TOKEN` | Recomendado | Hablale a @BotFather → `/newbot` |
| `TELEGRAM_CHAT_ID` | Recomendado | Escribile a tu bot y abrí `https://api.telegram.org/bot<TOKEN>/getUpdates` |
| `GEMINI_API_KEY` | Recomendado (gratis) | aistudio.google.com → *Get API key*. Sin esto, se usan textos de plantilla y no hay noticias |
| `HEARTBEAT_URL` | Opcional (gratis) | healthchecks.io → nuevo check de 45 min → URL de ping |
| `THESPORTSDB_KEY` | Opcional | Solo si pagás TheSportsDB Premium (por defecto usa la clave pública `123`) |
| `API_FOOTBALL_KEY` | Recomendado (cuenta Free gratis, sin tarjeta) | dashboard.api-football.com. Con `SPORTS_PROVIDER=auto` pasa a ser la fuente principal |
| `ANTHROPIC_API_KEY` | Opcional (pago) | platform.claude.com, si usás `LLM_PROVIDER=claude` |
| `CLOUDINARY_URL` | Opcional | Cloudinary, si usás `MEDIA_HOST=cloudinary` (`cloudinary://KEY:SECRET@CLOUD`) |

`GITHUB_TOKEN` **no** se crea: lo pone GitHub solo en cada ejecución.

### 3b. Token de Meta sin usuario del sistema (workflow `meta-setup`)

Si el portfolio comercial no te deja crear usuarios del sistema (botón deshabilitado), usá un **token de Página**.
Si sale de un token de usuario de larga duración, ese token **no caduca**. El workflow `meta-setup` lo saca solo,
y te manda los valores **únicamente por Telegram**. En los logs de Actions (el repo es público) todo queda enmascarado.

1. Tené cargados `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`, y escribile `/start` a tu bot.
2. En developers.facebook.com → *Mis apps*, abrí (o creá, tipo **Negocios**) la app. En Configuración → Básica copiá
   el identificador y la clave secreta, y cargalos como secretos `META_APP_ID` y `META_APP_SECRET`.
3. Abrí el **Graph API Explorer** (developers.facebook.com/tools/explorer):
   - *Meta App*: tu app. *Usuario o página*: **Token de usuario**.
   - En *Permissions* agregá exactamente:
     `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`,
     `instagram_content_publish`, `business_management`, `instagram_manage_insights`, `read_insights`.
     (Los dos últimos son solo para el reporte semanal de métricas; sin ellos el bot publica igual.)
   - **Generate Access Token**. En la ventana de Facebook elegí la Página **Cancha Sur** y su cuenta de Instagram,
     y aceptá todo.
   - Copiá el token. Dura ~1 hora, así que seguí con los pasos de abajo enseguida.
4. Cargalo como secreto `META_SHORT_TOKEN`.
5. Andá a Actions → **meta-setup** → *Run workflow*. Revisá que el nombre de la Página sea el correcto y corré el workflow.
6. Te llega un Telegram con `FB_PAGE_ID`, `IG_USER_ID` y `META_ACCESS_TOKEN`. Creá esos tres secretos con esos valores.
   Después **borrá el mensaje de Telegram** y el secreto `META_SHORT_TOKEN`.
7. Si el mensaje dice "IG_USER_ID NO encontrada": en Instagram, la cuenta tiene que ser profesional y estar conectada
   a la Página (Meta Business Suite → Configuración → Cuentas de Instagram). Después repetí desde el paso 3.

**Renovación.** El token de Página no vence, pero Meta corta el *acceso a datos* si pasan unos 90 días sin que vuelvas
a autorizar la app. El workflow **meta-token-check** corre cada lunes a las 09:00 (hora PY) y te avisa por Telegram si el
token es inválido, si le falta un permiso o si vence en menos de 14 días. También avisa si todo está OK. El
mantenimiento diario solo avisa cuando hay un problema. Para renovar, repetí los pasos 3 a 6.

> [SUPUESTO] Con la app en *modo desarrollo*, las publicaciones pueden no ser visibles para el público.
> Antes de pasar `DRY_RUN=false`, poné la app en modo **Activo/Live**. Para eso Meta pide una URL de política de
> privacidad en Configuración → Básica. Para tus propias Páginas alcanza el acceso estándar, sin revisión de la app.

### 4. Crear las **Variables** (misma pantalla, pestaña *Variables*)

| Variable | Valor recomendado al empezar | Para qué |
|---|---|---|
| `DRY_RUN` | `true` | Simula todo y sube los JPEG como *artifact* sin publicar. Pasalo a `false` para salir en vivo |
| `PAUSED` | `false` | Interruptor de emergencia: `true` = no publica nada |
| `PUBLISH_TARGETS` | `ig,fb` | `ig`, `fb` o `ig,fb` |
| `IG_COLLABORATOR_USERNAME` | `lacuadrapy` | Cuenta invitada como colaboradora (sin @; hasta 3 separadas por coma) |
| `COLLAB_PILLARS` | `POST_PARTIDO,HISTORIA_DATO` | En qué posts invitar (o `ALL`) |
| `SPORTS_PROVIDER` | `auto` | `auto` (API-Football si hay clave + TheSportsDB de respaldo) · `thesportsdb` · `apifootball` · `espn` (bloqueado desde GitHub) · `none` |
| `LLM_PROVIDER` | *(vacío = automático)* | `gemini` (gratis) · `claude` (pago) · `template` (sin IA). Automático: Gemini si hay clave, si no Claude, si no plantillas |
| `MEDIA_HOST` | `github` | `github` (gratis, rama `bot-media`) · `cloudinary` |
| `GEMINI_MODEL` | *(vacío)* | Por defecto `gemini-3.8-flash` |
| `DAILY_CAP` | *(vacío = 8)* | Tope de los días de partido, después del calentamiento (6 a 10) |
| `LAUNCH_DATE` | *(vacío)* | Fecha de arranque para el calentamiento 3 → 5 → 8 (si no, el primer post real) |
| `PUBLISH_MODE` | `approval` | `approval`: cada pieza te llega a Telegram con botones ✅/❌ y solo se publica lo aprobado. `auto`: publica sin preguntar |
| `PHOTOS` | *(vacío = true)* | `false` apaga las fotos libres (Wikimedia) y los escudos; queda el fondo propio |
| `META_GRAPH_VERSION` | *(vacío = v24.0)* | Versión de la Graph API |
| `ANTHROPIC_MODEL_FILTER` / `ANTHROPIC_MODEL_WRITER` / `ANTHROPIC_DAILY_BUDGET_USD` | *(vacío)* | Solo con `LLM_PROVIDER=claude` |

### 5. Primera prueba
1. Actions → **bot** → *Run workflow* con `dry_run` tildado. Al terminar, bajá el artifact `piezas-…` y mirá los JPEG y captions.
2. Actions → **ci** corre los tests y genera un artifact `demo` con piezas de ejemplo.
3. Para ver qué fuentes gratis funcionan hoy, en tu PC: `python -m bot probe` (ver “Correr en tu PC”).

### 6. Plan de arranque sugerido
- **Días 1–3:** `DRY_RUN=true`. Revisá los artifacts y los avisos de Telegram.
- **Días 4–6:** `DRY_RUN=false` y `PUBLISH_TARGETS=ig`.
- **Después:** `PUBLISH_TARGETS=ig,fb`.

### 7. La colaboración con @lacuadrapy
- La invitación sale con cada post de los pilares de `COLLAB_PILLARS`. **@lacuadrapy tiene que aceptarla** desde
  Instagram (Notificaciones o en el post → *Invitación de colaboración*). Por API a veces no llega aviso push:
  conviene que revise las invitaciones a mano.
- Si la invitación falla (cuenta que no acepta colaboraciones, usuario mal escrito), el post **sale igual sin
  colaboración** y llega un aviso a Telegram.
- Si después de 48 h más del 80 % siguen pendientes, el mantenimiento diario avisa.
- **Facebook no tiene colaboraciones por API** para Páginas: en FB el post sale solo en tu Página
  (la Página “La Cuadra PY” no queda vinculada automáticamente).

---

### 8. Reporte semanal de métricas (Telegram, lunes 09:30 PY)

Cada lunes el bot manda por Telegram: seguidores de IG y FB (con la diferencia contra la semana anterior), alcance,
envíos y guardados de cada pieza de los últimos 7 días, las 3 mejores y las 3 peores según **envíos por alcance**
(la métrica nº1 de la estrategia) y una recomendación corta para la semana. Usa solo la Graph API (gratis).

- Para verlo ya: Actions → **weekly-report** → *Run workflow* (tildá *muestra* para ver el formato con datos inventados).
  Ese workflow solo lee: no publica ni toca el estado del bot.
- Permisos: seguidores con `instagram_basic` y `pages_read_engagement` (ya los tiene el token). Alcance, envíos y
  guardados de IG necesitan **`instagram_manage_insights`**, y el alcance de posts de FB **`read_insights`**. Si
  faltan, el reporte lo dice. Para sumarlos (gratis): repetí los pasos 3 a 6 de la sección 3b con esos dos permisos
  tildados y reemplazá el secreto `META_ACCESS_TOKEN`.
- [SUPUESTO] Como sos administrador de la app y de la Página, esos permisos funcionan con acceso estándar, sin revisión
  de la app. Meta puede tardar hasta 48 h en tener las métricas de una pieza.

## Correr en tu PC (opcional)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt && pip install -e .
python -m playwright install chromium
python -m bot demo            # simula un día completo con datos falsos → out/demo/*.jpg
python -m bot probe           # prueba TheSportsDB, API-Football, feeds y Gemini con los partidos de hoy
python -m bot check           # valida configuración y secretos
DRY_RUN=true python -m bot run
pytest -q
```

Comandos: `run` (normal), `run --resume-only`, `dry-run`, `task previa:<id> | post:<id> | historia | agenda`,
`check`, `probe`, `maintenance`, `check-workflows`, `demo`.

## Cómo funciona (resumen)

- **Workflows:** `bot.yml` (cron `7,22,37,52 * * * *`), `maintenance.yml` (diario 01:17 PY: token, limpieza de
  imágenes, poda del estado, colaboraciones), `keepalive.yml` (semanal: evita que GitHub desactive el cron) y `ci.yml`.
- **Dos fases:** primero se decide sin navegador; solo si hay que renderizar y Chromium no está en caché, se
  instala y se ejecuta `run --resume-only`.
- **Estado:** rama huérfana `bot-state` (`state.json`, `published.jsonl`, `seen_news.json`). Se guarda antes y
  después de cada paso irreversible, así una caída nunca produce un post duplicado.
- **Publicación idempotente:** `WRITTEN → RENDERED → UPLOADED → CHILDREN_CREATED → PARENT_CREATED → READY →
  PUBLISHED_IG → DONE`. Si un run muere a mitad, el siguiente retoma (y si el post ya salió, lo detecta por el
  código `ref XXXX` al final del caption).
- **Facebook es independiente:** si IG salió y FB falla, FB se reintenta hasta 3 veces en 6 h. IG nunca se repite.
- **Avisos por Telegram:** publicación (silenciosa), advertencias y críticos, con anti-spam (misma alerta máx. 1 cada 6 h) y resumen diario a las 23:30 PY.

Más detalle: `docs/SETUP.md` (configurar Meta), `docs/RUNBOOK.md` (qué hacer si algo falla),
`docs/DECISIONS.md` (decisiones y supuestos).

## Supuestos a validar (marcados `[SUPUESTO]` en el código)

1. **Cobertura gratuita de TheSportsDB:** el plan gratis devuelve pocos partidos por llamada y la liga paraguaya
   puede estar atrasada (al 13/12/2026 su último resultado cargado era de mayo de 2026). Corré `python -m bot probe`.
   Si no alcanza, la alternativa es `SPORTS_PROVIDER=apifootball` (Free 100 pedidos/día, que quizá no incluya la
   temporada actual, o Pro 16 USD/mes).
2. **IDs de ligas** en `config/leagues.yaml` (API-Football y TheSportsDB): verificalos con `probe`.
3. **Modelo de Gemini** `gemini-3.8-flash` en el plan gratis: confirmá el nombre en AI Studio. En el plan gratuito Google puede usar los datos enviados (solo mandamos datos públicos de partidos y titulares).
4. **Imágenes en `raw.githubusercontent.com`:** responde `image/jpeg` (verificado), pero que Meta las acepte se confirma en la primera publicación real. Si falla, `MEDIA_HOST=cloudinary`.
5. **Colaboraciones:** el requisito de que la cuenta invitada sea pública/profesional no está documentado por Meta.
6. **Acceso estándar sin App Review** para cuentas propias del mismo Business Manager.
7. **Feeds RSS** de `config/feeds.yaml`: URLs a verificar (un feed caído se degrada solo y avisa una vez).
8. **Banco de historias:** revisá los datos de `config/historias.yaml`; solo se publican entradas con `verified: true`.
9. Paraguay en UTC−3 todo el año (se instala `tzdata` actualizado).
10. **Legionarios:** la lista `config/legionarios.yaml` viene vacía a propósito (no inventamos en qué club juega cada uno). Hasta completarla, el pilar avisa una vez por Telegram y no publica.
11. **Métricas de Insights** (`reach`, `saved`, `shares`, `likes`, `comments`): si Meta cambia algún nombre, el reporte lo omite.
