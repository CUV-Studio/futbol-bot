# Guía rápida: cómo hablarle al bot por Telegram

Todo se hace desde el chat con el bot. Lee el chat cada ~10 minutos, así que la respuesta tarda unos minutos.
**Nada se publica sin tu ✅.** Es gratis. Podés copiar y pegar los ejemplos.

## 1) Aprobar o rechazar
| Querés | Hacé |
|---|---|
| Aprobar | tocá el botón **✅ #abcd Título** o respondé **sí** a la pieza |
| Rechazar | tocá **❌ #abcd** o respondé **no** |
| Rechazar y decir por qué | respondé `no, foto mala` · o tocá 📷 foto / 🎨 diseño / ✍️ texto / 🗑 tema |
| Pedir cambios tras un ❌ | escribí qué cambiar, ej. `falta un cuarto jugador` o `hacelo más corto`: el bot rehace la pieza |
| Ver los botones otra vez | escribí `botones` (o `pendientes`) |
| Recuperar piezas vencidas | `reabrir` |
| Corregir el caption | `caption #abcd` (el código sale en la pieza) |
| Que olvide lo aprendido de tus ❌ | `olvidar rechazos` |
| Frenar / reanudar lo automático | `pausa auto` · `reanudar auto` · `estado auto` |

## 2) Pedir una pieza por AUDIO (lo más cómodo)
Mandá una nota de voz (hasta 3 min). El bot responde **«🎙️ Entendí este pedido»**; tocá **✅ pedido #xxxx** (o respondé *sí*)
y arma la pieza. Si entendió mal, ❌ y lo mandás de nuevo. Hablá así, en una frase y con los datos:

- **Post / carrusel / dato:** «Haceme un carrusel: Olimpia campeón del Clausura 2026. Ganó el 5 de diciembre. Es el título 49.
  Fuente APF.» Decí «un post» (1 imagen), «un carrusel» o «un dato curioso».
- **Alerta de mercado:** «Alerta de mercado: Olimpia rechazó una oferta de 7 millones y medio de dólares del Grupo City por
  Eduardo Delmás. Fuente ABC Color y Última Hora.» Reglas: un **rumor** necesita **2 fuentes** (nómbralas) y sale
  «sin confirmar»; si es oficial, decí «confirmado» y con 1 fuente alcanza. La cifra solo sale si la decís.
- **Lista de un club:** «Jugadores de Cerro Porteño que no funcionaron.» Sin datos, el bot **busca solo** titulares en
  medios paraguayos y cita cada uno; si no encuentra, te lo dice (no inventa).

**Tips:** decí solo hechos que quieras ver (el bot no agrega nada); nombrá el club («equipo: Olimpia») para el escudo;
nombrá la fuente. Lo que no confirmes en 12 h se descarta. Sin cupo gratis de Gemini te pide escribirlo.

## 3) Pedir una pieza por TEXTO
```
pedido: Olimpia campeón del Clausura 2026 | Ganó el 5 de diciembre | Es el título 49
formato: carrusel
equipo: Olimpia
fuente: APF
```
`formato:` puede ser `post`, `carrusel`, `dato` o `alerta`. Con `alerta` podés sumar `jugador:`, `estado: confirmado`,
`cifra: $7.5M`. También podés poner `link: https://…` (usa solo lo que dice esa nota) o empezar con `investigá: tema`.
Historias largas: `historia: tema | dato | dato | dato` · ver el banco: `historias`.

## 4) Mandar FOTOS y CAPTURAS
- **Foto con pie:** mandá la foto con `foto: olimpia | crédito: ABC Color` (o `foto: eduardo-delmas` para un jugador).
  Si no ponés el pie, el bot pregunta de qué es: respondé `foto: olimpia`.
- **Captura de una noticia:** mandá la captura con la palabra `captura` o `noticia` de pie: el bot lee titular y datos, **reescribe**
  (no copia la redacción), cita el medio y te pide ✅ como en un audio.
- El bot a veces pregunta **«¿Tenés foto de X?»**: respondé con la foto. Sin foto usa escudo o ilustración, nunca la cara de otro.
- Ver qué fotos tenés y cuáles faltan: `fotos` (o `qué falta`).

## 5) Lo que el bot hace solo (sin que pidas nada)
Resultados y previas, noticias, «Legionarios del finde», «Números de la fecha», «¿Verdad o mentira?», «Tal día como hoy» y el
**monitoreo de medios paraguayos**: si 2 medios distintos cuentan un fichaje o rumor, arma solo la **Alerta de mercado**
(rumor «sin confirmar», con las fuentes reales). Tope: 2 piezas de monitoreo por día. Siempre te llegan para ✅/❌.
Para una pasada ya mismo escribí `monitoreo`.

## 6) Otros comandos
`gasto` (cuánto usó la IA hoy y 7 días) · `monitoreo` · `historias` · `fotos` · `botones` · `reabrir`.

## 7) Si algo no anda
- No responde: esperá ~10 min (se lee por tandas). Si pasa más, mirá Actions → bot en GitHub.
- «⚠️ No pude armar el pedido»: el mensaje dice qué falta (tema, un dato o una fuente).
- Más detalle técnico: `docs/PEDIDOS.md`, `docs/ALERTA.md`, `docs/MONITOREO.md`, `docs/FOTOS.md`.
