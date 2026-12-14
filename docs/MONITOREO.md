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
