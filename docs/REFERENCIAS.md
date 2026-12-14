# Cuentas de referencia y qué hace el bot con ellas

Lista del editor (14-dic-2026) en `config/referencias.yaml`: 10 cuentas internacionales y 10 paraguayas.

**Reglas**
- No se scrapea Instagram (viola sus términos, no es gratis ni estable) ni se copia o republica contenido de terceros.
- Donde hay sitio público equivalente (D10, Versus, Tigo Sports, APF, ESPN, TNT Sports, The Analyst/Opta) ese sitio es fuente del
  monitoreo vía titulares públicos, siempre citando el medio y con la regla de 2 medios distintos.
- Portal Fútbol, 433 y BR Football quedan solo como referencia de formato hasta confirmar su dominio.

**Rumores de mercado** (estilo @fabriziorom, @entrefichajes): tema `rumores` en `config/paraguay.yaml`. Exige 2 medios, va rotulado
«rumor de mercado (sin confirmar)», el redactor tiene prohibido afirmarlo como hecho y el caption aclara que ningún club lo confirmó.
Si el titular ya dice «oficializó/presentó/confirmó», pasa a «fichajes».

**Qué rinde en esas cuentas y dónde está en el bot**
| Tipo | Pieza propia | Estado |
|---|---|---|
| Mercado y rumores | Monitoreo + rumor rotulado | Nuevo |
| Efemérides, curiosidades | «Tal día como hoy», «Verdad o mentira» | Existe (series) |
| Datos y números | «Números de la fecha» | Existe |
| Paraguayos en el exterior | «Legionarios del finde» | Existe |
| Récords / datos duros (@optajoe, @invictosomos) | «Récord del día» con dato verificado | Propuesto |
| Placa rápida de resultado (@433, @espnfutbol) | Post de resultado | Existe (POST_PARTIDO) |

Pendiente por ahora: «Récord del día» (necesita un banco de récords verificados con fuente).
