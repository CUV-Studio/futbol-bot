# Manejar la cuenta desde el celular (Telegram)

Todo se hace en el chat con el bot de Telegram. El bot lee el chat en cada corrida (cada ~10 min), así que las
respuestas tardan unos minutos. **Nada se publica sin tu ✅.** Es gratis: no usa servicios pagos.

## 1. Aprobar o rechazar piezas

Cada pieza llega con las imágenes y el caption. Abajo aparece un teclado con botones:

- **✅ #abcd Título** → se publica en la próxima corrida y te avisa "📣 Publicada".
- **❌ #abcd** → no se publica.
- También podés deslizar sobre la pieza y responder **sí** o **no**.
- Si no respondés en 12 h, no se publica.

## 2. Pedir una pieza por audio (lo más cómodo)

Mandale una **nota de voz** contando lo que querés, por ejemplo:
*"Haceme un post: Cerro Porteño fue fundado el 1 de octubre de 1912, fuente la web del club"*.

1. El bot te responde **"🎙️ Entendí: …"** con tema, datos y formato.
2. Si está bien: tocá **✅ pedido #xxxx** (o respondé "sí" a ese mensaje). Si no: **❌ pedido #xxxx** y mandalo de nuevo.
3. Con tu ✅ arma la pieza y te llega para aprobar como en el punto 1.

Son unos 10 a 20 minutos desde el audio hasta la pieza. Audios de hasta 3 minutos. La transcripción usa el plan
gratis de Gemini (la misma clave `GEMINI_API_KEY`), que comparte cupo con la redacción de noticias: si no hay cupo,
el bot te avisa y te pide que lo escribas. Lo que no confirmes en 12 h se descarta.

## 3. Pedir una pieza por texto

```
pedido: Olimpia, campeón del Clausura 2026 | Ganó el Clausura 2026 | La última fecha fue el 5 de diciembre
```

- Lo primero es el **tema**; cada `|` separa un **dato** (un slide por dato).
- Opcionales, cada uno en su renglón: `formato: post` (1 imagen), `carrusel` (por defecto) o `dato`;
  `equipo: Olimpia` (escudo y fotos); `fotos: carpeta`; `fuente: ABC Color`; `link: https://…`
  (si no pasás datos, usa solo lo que dice esa nota).
- Te confirma "📝 Pedido recibido" y enseguida llega la pieza para aprobar.

## 4. Mandar fotos

Mandá la foto (o varias juntas) con este **pie de foto**:

```
foto: olimpia | crédito: ABC Color
```

- El bot responde **"📷 Guardada para olimpia"** y la usa en las próximas piezas de ese equipo.
- Si te olvidás del pie, te pregunta de qué equipo es: deslizá sobre la foto y respondé `foto: olimpia`.
- Sin crédito la toma como foto tuya. Si es de un medio o de otra persona, poné el crédito (sale en la imagen y en
  el caption). Usá solo fotos que puedas publicar.
- **Foto + pedido en un solo mensaje:** poné el pedido como pie (`pedido: tema | dato | dato`). Esa foto (o el álbum)
  se usa en esa pieza.
- Solo JPEG o PNG, hasta 10 MB. Se guardan en la rama `bot-state` (carpeta `fotos/`), no en `main`.

## 5. Desde GitHub (si estás en la compu)

**Actions → pedido → Run workflow** abre un formulario con los mismos campos (tema, datos separados por `|`,
formato, carpeta de fotos, equipo, fuente, link). En 2 a 4 minutos llega la pieza a Telegram.

## 6. Si rechazás y querés otra cosa

- Después de tocar ❌, escribí qué querías ("armalo como carrusel", "más corto"). El bot lo toma como el motivo y,
  si es un pedido, **lo rehace con esa indicación** (sin inventar datos) y te lo manda de nuevo para aprobar.
- El bot lee el chat cada ~10 min: el ❌ y tu mensaje se procesan juntos en la corrida siguiente.

## 7. Listas y rankings ("jugadores que…", "top 5…")

Una lista necesita datos de cada ítem. Si pedís una lista sin pasarlos, el bot **no arma una pieza vacía**: te
responde "📋 es una lista y no tengo los datos" y te ofrece **✅ investigar #xxxx**. Con ✅ queda anotada como tarea
(issue "Investigar pedido" en el repo); pedile a Claude en el proyecto que la investigue con fuentes verificables y
la pieza vuelve a Telegram para aprobar. Si ya tenés los datos, mandalos: `pedido: tema | ítem 1: dato | ítem 2: dato`.

## Bueno saber

- Solo se usan los datos que das (texto, audio o link). Si no hay datos, el bot no arma nada y te dice qué falta.
- Los pedidos no esperan el intervalo de 45 min entre posts, pero suman al tope diario.
- Con `DRY_RUN=true` todo llega como simulación (botones de práctica): no se publica.
- El bot solo escucha el chat autorizado (`TELEGRAM_CHAT_ID`): mensajes de otros chats se ignoran.
- Historias de Instagram (vertical 9:16) todavía no están: por ahora es post o carrusel del feed.
