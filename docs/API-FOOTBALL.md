# API-Football (plan Free) en Cancha Sur

El secreto `API_FOOTBALL_KEY` y `SPORTS_PROVIDER=auto` (el valor por defecto) hacen que el bot use API-Football primero y TheSportsDB de respaldo.

## Qué da el plan Free (probado el 13-dic-2026 con el workflow `probe`)

| Dato | Free | De dónde sale si no |
|---|---|---|
| Partidos del día por fecha (todas las ligas del mundo) | ✅ | — |
| Partido por ID: goles, asistencias, tarjetas, estadísticas, alineaciones | ✅ | — |
| Escudos (media.api-sports.io) | ✅ | — |
| Jugadores del partido con foto, minutos y nota | ✅ | — |
| Consultas por liga + temporada actual (tablas, "últimos de la liga") | ❌ ("try from 2022 to 2024") | TheSportsDB |
| Último partido de un club (legionarios) | se usa TheSportsDB | TheSportsDB (gratis, sin cupo) |

Límite: 100 consultas por día. Se reinicia a las 00:00 UTC (21:00 en Paraguay).

## Reparto de las 100 consultas (`config/settings.yaml`)

1. **Partidos del día**: 1 o 2 consultas. Traen todos los partidos del mundo, y el bot se queda con los de tus ligas más cualquier partido donde juegue un legionario (aunque la liga no esté en `leagues.yaml`, por ejemplo el Championship).
2. **Resultados, en bloques de hasta 20 partidos por consulta**:
   - Partidos con paraguayos: cada 10 minutos, hasta que queden 3 consultas.
   - Clubes grandes y ligas `high`: cada 15 minutos, hasta que queden 15.
   - El resto: cada 30 minutos, solo mientras queden 40 o más.
   Cuando una consulta sale por un partido prioritario, los demás partidos en ventana viajan gratis en el mismo bloque.
3. **Tablas**: TheSportsDB (el plan Free no las da).

Un sábado típico (unas 24 partidas de tus ligas en 6 horarios) gasta entre 35 y 50 consultas.

## Cómo revisarlo
Actions → **probe** → Run workflow. El resumen muestra el plan, cuántas consultas quedan y qué cubre. Nunca muestra la clave ni los datos de la cuenta.
