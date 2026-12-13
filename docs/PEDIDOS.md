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
