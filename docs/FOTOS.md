# Fotos por Telegram: cómo las elige el bot

**Fotos de internet con crédito (opción `fotos.web_con_credito`, 21-dic-2026).** Por decisión del usuario, y por su
cuenta y riesgo, las noticias pueden usar la imagen principal (`og:image`) del artículo fuente sin exigir licencia libre.
Es una opción en `config/settings.yaml`:

```yaml
fotos:
  web_con_credito: true   # false = vuelve a solo fotos libres y las del editor
```

Orden de prioridad para la portada de una noticia: foto propia/del editor > foto libre de la persona (Wikidata/Commons/
Openverse) > **foto de la web (og:image del artículo, con crédito)** > foto libre del club > ilustración. La foto de la
web se descarta si mide menos de 600 px de ancho o es un logo. No hay búsqueda de imágenes en buscadores (requiere
claves de pago); la única fuente web es el artículo que originó la noticia.
Crédito: en la imagen sale «Foto: <medio> · <sitio> · editada» y en la caption «📷 Foto (editada): <medio> (<enlace al
artículo>)» (sin parámetros de seguimiento). El feedback de ❌ por foto se cuenta aparte (`visual_source = web`) y,
si la rechazás seguido, el bot deja de usarla solo.
**Riesgo:** Instagram y los medios pueden reclamar derechos de autor (baja de la pieza, strikes o de la cuenta). Se
apaga con un cambio: `web_con_credito: false`.

Sin esa opción, **el bot nunca baja fotos ajenas por su cuenta**: solo usa fotos libres (Wikimedia/Openverse, con
crédito) y las que manda el editor. Las fotos del editor y de las capturas son **decisión del editor, caso por caso**:
él las elige y las manda.

## Carpetas
`fotos/<nombre>/` en la rama `bot-state` (o `assets/fotos/<nombre>/` en el repo), con un `.txt` de crédito por foto.
La carpeta es un **equipo** (`olimpia`) o una **persona** (`gustavo-gomez`, nombre exacto: sin acentos ni mayúsculas).
Se carga mandando la foto por Telegram con el pie `foto: Gustavo Gómez | crédito: ABC Color`. Sin crédito sale como
«Cancha Sur (archivo propio)». El crédito sale siempre visible en la pieza y en el pie (`📷 Foto (editada): …`).

## Cuál usa (media/own_photos.py)
1. Por pertinencia: carpeta del pedido/tema → carpeta de cada protagonista (nombre exacto) → carpeta del equipo.
2. Por rotación: dentro de cada nivel, primero la foto que hace más que no se usa (las nunca usadas, la más nueva
   primero). Con 5 fotos de un club no se repiten las mismas hasta pasar por las 5.
3. Portada: foto propia del protagonista > foto libre de la persona > foto propia del club > foto libre del club.

## «¿Tenés foto de X?»
Si la pieza nombra a una persona sin foto libre ni guardada, sale igual con la ilustración a ✅/❌ y llega un mensaje:
«¿Tenés foto de X?». Respondé a ese mensaje (o a la vista previa) con la foto y `crédito: Y`: se guarda en
`fotos/x/` y la pieza se rehace y vuelve a aprobación. Se pregunta una vez por persona y pieza; vence a las 48 h.

## Comando `fotos`
Lista qué personas y clubes tienen fotos y a quiénes les faltan (los más repetidos primero, últimos 30 días).

## Capturas de noticias
Una imagen sin pie (o con pie `captura`) se toma como captura de una noticia que ya viste. Gemini visión (gratis, mismo
cupo que los audios) lee medio, fecha y datos, los **reescribe** (no copia la redacción) y responde «Entendí…» pidiendo
✅ como un audio; si no se ve el medio, lo pide. Además detecta la foto principal, la recorta (sin menú, logo ni
epígrafe) y la usa en la pieza con crédito visible «Foto: <medio>». La caja la marca Gemini; si no la marca o no sirve, el bot busca por la imagen la franja más alta que está «llena»
(una foto ocupa el ancho; el texto deja casi todo el fondo; sirve en modo claro y oscuro). Si igual no hay foto, o el
recorte mide menos de 480×270 px, la pieza sale con la ilustración y el aviso dice el motivo concreto (medidas, «no
distinguí una foto», etc.); el motivo también queda en el log (`captura: foto no usada (…)`). Si la captura es ilegible, se pide otra.
Con ❌ se borra el recorte.

## Qué le puedo pedir al bot por Telegram
No conversa libremente: entiende comandos. Para saber qué le falta: `fotos` (o `qué falta`) lista las personas y clubes con
fotos y a quiénes les faltan; los mensajes «¿Tenés foto de X?» te piden la foto justo cuando una pieza la necesita.
Para la info: `pedido: tema | dato | dato`, un audio, o una captura. `caption #código` corrige la caption de una pieza ya publicada.

## Cómo arma la pieza una captura
Portada con un titular completo (hasta 60 caracteres, sin cortar palabras ni nombres; la letra se achica sola si hace
falta), **un slide por dato** leído de la captura, cada uno con su título («Óscar Romero: acuerdo cerrado»), y un cierre
«¿Qué te parece?». Solo usa lo que dice la captura (reescrito); la fecha va en la fuente («abcdeportespy (14/12/2026)»).
El texto de las capturas se arma con plantilla (sin segunda pasada de IA). Si el logo del medio queda sobre la foto, se
recorta por el lado que menos foto pierde (siempre con un 2 % de margen).

### Quién va arriba en cada slide de dato
La parte alta de cada slide de una captura nunca queda vacía. Para el dato de una persona se usa, en este orden:
1. **Recorte de esa persona** sacado de la captura, solo si el pie de foto o el texto de la nota dice quién es quién
   («de izquierda a derecha: A, B y C»); Gemini marca la caja de cada uno y nunca identifica por la cara. Se guarda en
   `fotos/captura-<código>/personas/<nombre>.jpg` con el medio como crédito.
2. **Foto libre o guardada de esa persona exacta** (`fotos/<jugador>/` o Wikidata con una sola coincidencia).
3. **La foto general de la nota**, con otro encuadre en cada slide y SIN nombrar a nadie (no se afirma quién es).
4. **Silueta «Ilustración conceptual»** sin rostro y con la camiseta en los colores del club.
Con nombre de persona sin recorte ni foto, el bot además pregunta «¿Tenés foto de X?» y rehace la pieza al recibirla.

## Álbumes y «crea el contenido»
- Un **álbum sin pie** es una sola unidad: el bot pregunta UNA vez («¿De qué equipo o tema son estas fotos?») y la respuesta,
  sobre cualquiera de las fotos, guarda todas juntas.
- Se puede responder con tus palabras: «Cerro Porteño, fixture Apertura 2027. Fuente: el club mismo lo publicó en la cuenta
  oficial». El bot separa equipo, tema y fuente (carpeta `cerro-porteno-fixture-apertura-2027`, crédito «Cerro Porteño
  (cuenta oficial)»). El formato corto `foto: olimpia | crédito: ABC Color` sigue funcionando.
- Después, «crea el contenido» o «prepará el carrusel del fixture de Cerro Porteño» arma un pedido con esas fotos (lote de
  las últimas 24 h): Gemini visión lee cada imagen, recorta la foto sin la pantalla del celular y saca los datos; si no hay
  cupo, el dato sale de lo que dijiste (tema y fuente). Te llega para ✅/❌ como todo.
- Si escribís «crea el contenido» (o «crea contenido, carrusel») **antes** de contestar de qué son las fotos, el bot lo anota
  y arma el pedido apenas las guarda (hasta 24 h), sin que repitas la orden.
- La respuesta también puede ir con barras: `Cerro porteño | fixture 2027 | Fuente: cuenta oficial del club` (equipo | tema | fuente).

## Fixtures y calendarios (sin fotos de fondo)
Las capturas se usan como **imagen** solo cuando el protagonista es una persona. Para un fixture, calendario o programación
se usan únicamente para **leer los partidos** (Gemini visión) y la pieza sale con el diseño de la «Agenda de partidos»:
portada con los escudos y el título, y filas «escudo · local · hora · visitante · escudo», 4 partidos por slide.
- «Crea el contenido» / «prepará el carrusel del fixture de Cerro Porteño» lee las capturas del lote. Solo entran los
  partidos que se leen con certeza (los dos clubes y su orden); los demás se avisan («No incluí 2 partidos…») y no se inventan.
- Si no se puede leer ninguno (por ejemplo, si la captura solo muestra escudos) el bot pregunta y explica cómo pasarlos en texto:
  `pedido: Fixture de Cerro Porteño | Fecha 1: Cerro Porteño vs Libertad (dom 25/01 16:00) | Fecha 2: Olimpia vs Cerro Porteño`
  con `formato: fixture` y `equipo: Cerro Porteño`. La fecha y la hora son opcionales (sin hora la fila dice «VS»).
- Los escudos salen de `assets/escudos/`, TheSportsDB y Wikimedia; un club sin escudo queda con el hueco, no con imagen rota.

## Foto suelta cuando hay un pedido de foto abierto

Si el bot preguntó «¿Tenés foto de X?» y mandás la foto **sin responder** al mensaje, el bot la asocia a ese pedido
(el más reciente) en vez de preguntar equipo o tema:

- Con el crédito en el pie («Crédito: BBC»): se guarda en la carpeta de X y se rehace la pieza.
- Sin crédito: pregunta «¿Es para la pieza #código de X?». Respondé con «crédito: …» (también sirve una frase como
  «para el contenido de X. Crédito: BBC»). Un texto que solo trae el crédito toma el pedido más reciente.
- Si el pie trae carpeta explícita («foto: olimpia | crédito: …») se respeta y no se asocia.

## ❌ mientras se espera una foto
El pedido de foto avisa «NO toques ❌: cancela la pieza». Si igual se rechaza, el bot lo avisa y, dentro de las
24 h, una foto con crédito rearma la pieza rechazada. Los nombres de clubes («Mamelodi Sundowns», «Boca Juniors»)
no se piden como foto de persona: usan el escudo.
