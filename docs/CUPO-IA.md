# Cupo gratis de Gemini (por qué se frenaban las noticias y cómo se evita)

**Causa.** En el plan gratis, `gemini-3.8-flash` permite ~5 pedidos por minuto y **~20 por día** [SUPUESTO dic-2026,
lecturas de terceros; verificalo en aistudio.google.com → Rate limits]. El bot clasificaba cada noticia con un pedido
y redactaba con el mismo modelo, así que el cupo se terminaba a media mañana (error 429) y las noticias se cortaban.

## Qué hace ahora el bot

1. **Gasta menos.**
   - Titulares casi iguales a uno ya visto (o que esperan segunda fuente) se resuelven **sin IA**.
   - Las noticias se clasifican **en lotes de 8 por pedido** (16 noticias = 2 pedidos, antes 16).
   - La misma pieza no se vuelve a pedir a la IA en 24 h (cache).
2. **Reparte el cupo.** Cada modelo tiene su propio cupo diario. `config/settings.yaml → ai.gemini_modelos`:
   - `gemini-3.8-flash` (20/día): 70 % redacción, 30 % audio (pedidos por voz). Nunca clasificación.
   - `gemini-3.5-flash-lite` (500/día): 50 % clasificación, 40 % redacción, 10 % audio.
3. **Reintenta bien.** Un 429 "por minuto" espera lo que pide Google (hasta 60 s) y reintenta. Un 429 "por día"
   no se reintenta: ese modelo queda fuera hasta las 05:00 PY y se pasa al siguiente.
4. **Respaldo gratis.** Si no queda cupo en ningún modelo: las piezas salen con **plantillas variadas** (solo con
   frases de la fuente, sin inventar) y las noticias se filtran por **palabras clave** (Paraguay, clubes, legionarios,
   grandes clubes y torneos; descarta rumores). En modo aprobación igual pasan por tu ✅.
5. **Registro.** El resumen diario de Telegram muestra los pedidos del día por tarea, los 429 y cuántas piezas
   salieron con plantilla o filtro sin IA. Se guardan 30 días en el estado (`ai_usage_history`).
6. **Avisos solo por problemas reales:** clave de Gemini rechazada (🚨), un modelo que dejó de existir (⚠️), o el
   cupo de todos los modelos agotado en el día (⚠️, una vez por día).

Para cambiar modelos o cupos, editá `ai.gemini_modelos` (si Google cambia los límites, basta con los números).
