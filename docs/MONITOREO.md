# Monitoreo del fútbol paraguayo

El bot mira por su cuenta los medios paraguayos y propone piezas. Todo gratis, sin claves nuevas.

**Qué lee:** solo titulares, medio y fecha públicos (RSS de Google Noticias filtrado con `site:` de ABC Color, Última Hora,
La Nación, D10, Tigo Sports, Hoy, Versus y APF). No copia notas, fotos ni publicaciones de terceros; las cuentas de
referencia (@ccg.py, etc.) son solo inspiración de formato. Cada dato sale como «Titular (Medio)» y el medio va en los créditos.

**Cuándo:** 3 pasadas por día (`schedule.monitor_slots`: 08:00, 13:00 y 19:00 PY). Por club (`config/paraguay.yaml`) agrupa
titulares por tema (mercado de pases, polémica, rendimiento, club). Un tema es «caliente» si lo cuentan 2 medios distintos.
Propone hasta 2 piezas por día (`max_propuestas_por_dia`), prioridad normal, siempre con ✅/❌ en Telegram.

**A pedido:** escribí `monitoreo` en Telegram y hace una pasada ya.

**Pedidos vagos sobre un club** («Jugadores de Cerro que no funcionaron», por texto o audio): el bot busca titulares en esos
medios y arma la lista con el medio citado; si ya diste nombres, los sostiene con un titular real. Si no encuentra
suficientes, no inventa: ofrece investigar. Tras un ❌ cualquier texto que pida cambios («falta un cuarto jugador») rehace la
pieza; si pide sumar, busca uno más.

**Sumar clubes o temas:** editar `config/paraguay.yaml` (alias, `excluir` para homónimos, palabras de cada tema).
**Apagar:** `monitor.activo: false`.

## Autogestión: del titular a la «Alerta de mercado» (14-dic)
Cuando 2 medios distintos cuentan un fichaje o rumor de un club y en los titulares aparece el jugador, el monitor arma solo
el pedido interno con `formato: alerta` (plantilla de `docs/ALERTA.md`):
- Estado **rumor** («sin confirmar») salvo que algún titular lo diga oficial (oficializó, presentó, anunció, firmó).
- La cifra sale del monto que está en los titulares (`7.500.000$` → `$7.5M`); sin monto, sin cifra. Nada inventado.
- Fuentes reales (los medios que lo cuentan) en «Vía». Jugador y club detectados; foto libre exacta o ilustración, y el bot
  pregunta «¿Tenés foto de X?» si falta.
- Si no se identifica al jugador, sale el carrusel de siempre. Siempre ✅/❌; tope de 2 piezas de monitoreo por día y 8 en total.

## Qué sale solo hoy y qué sigue sin automatizar
Solo (sin que lo pidas): resultados (POST_PARTIDO), previas, noticias, Legionarios del finde, Números de la fecha, Verdad o
mentira, Tal día como hoy, relatos del banco y las piezas del monitoreo (mercado/rumor/polémica/club).

Todavía manual o pendiente:
1. **Récords y datos duros**: no hay banco de récords verificados con fuente (propuesto «Récord del día»).
2. **Efemérides**: cargadas a mano en `historias.yaml` hasta el 16-ene-2027; después hay que cargar más.
3. **Lista de legionarios y sus clubes**: hay que revisarla a mano tras cada mercado.
4. **Listas «los que no funcionaron»** y similares: el bot las investiga cuando se piden; el monitor no las propone solo.
5. **Paraguayos en el exterior** (rumores y fichajes de legionarios): el monitor solo mira clubes paraguayos y la Albirroja.
6. **Resultados de la liga paraguaya**: sin partidos hasta 2027 (receso) y plan Free de API-Football con límites.
7. **Dominios de Portal Fútbol, 433 y BR Football** sin verificar; Google Noticias no se probó en vivo desde el entorno de desarrollo.
8. **Aprobación humana (✅/❌)**: sigue siendo obligatoria para todo lo del monitoreo, a propósito.
