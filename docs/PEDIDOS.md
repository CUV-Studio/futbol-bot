# Pedir una pieza puntual

Cuando querés un contenido específico (una efeméride, un dato, un anuncio de la cuenta), tenés dos caminos.
Los dos son gratis, arman la pieza con el mismo estilo de siempre (plantilla de la marca, escudo, fotos con
crédito) y **te la mandan a Telegram para aprobar con ✅/❌**. Nada se publica sin tu ✅, aunque `PUBLISH_MODE=auto`.

**Regla:** el bot usa solo los datos que escribís o el texto de un link que le pases. Si no hay datos, no arma nada.

## Opción 1: por Telegram (lo más rápido)

Escribile al bot, en el mismo chat de las aprobaciones:

```
pedido: Olimpia, campeón del Clausura 2026 | Olimpia ganó el Clausura 2026 | La última fecha fue el 5 de diciembre
```

- Lo primero (antes del primer `|`) es el **tema**; cada `|` separa un **dato** (un slide por dato).
- Opcionales, cada uno en su renglón:
  - `formato: post` (1 imagen), `carrusel` (por defecto) o `dato` (estilo "Dato curioso").
  - `fotos: olimpia` → usa tus fotos de `assets/fotos/olimpia/` (con su crédito).
  - `equipo: Olimpia` → escudo y fondos del club.
  - `fuente: ABC Color` → se cita al final del caption.
  - `link: https://…` → si no pasás datos, usa solo lo que dice esa nota.
- El bot lo lee en la siguiente corrida (cada ~10 min), te confirma "📝 Pedido recibido" y enseguida
  te llega la pieza para aprobar. Si falta algo, te responde qué falta.

## Opción 1b: por audio de Telegram

Mandale al bot una **nota de voz** contando el pedido, por ejemplo: *"Haceme un post: Cerro Porteño cumple años,
fue fundado el 1 de octubre de 1912, fuente la web del club"*.

1. En la siguiente corrida (cada ~10 min) el bot lo escucha y te responde **"🎙️ Entendí: …"** con el tema,
   los datos y el formato que entendió.
2. Si está bien, tocá **✅ pedido #xxxx** (o respondé "sí" a ese mensaje). Si no, **❌ pedido #xxxx** y mandalo de nuevo.
3. Con tu ✅ se arma la pieza (en la corrida siguiente) y te llega para aprobar como cualquier otra.
   En total son unos 10 a 20 minutos desde el audio hasta la pieza.

Límites: audios de hasta 3 minutos. La transcripción usa el plan gratis de Gemini (el mismo secreto
`GEMINI_API_KEY`, sin costo), que comparte cupo con la redacción de noticias: si no hay cupo, el bot te avisa
y te pide que lo escribas. El bot solo usa lo que dijiste; si no entiende un pedido, te dice lo que escuchó.
Lo que no confirmes en 12 h se descarta.

## Opción 2: desde GitHub (formulario)

1. En el repo: **Actions → pedido → Run workflow**.
2. Llená **tema** y **texto** (datos separados por `|`). El resto es opcional: formato, carpeta de fotos,
   equipo, fuente, link.
3. **Run workflow**. En 2 a 4 minutos te llega la pieza a Telegram para aprobar.

## Bueno saber

- Con `DRY_RUN=true` la pieza llega como simulación (botones de práctica): no se publica.
- Si aprobás, sale en la próxima corrida (~10-15 min). Si no respondés en 12 h, no se publica.
- Los pedidos no esperan turno (no cuentan el intervalo de 45 min entre posts) pero sí suman al tope diario.
- Historias de Instagram (formato vertical 9:16) todavía no están: por ahora es post o carrusel del feed.
