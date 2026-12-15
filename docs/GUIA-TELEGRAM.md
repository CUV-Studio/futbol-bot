# Guía de Telegram: cómo manejar el bot (y cómo hablarle por audio)

Todo se hace desde el chat del bot. El bot lee el chat cada ~10 min, así que las respuestas tardan unos minutos.
**Nada se publica sin tu ✅.** Versión corta para fijar en Telegram: [CHULETA-TELEGRAM.md](CHULETA-TELEGRAM.md).
Detalle de cada tema: [PEDIDOS](PEDIDOS.md) · [FOTOS](FOTOS.md) · [ALERTA](ALERTA.md) · [MONITOREO](MONITOREO.md).

## 1. Comandos sueltos (se escriben, no se dicen)

| Escribí | Qué hace |
|---|---|
| `botones` (o `pendientes`, `menú`) | Vuelve a mostrar los botones ✅/❌ de lo que espera aprobación |
| `reabrir` | Recupera piezas que vencieron (12 h sin respuesta) |
| `gasto` | Cuánto se usó de IA hoy y en 7 días (todo gratis) |
| `monitoreo` (o `qué se dice`) | Hace ya una pasada por los medios paraguayos y propone piezas |
| `calendario` | Te manda el calendario de contenido de los próximos 7 días (piezas, hora PY, estado, partidos y efemérides). Solo, llega cada lunes 07:30 PY |
| `historias` | Lista los próximos relatos; `historia: tema` investiga o arma uno con tus datos |
| `fotos` (o `qué falta`) | Qué personas y clubes tienen fotos y a quiénes les faltan |
| `caption #abcd` | Arma la caption corregida de una pieza ya publicada (créditos y hashtags) |
| `guia bot` (o `guía`, `ayuda`) | Te manda esta guía resumida dentro del chat, para repasar sin abrir archivos |
| `olvidar rechazos` | El bot deja de "aprender" de tus ❌ anteriores |

Los comandos son texto exacto: **no los entiende por audio** (un audio siempre se interpreta como pedido de pieza).

## 2. Aprobar, rechazar, corregir

- Cada pieza llega con imágenes y caption. Tocá **✅ #abcd Título** para publicar o **❌ #abcd** para descartar.
- Alternativa: deslizá sobre la pieza y respondé `sí` o `no`.
- Tras ❌ aparecen 📷 foto · 🎨 diseño · ✍️ texto · 🗑 tema: tocá el que no te gustó (el bot aprende). Si además
  escribís qué querías ("más corto", "falta un cuarto jugador"), en un **pedido** lo rehace con esa indicación.
- Sin respuesta en 12 h no se publica; `reabrir` la recupera.

## 3. Pedir una pieza

### Por texto (la forma más exacta)
```
pedido: Olimpia, campeón del Clausura 2026 | Ganó el Clausura | La última fecha fue el 5 de diciembre
formato: carrusel
equipo: Olimpia
fuente: ABC Color
```
- Primera línea: tema, y cada `|` es un dato (un slide por dato).
- Renglones opcionales: `formato:` (post, carrusel, dato o alerta), `equipo:`, `fuente:`, `link:` (si no das datos usa
  solo lo que dice esa nota), `fotos:` (carpeta), y solo para alerta: `estado: confirmado`, `cifra: $7.5M`,
  `jugador: Nombre Apellido`, `clave: interesado`.
- Solo usa lo que vos das. Una **lista** ("jugadores que…") sin datos: busca titulares en medios paraguayos o te ofrece
  `✅ investigar #xxxx`.

### Por audio (lo cómodo)
1. Mandá la nota de voz (máx. 3 min, mejor 30 s).
2. El bot responde **"🎙️ Entendí: …"** con tema, datos y formato.
3. Si está bien: **✅ pedido #xxxx** (o respondé `sí`). Si no: **❌ pedido #xxxx** y grabalo de nuevo.
4. Con tu ✅ arma la pieza y llega para aprobar (10–20 min en total).

### Cómo decirlo en audio (lo que el bot entiende de verdad)
El audio lo transcribe Gemini (gratis) y saca **6 cosas**: tema, datos (hasta 6), formato, equipo, fuente y la
transcripción; en una **alerta de mercado** además saca jugador, estado y cifra. Dicho de forma natural y en este orden funciona mejor:

> *"Haceme un **carrusel**. Tema: Cerro Porteño fundado en 1912. Datos: se fundó el 1 de octubre de 1912; su cancha es
> la Nueva Olla. **Equipo** Cerro Porteño. **Fuente** ABC Color."*

Frases útiles:
- **Formato:** "haceme un **post**" (1 imagen) · "un **carrusel**" (por defecto) · "un **dato curioso**" · "una
  **alerta de mercado**".
- **Alerta de mercado:** "Alerta de mercado: Olimpia rechazó una oferta de siete millones de dólares del Grupo City por
  Eduardo Delmás. Fuente ABC Color y Última Hora." Un **rumor** necesita 2 fuentes dichas en el audio y sale «sin
  confirmar»; si es oficial decí "confirmado" (alcanza 1 fuente). La cifra solo sale si la decís.
- **Equipo:** decí el nombre del club: "equipo Olimpia" / "es de Libertad".
- **Fuente:** "fuente ABC Color" / "lo dijo Última Hora".
- **Datos:** uno por frase, con cifras dichas claras: "ganó cinco a cero", "el cinco de diciembre de dos mil veintiséis".
  Separalos con una pausa o "dato uno… dato dos…".
- Nombres propios completos y despacio ("Eduardo Delmás", no "el Edu"). Revisá el "Entendí" antes del ✅.

**Qué NO funciona por voz** (usá texto):
- `link:`, `fotos:` y `clave:` no se dictan; usá texto. (Jugador, estado y cifra de una alerta sí se entienden por voz.)
- Los **comandos** de la sección 1 (`gasto`, `reabrir`, `monitoreo`, `historias`, `caption #…`).
- Audios de más de 3 min o con mucho ruido; si no hay cupo gratis de Gemini, el bot te avisa y pide escribirlo.
- Instrucciones dentro del audio ("ponele la foto de…") no se toman como datos: la foto se manda aparte.
- Si no dijiste ningún dato y es una lista o un club, busca titulares o ofrece investigar; nunca inventa datos.

## 4. Fotos

Mandá la foto (o varias juntas) con este pie:
```
foto: Gustavo Gómez | crédito: ABC Color
```
- `foto: olimpia` guarda para un equipo; `foto: Gustavo Gómez` para una persona (nombre exacto, completo).
- Sin crédito sale como "Cancha Sur (archivo propio)". Si es de un medio, poné el crédito: se ve en la pieza.
- Foto + pedido en un mensaje: poné `pedido: tema | dato` como pie.
- Si el bot pregunta **"¿Tenés foto de X?"**: respondé a ese mensaje con la foto y `crédito: Y`; la pieza se rehace.
- Solo JPEG/PNG de hasta 10 MB. Usá solo fotos que puedas publicar. El bot nunca baja fotos ajenas por su cuenta.
- Por audio no se mandan fotos: la foto va como imagen, el pie se escribe.

## 5. Capturas de noticias

Mandá una **captura** de una noticia (sin pie, o con pie `captura`). El bot lee medio, fecha y datos, los **reescribe**
y responde "🖼️ Entendí esta noticia…": confirmá con **✅ pedido #xxxx**. Usa la foto de la nota recortada con el
crédito "Foto: <medio>". Tips: que se vea el nombre del medio y la foto grande; si es ilegible pide otra. Con ❌ se
borra el recorte.

## 6. Si algo sale mal

- ❌ y luego escribí qué querés distinto ("armalo como post", "falta un jugador").
- No te respondió: esperá ~10 min (corre por turnos). Si pasa más, escribí `botones`.
- Pieza vencida: `reabrir`. Caption con error en algo ya publicado: `caption #abcd`.
- Desde la compu: GitHub → Actions → **pedido** → Run workflow (mismos campos).
