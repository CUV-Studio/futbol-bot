# Guía de diseño de Cancha Sur (carruseles y posteos)

Objetivo: que cada pieza parezca de un medio deportivo de verdad (AS, Olé, SC ESPN, ccg.py) y no una plantilla
minimalista hecha por IA. Esta guía es la que sigue el renderer (`templates/`, `src/bot/media/photos.py`).

## 1. Qué imagen lleva cada pieza (en este orden)

1. **Foto propia o con permiso** cargada en `assets/fotos/<tema>/` o `assets/fotos/<club>/`.
2. **Foto libre de la persona** de la noticia (Wikidata/Commons, CC BY / BY-SA / CC0), a color con el grade de la
   cuenta (`estilo_portada: natural`). Si la noticia es del DT o de un jugador, va su cara.
3. **Foto libre del club o su estadio** que nombre al club (prueba de pertinencia).
4. **Ilustración propia estilo bosquejo** del tema de la pieza (`templates/arte.html`) con el **escudo grande**.

Nunca: una foto genérica que no tenga que ver (una hinchada cualquiera para un fichaje), fotos de agencias o
diarios sin permiso, caras generadas por IA que parezcan reales.

## 2. Escudo siempre visible en piezas de clubes y selección

- Portada con foto: escudo de 118 px al lado de la etiqueta.
- Portada sin foto: escudo de 300 px arriba a la derecha y el dibujo corrido a la izquierda.
- Slides interiores de noticias, historias y legionarios: escudo en la esquina.
- Apodos y personas se traducen al club con `render.alias_equipos` (Alfaro → Paraguay, Decano → Olimpia).
- Escudos que no están en fuentes libres: `assets/escudos/<club>.png`. Se usan tal cual, sin modificarlos.

## 3. Composición (lo que da el aspecto de medio real)

- Foto a sangre arriba (86 % del alto) con corte de papel rasgado y degradé oscuro hacia el texto.
- Titular abajo, condensado (Oswald 700 itálica), en mayúsculas, con la última palabra en el color de acento.
- Capas: grano fino en toda la pieza, trama de puntos (halftone), dos franjas inclinadas de acento detrás del
  texto, palabra gigante calada al fondo.
- Slides interiores: caja con etiqueta + retrato circular de la persona con aro de acento + escudo.
- Una idea por slide. Máximo 3 líneas de cuerpo. Un número protagonista cuando hay dato.

## 4. Qué evitar para no parecer IA

- Fondos lisos o degradés vacíos sin foto, textura ni escudo.
- Íconos de línea centrados y simétricos como único elemento.
- Todas las piezas iguales: el tema de color y la escena del dibujo rotan por pieza y por slide.
- Fotos repetidas en el mismo carrusel.
- Texto genérico de relleno ("Y además...").
- Imágenes de IA realistas: Instagram les quita alcance si no llevan etiqueta.

## 5. Plantillas por pilar

| Pilar | Portada | Interiores |
| --- | --- | --- |
| Noticia | Foto de la persona o del club; si no, bosquejo del tema + escudo grande | Caja con etiqueta, retrato circular, escudo |
| Previa | Escudos de los dos equipos, hora y estadio; dibujo tenue de fondo | — |
| Post partido | Marcador con escudos; dibujo tenue de fondo | Estadísticas y figuras |
| Historia / dato | Foto de época (banco curado) | Número de capítulo + caja |
| Legionarios | Globo con ruta o foto del jugador | Lista de 4 jugadores por slide |
| Agenda / jornada | Pizarra táctica | Lista de partidos |

## 6. Créditos

Toda foto libre lleva crédito en el slide y en el caption ("Foto: autor / licencia · Wikimedia Commons · editada").
Las fotos con permiso llevan el crédito que pida el autor.

## 7. Autogestión (sin subir archivos)

El bot resuelve solo las imágenes; cargar fotos o escudos a mano es opcional.

- **Fotos:** categoría de Commons del club o la selección (Wikidata P373), foto de la persona (P18), foto del club o
  su estadio, foto de Commons que nombre a los dos equipos del partido. Todo con caché en la rama bot-state.
- **Escudos:** TheSportsDB, Wikimedia (P154) y, si existe el secreto `API_FOOTBALL_KEY`, API-Football (plan gratis).
- **Aprendizaje:** al rechazar una pieza en Telegram, el bot ofrece un motivo (📷 foto, 🎨 diseño, ✍️ texto,
  🗑 tema). También vale escribir "❌ #abcd foto mala" o "no, foto mala" respondiendo a la pieza. Si una fuente de
  portada acumula 4 o más respuestas y más del 60 % de rechazos por la foto, se saltea y se usa la siguiente.
  El bosquejo con escudos y las fotos cargadas a mano nunca se saltean.
