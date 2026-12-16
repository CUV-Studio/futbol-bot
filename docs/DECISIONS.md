# Decisiones y desvíos respecto del SPEC v2.0

1. **Modo gratis por defecto (pedido del usuario, 13/12/2026).** Se agregaron interfaces intercambiables por variable:
   - Datos: `SPORTS_PROVIDER` = `thesportsdb` (por defecto, gratis) | `apifootball`. TheSportsDB se adapta al formato
     de API-Football, así los pilares no cambian.
   - IA: `LLM_PROVIDER` = `gemini` (gratis) | `claude` | `template` (sin IA). Las noticias necesitan IA (filtro de relevancia).
   - Imágenes: `MEDIA_HOST` = `github` (rama `bot-media` + raw.githubusercontent.com) | `cloudinary`. La limpieza
     diaria reescribe la rama `bot-media` como huérfana para que el repo no crezca.
2. **Claves de historia** `HIST:{topic_key}:{fecha}` (el SPEC decía `HIST:{topic_key}`): con la clave fija, un tema
   nunca podría volver a salir aunque pasen los 60 días de bloqueo.
3. **Jornada** `JORNADA:{liga}:{fecha}:{id del primer partido}` en vez de un contador `{n}`, para que sea estable entre runs.
4. **Clasificación y dedupe semántico de noticias en una sola llamada** al modelo barato (ahorra la mitad de llamadas).
5. **Previas individuales solo para partidos `high`** (configurable con `previa.include_normal`), para no gastar el tope diario.
6. **Equipos prioritarios por nombre** (`high_priority_teams`), para no depender de los IDs de un proveedor.
7. **Claude**: `claude-haiku-5-5` (filtro, effort `low`) y `claude-sonnet-5-5` (redactor, effort `medium`, con
   fallback del servidor ante rechazos), salida estructurada con `messages.parse` y prompt caching del system prompt.
8. **Propuestas de historias por IA** cuando el banco se agota: en la v1 solo se avisa por Telegram para que agregues
   temas verificados (no se generan borradores automáticos).
10. **Estrategia 100k:** se incorporaron los cambios 1 a 5 (legionarios, tope con calentamiento, 3 temas visuales,
    CTA rotativa, reporte semanal). El 6 (Reels automáticos) queda para la fase 2. El pilar de legionarios usa el
    último partido del club de cada jugador (`eventslast` / `fixtures?team&last=1`) y busca su apellido en los goles.
9. **Repo privado al crearse**: desde la herramienta que lo creó solo se pueden crear repos privados; hay que pasarlo
   a público a mano (ver README, paso 1).
11. **Token de Página en vez de usuario del sistema** (13-dic-2026): el portfolio comercial no permite crear usuarios
    del sistema. El workflow `meta-setup` canjea un token corto por uno largo y saca el token de Página (no caduca).
    Los valores salen solo por Telegram y los logs se enmascaran con `::add-mask::`. El bot lee `META_ACCESS_TOKEN`,
    y si no está usa `META_SYSTEM_USER_TOKEN`. `meta-token-check` avisa cada lunes.
12. **Fotos y escudos** (13-dic-2026):
    - **Fotos:** solo con licencia libre de Wikimedia Commons (CC0, dominio público, CC BY o CC BY-SA, nunca NC ni ND).
      La persona se busca en Wikidata, tiene que ser futbolista o entrenador y su nombre tiene que coincidir. Se les
      aplica un duotono verde propio y siempre llevan el crédito "Foto: autor / licencia · Wikimedia Commons" en el slide.
    - **Escudos:** salen de TheSportsDB y se usan sin modificar, solo para identificar al club. Es un uso tolerado, no
      una licencia.
    - Si no hay foto ni escudo, se usa el fondo propio. Para apagarlo: variable `PHOTOS=false`.
    - Nunca se usan fotos de agencias o diarios (Getty, AFP, ABC, etc.).

13. **Fuente de datos (13-dic-2026).** `SPORTS_PROVIDER=auto`: API-Football (cuenta Free) si existe `API_FOOTBALL_KEY`, con TheSportsDB de respaldo. ESPN quedó implementado pero responde 403 a los servidores de GitHub; no se intenta esquivar ese bloqueo.

14. **Pedidos a demanda (13-dic-2026).** Workflow `pedido` (formulario, reutiliza `bot.yml` con `workflow_call`) y
    mensaje `pedido: tema | dato` al bot de Telegram (se lee con el mismo `getUpdates` de las aprobaciones, solo
    desde `TELEGRAM_CHAT_ID`). Se arma como `HISTORIA_DATO` con `data.pedido=true`: solo con los datos del editor o
    el texto de un link; la IA se valida contra esos datos (números y nombres) y, si no pasa, se usa la plantilla.
    Siempre pide aprobación, aunque `PUBLISH_MODE=auto`. Historias 9:16 de IG: pendiente.
    Audios: la nota de voz se manda a Gemini (gratis, mismo `GEMINI_API_KEY`) que devuelve transcripción + pedido
    estructurado; el bot responde "Entendí: …" y solo arma la pieza con "✅ pedido #código" (doble confirmación,
    porque la transcripción puede fallar). Sin cupo o sin clave, pide que lo escriba.
    Fotos por Telegram: se guardan en la rama `bot-state` (`fotos/<carpeta>/` + `.txt` de crédito), nunca en `main`;
    `Visuals` las lee junto con `assets/fotos/`. Solo JPEG/PNG (se verifica la firma del archivo), hasta 10 MB.

15. **Más fotos, solo legales (14-dic-2026).** El usuario rechazó una pieza por falta de fotos y pidió usar fotos de
    internet con derechos de autor. NO se implementa: bajar y republicar fotos protegidas (o hacer fotomontajes con
    IA a partir de ellas, que además muestran como real algo que no pasó) es infracción y arriesga la cuenta; Instagram
    saca de recomendaciones a las cuentas que suben trabajo ajeno. En su lugar se amplió la cobertura legal:
    - **Openverse** (`PhotoFinder.openverse`, sin clave): CC BY, CC BY-SA, CC0 y dominio público de Flickr y otras
      fuentes; nunca NC ni ND; exige autor; el crédito dice la fuente real ("Foto: autor / CC BY 2.0 · Flickr").
      Suma resultados a `search_backgrounds` cuando Commons no alcanza.
    - **Personas**: Wikidata P18 → categoría de Commons de esa persona (P373) → Openverse solo si el título o las
      etiquetas traen el nombre completo y hablan de fútbol. Sin coincidencia exacta, sin foto de persona.
    - **Ilustración conceptual** (`templates/arte.html`, escena `protagonista`): silueta SIN rostro, dibujada desde cero,
      con camiseta lisa en los colores del club (`render.colores_clubes`), rotulada "ILUSTRACIÓN CONCEPTUAL". Sin
      escudos ni marcas, sin IA externa. Se usa en fichajes, declaraciones y legionarios cuando no hay foto libre.
    - **Medición**: workflow manual `fotos-cobertura` (`python -m bot fotos-cobertura`) cuenta cuántas piezas
      recientes habrían ganado foto con las fuentes actuales.
    - El editor puede mandar fotos propias o con permiso por Telegram (pie `foto: equipo | crédito: X`).

16. **Mejoras del análisis Pareto (15-dic-2026).** Tres arreglos chicos sobre fallas medidas en `bot-state`:
    - **Validador que repara la forma** (`ai/validators.repair_piece`): un gancho de más de 120 caracteres se recorta en
      el último fin de oración (o palabra) y lo recortado pasa a la línea siguiente; los hashtags de más se quitan; los
      sustantivos comunes que abren frase («Definición») no cuentan como nombres. Cifras, nombres inventados y texto de
      relleno NO se reparan: siguen invalidando la pieza. Se apaga con `ai.reparar_forma: false`.
    - **Noticias livianas** (`news.prefilter`, `max_classify_per_day: 30`, `max_age_hours: 6`): antes de la IA, el
      clasificador por palabras clave descarta lo que no nombra Paraguay, grandes o legionarios ni es fichaje/lesión/
      resultado; hay un tope diario de noticias que van a la IA (antes ~70/día para 1 publicada) y la noticia vive 6 h
      en cola (el 60 % de los descartes era «caducado en cola»).
    - **Listas con fuente** (`pedido.build_candidate`): un pedido de lista/ranking sin `fuente:`, sin `link:` y sin
      titulares encontrados no se arma; el bot explica cómo sumar la fuente.

## 16-dic-2026: ritmo, horario y monitoreo
- Cuenta activa de 08:00 a 22:00 (planner.active_hours_py). Fuera de ese horario, incluida la madrugada, solo salen piezas de
  prioridad >= 85 (noticias grandes, resultados, pedidos) y siempre con tu ✅ por Telegram.
- Tope diario 6 (días 0-13) → 8 (desde el día 14) → 10 en días de partido grande. Antes era 3, pero los pedidos lo saltaban.
- Tope de noticias a la IA: 120/día (antes 30) repartido: hasta el 20 % de 00:00 a 08:00. Con 30 se agotaba de madrugada.
- Monitoreo PY: 5 pasadas (08, 11, 14, 17, 20) y hasta 3 propuestas/día. Filtro anti-ruido en config/paraguay.yaml (`filtro`):
  titulares de policía, clima o política se descartan; clubes con nombre ambiguo (Nacional, Libertad…) piden contexto de fútbol.
