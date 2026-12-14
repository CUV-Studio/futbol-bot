# Relatos: historias en carrusel

Carruseles de 5 a 8 slides que cuentan una historia completa: crisis de clubes grandes, ligas que perdieron
brillo, ascenso y caída de cracks, casi fichajes, leyendas (con ancla paraguaya) y hazañas.

## Cómo sale cada uno
- Banco: `config/relatos.yaml`. Solo salen los que tienen `verified: true`.
- Calendario: martes y jueves 20:00, sábado 16:00 (hora PY), en `schedule.relato_slots`.
  Ese día no sale la historia de las 17:00 (`relatos.reemplaza_slot`), así el total de piezas no cambia.
- Orden: `prioridad` (1 primero); un relato no se repite en 365 días. `vigente_hasta` lo retira cuando
  los datos envejecen (por ejemplo, una crisis en curso).
- Prioridad 45: un resultado grande o una noticia fuerte salen antes; el relato tiene 3 horas para salir.
- Siempre llega a Telegram para aprobar con ✅/❌ (nunca se publica solo, aunque esté prendida la aprobación mixta).
- Texto: por defecto, el del banco tal cual (sin IA, gratis, sin riesgo de invento). Con
  `relatos.redactar_con_ia: true` lo redacta la IA y pasa por el validador de números y nombres.

## Estructura del carrusel
1. Portada: serie (Crisis, Ligas en caída, Ascenso y caída, Casi fichó, Leyendas, Hazañas), título y gancho.
2. Un capítulo por dato (3 a 6), con barra de progreso.
3. Cierre: la pregunta para comentar + llamada a la acción.
Caption: título, gancho, 3 datos, pregunta, "Datos al dd/mm/aaaa" si la historia vence, y "Fuente: …".

## Desde Telegram
- `historias` → lista los próximos relatos con su día y hora.
- `historia: Crisis del Chelsea` → abre una tarea (issue con etiqueta `historia`) para que Claude la investigue.
- `historia: tema | dato 1 | dato 2 | dato 3` → con 3 datos o más sale ya como pedido (carrusel) para aprobar.
- Prueba manual: Actions → bot → `FORCE_TASK=relato` (el próximo) o `relato:<topic_key>`.

## Cómo investigar una historia nueva (para Claude)
1. Buscar con fuentes primarias o medios serios (Wikipedia con citas, FIFA/CONMEBOL/UEFA, ESPN, Sky Sports,
   BBC, Goal, ABC Color, APF). Una fuente por dato (`fuente` visible + `url` para revisar).
2. Solo hechos verificables: fechas, cifras, nombres, resultados. Nada de rumores, causas supuestas ni
   acusaciones sin sentencia firme. Si dos fuentes no coinciden, no se usa el número (va a `no_confirmado`).
3. De 3 a 6 datos de hasta 25 palabras; títulos de hasta 60 caracteres; una pregunta final abierta.
4. Si la historia está en curso, poner `fecha_datos` y `vigente_hasta` (una semana como máximo).
5. Correr `pytest tests/test_relatos.py` (revisa largo, fuentes y que el texto pase el validador) y abrir PR.
