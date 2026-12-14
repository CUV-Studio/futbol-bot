# Alerta de mercado

Pieza de un solo slide para fichajes y rumores: cifra enorme arriba, protagonista al centro sobre billetes dibujados
(SVG propio), escudo del club interesado detrás (el que ya usa el bot, sin modificar) y una caja «MERCADO DE PASES» con
el titular y la palabra clave resaltada. Identidad Cancha Sur; no copia logos, colores ni fondos de otras cuentas.

## Cómo pedirla (Telegram, audio o Actions → pedido)
```
pedido: Olimpia rechazó una oferta del Grupo City por Eduardo Delmás | La oferta rondaba los 7.500.000$
formato: alerta
equipo: Olimpia
fuente: ABC Color, Última Hora
```
Opciones propias: `estado: confirmado` (por defecto es rumor), `cifra: $7.5M` (si no, se lee del monto del texto),
`jugador: Nombre Apellido` (si no, se toma el primer nombre de persona del texto) y `clave: interesado` (palabra resaltada).

## Reglas
- Un **rumor** exige **2 fuentes** distintas y sale rotulado «SIN CONFIRMAR» (en la pieza y en el caption). Lo confirmado
  exige 1 fuente. El caption cierra con «Vía: <medios reales>».
- La cifra sale solo de un monto que está en el texto (nunca se inventa); sin monto, la pieza no lleva cifra y el
  protagonista ocupa más lugar.
- Protagonista, en orden: foto que mandaste (carpeta `fotos/<nombre-apellido>/`, con el fondo recortado gratis) → foto
  libre exacta (Wikidata) → silueta «Ilustración conceptual» con colores del club. Sin foto, el bot pregunta «¿Tenés foto
  de X?». No hay montajes con camisetas de otro club ni fotos generadas.
- Recorte de fondo (`media/cutout.py`): usa `rembg` si está instalado; si no, una máscara simple que borra el fondo liso
  conectado al borde. Si el fondo es complejo no recorta y la foto va enmarcada. El crédito dice «recortada».
