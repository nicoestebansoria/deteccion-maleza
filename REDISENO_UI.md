# Rediseño de la interfaz: tema oscuro + panel por pasos

Spec para implementar en `src/maleza/app.py` (PySide6). Antes de empezar, leer `CONTEXTO.md`.
Trabajar en la rama `dev`. Mockups de referencia: lienzo de Claude Design «Rediseño app Detección de malezas»
(propuesta A = base; de la propuesta B se toman la barra de resultados y el modo Básico/Avanzado).

## 0. Decisiones tomadas (2026-11-16)

Dos puntos del documento original quedaban abiertos entre el texto y los mockups visuales del lienzo. Se
resolvieron así, con el usuario, antes de empezar el paso 1:

- **Tema por defecto: grafito con acento azul**, no "B gris medio" como decía la versión original de este
  doc. El usuario vio las tres paletas (B, A, claro) y prefirió A (grafito) con el acento cambiado de verde
  a azul. La tabla de tokens de la sección 1.1 y el código ya reflejan esto (`THEMES["grafito"]` en
  `app.py`, `DEFAULT_THEME = "grafito"`). "B gris medio" y "claro" quedan como alternativas para el
  selector de tema (paso 8, todavía sin implementar).
  - Acento elegido: **`#7AA2F7`** ("Tokyo Night Blue"). Contraste WCAG sobre grafito: 7.44:1 (bg
    `#121212`), 6.62:1 (panel `#1E1E1E`), 5.70:1 (elevated `#2A2A2A`) — supera el mínimo de 4.6:1 que pide
    la sección 1.2. Se eligió entre varios azules accesibles porque es el más separado en matiz (H=221°)
    del azul que ya usa el mapa para la capa "verde sin detección" (`#56B4E9`, H=202°, sección 3): con un
    azul más parecido (p. ej. `#64B5F6`, H=207°, o cualquier tono "cian") el acento de la interfaz se podía
    confundir con esa capa del mapa. Texto sobre el acento: siempre oscuro (`on_accent: #121212`), porque
    blanco da apenas 2.5:1 sobre `#7AA2F7` (no pasa).
  - De paso, el control `#8A8F86` que proponía la sección 1.1 para el tema "claro" daba 2.88:1 sobre
    `elevated` (no llega a 3:1, WCAG 1.4.11). Se oscureció a `#7E8379` (3.38:1). El resto de "claro" no
    cambió.
- **Barra de resultados: franja fija arriba del mapa, no flotante.** El mockup de la propuesta B la dibuja
  superpuesta (`position: absolute`) sobre el mapa; el texto de la sección 2.6 pedía en cambio un QWidget
  hermano del mapa en el mismo `QVBoxLayout` (no superpuesto). Se eligió el texto: menor riesgo técnico
  (nunca puede quedar tapada por el `QWebEngineView`, no hay que reposicionarla a mano en cada resize) a
  cambio de no ser pixel-perfect con el mockup. Vale también para los controles de dibujo/capas que en los
  mockups aparecen flotando sobre el mapa: ya existen hoy como controles nativos de Leaflet (confirmado
  comparando con el mockup "Actual.dc.html" del lienzo), no hace falta superponer widgets Qt nuevos.

## 1. Alcance

**Cambia:** estilo (QSS/QPalette), organización del panel izquierdo, ubicación de los resultados, colores de las
capas de polígonos en el mapa.

**No cambia (no tocar):**
- La lógica: `Task`, hilos, debounce de 400 ms, caché de la máscara de verde, `polygonize_green`, detección.
- `prescripcion.py`, los formatos de export y `docs/prescripciones_monitores.md`. Los colores del mapa son solo
  de visualización y no deben llegar a ningún archivo exportado.
- Los nombres de los atributos de widgets (`self.s_conf`, `self.s_exg`, `self.c_orphans`, `self.apply_btn`,
  `self.rx_*`, `self.cards`, etc.): los handlers dependen de ellos. Mover widgets de layout, no recrearlos.
- Valores por defecto, rangos y tooltips de los sliders (vienen de `config.yaml`).
- Las pestañas Entrenamiento y Revisión (temporal): solo heredan el tema. (Nota 2026-11-16: están además
  ocultas a pedido del usuario, sin relación con este rediseño — ver CONTEXTO.md.)

## 2. Tema

### 2.1 Tokens

Definir los colores una sola vez (dict `THEMES`) y generar el QSS desde ahí. No dejar hex sueltos en el código.
Tema por defecto: **grafito (acento azul)**, ver decisión en la sección 0. Dejar **B (gris medio)** y
**claro** como alternativas.

| Token | grafito (default, acento elegido 2026-11-16) | B gris medio | claro | Uso |
|---|---|---|---|---|
| `bg` | `#121212` | `#262626` | `#F4F5F2` | Fondo de ventana |
| `panel` | `#1E1E1E` | `#303030` | `#FFFFFF` | Panel izquierdo, tarjetas |
| `elevated` | `#2A2A2A` | `#3B3B3B` | `#EEF0EC` | Headers de sección, inputs, hover |
| `text` | `#E6E6E6` | `#EDEDED` | `#1A1D1A` | Texto principal |
| `text2` | `#A3A3A3` | `#B3B3B3` | `#5B635B` | Ayudas, rótulos secundarios |
| `control` | `#808080` | `#8A8A8A` | `#7E8379` (corregido; ver sección 0) | Bordes de inputs, pista del slider, borde de checkbox |
| `accent` | `#7AA2F7` (ver sección 0; reemplaza el verde original) | `#8FD694` | `#2E7D32` | Botón primario, handle del slider, check, paso activo |
| `on_accent` | `#121212` | `#1A1A1A` | `#FFFFFF` | Texto sobre `accent` |
| `warn` | `#FFB74D` | `#FFB74D` | `#8A5300` | Reemplaza `#b26a00` |
| `error` | `#F28B82` | `#F28B82` | `#B71C1C` | Reemplaza `#c62828` |

Grises **neutros (R=G=B)** a propósito en `bg`/`panel`/`elevated`: un fondo teñido altera la percepción del
verde del ortomosaico (contraste simultáneo; criterio de ISO 12646 para evaluar imágenes). No agregar tinte
verde ni azul al fondo.

### 2.2 Contraste (verificado, WCAG 2.x)

Relaciones calculadas para todas las combinaciones de la tabla (recalculado 2026-11-16 para el acento azul
de grafito y el control corregido de claro; el resto, sin cambios):
- Texto `text` ≥ 9.5:1 y `text2` ≥ 5.3:1 sobre cualquier superficie de cada tema (mínimo exigido: 4.5:1).
- `accent`, `warn` y `error` ≥ 4.6:1 sobre cualquier superficie de su tema.
- `control` sobre `panel` y `elevated` ≥ 3:1 (mínimo para controles, WCAG 1.4.11). **No usar `#808080` como
  `control` en B:** sobre `elevated` de B (`#3B3B3B`) da 2.8:1 y no pasa (sí pasa en grafito, donde
  `elevated` es más oscuro: 3.6:1).
- La pista del slider **no** puede ser `elevated` sobre `panel` (≈1.3:1): usar `control`.

Si se agrega o cambia un color, recalcular con la fórmula de luminancia relativa de WCAG y anotar el valor acá.

### 2.3 Aplicación

- Mantener `app.setStyle("Fusion")`. Setear además un `QPalette` con los tokens (Window, Base, Text,
  Button, ButtonText, Highlight, HighlightedText, ToolTipBase, ToolTipText, PlaceholderText) para que los
  widgets que no cubre el QSS (popups de QComboBox, QTableWidget, scrollbars, QMessageBox) no queden claros.
- QSS a cubrir como mínimo: QWidget, QPushButton (normal / primario `#primary` / hover / pressed / disabled),
  QComboBox y su popup, QDoubleSpinBox, QSlider (groove `control`, sub-page `accent`, handle `accent`),
  QCheckBox::indicator (con tilde: ver nota de implementación más abajo), QProgressBar (chunk `accent`),
  QTableWidget y su header, QScrollBar, QToolTip, QTabWidget/QTabBar, QSplitter::handle.
  - **Nota de implementación (2026-11-16):** una vez que el QSS define `QCheckBox::indicator`, Qt deja de
    dibujar la tilde nativa; hay que darle una imagen propia. Probado: un `image: url(...)` con data URI
    en base64 **no** renderiza en Qt/PySide6 (aunque el mismo QSS con una ruta de archivo real sí). La
    implementación escribe un `.svg` chico al temp del sistema (uno por color de tilde) y lo referencia
    por ruta — ver `_check_svg_path` en `app.py`.
  - El handle de `QSlider` necesita `border: none` explícito en su regla de QSS además de `background`:
    sin eso, en algunos casos Qt sigue pintando el borde/relleno nativo (gris) en vez del `background`
    del stylesheet.
- Tipografía: nada por debajo de 9 pt en el panel (≈12 px); rótulos de sliders a 10 pt. La evidencia
  (Piepenbrock et al.) muestra que el texto claro sobre fondo oscuro pierde legibilidad sobre todo con letra chica.
- Foco visible: borde de 2 px `accent` en `:focus` para inputs y botones.
- Placeholder del mapa (`self.view.setHtml(...)` antes de abrir un orto): usar `bg` y `text2`, no `#777` sobre blanco.

### 2.4 Selector de tema

Nielsen Norman Group recomienda permitir elegir el modo, porque con visión normal el modo claro se lee mejor.
`ui.tema: grafito | gris | claro` en `config.yaml` (default `grafito`, paso 1 ya implementado) y un selector en
la barra superior (paso 8, todavía no implementado: hoy se lee una sola vez al abrir la app). Cambiar de tema
en caliente: regenerar QSS + QPalette y llamar `app.setStyleSheet` de nuevo.

## 3. Estructura de la ventana

```
┌ Barra superior ──────────────────────────────────────────────────────────┐
│ Detección de malezas │ [Detección] [Entrenamiento] [Revisión]  Modelo ▾ Tema ▾ │
├──────────────────────────┬───────────────────────────────────────────────┤
│ Orto: nombre · 5 cm/px · │ Barra de resultados: Lote · Con malezas ·     │
│ CRS            [Abrir…]  │ Sin malezas · % a aplicar                     │
│ ▸ 1 Área de trabajo  ✓   ├───────────────────────────────────────────────┤
│ ▾ 3 Ajustes  Sin aplicar │                                               │
│   (contenido)            │              Mapa (QWebEngineView)            │
│ ▸ 4 Prescripción         │                                               │
├──────────────────────────┤                                               │
│ Cambios sin aplicar [Aplicar ajustes]                                    │
└──────────────────────────┴───────────────────────────────────────────────┘
```

Nota (2026-11-16): la barra de resultados de este diagrama — su propia franja, no superpuesta al mapa — es
la que se implementa. Ver la decisión de la sección 0 (el mockup de la propuesta B la dibuja flotando sobre
el mapa; no es lo que se construye).

- Las pestañas Detección / Entrenamiento / Revisión pasan a la barra superior (puede seguir siendo un
  QTabWidget o un QStackedWidget con botones). El selector «Modelo» sale de su QGroupBox y va a la barra.
  (Nota: hoy el selector de modelo y las pestañas Entrenamiento/Revisión están ocultos a pedido del
  usuario, sin relación con el rediseño — ver CONTEXTO.md. Si siguen ocultos cuando se llegue a este paso,
  la barra superior lleva solo el nombre de la app, sin tabs ni selector de modelo.)
- Panel izquierdo: ancho inicial 400 px, mínimo 360 px (hoy `split.setSizes([420, 1080])` y mínimo 380).

### 3.1 Encabezado del ortomosaico

Reemplaza el grupo «1. Ortomosaico» en su parte de archivo: una fila compacta con el nombre del .tif (elidido),
debajo `Tamaño · Resolución · Bandas · CRS` en una sola línea `text2`, y el botón «Abrir…». Los avisos de
`self.ortho_msg` se muestran debajo en `warn`. `self.ortho_combo` puede quedar oculto si ya no se usa (la app
arranca vacía desde 2026-11-09); confirmar antes de borrarlo.

### 3.2 Secciones plegables (reemplazan los QGroupBox numerados)

Crear un widget `Section(QWidget)`:
- Header clickeable (QToolButton o QPushButton plano, alto ≥ 44 px) con: círculo de estado, número, título,
  badge de estado a la derecha y flecha ▸/▾.
- Contenido en un QWidget que se muestra/oculta. **Permitir varias secciones abiertas a la vez** (no acordeón
  exclusivo): el flujo es iterativo y hay que poder ver Ajustes y Prescripción juntos. (El mockup interactivo
  del lienzo abre una sola sección a la vez; se sigue el texto, no el mockup: un booleano de abierto/cerrado
  por sección, no un único índice.)
- Estado accesible: el texto del badge cambia, no solo el color.

Secciones y estados:

| # | Sección | Contenido (widgets existentes) | Estados del badge |
|---|---|---|---|
| 1 | Área de trabajo | `draw_btn`, `perim_btn`, `perim_clear`, `perim_lbl`, `lots_combo`, `clip_btn`, `clip_progress` | «Todo el orto» / «Perímetro: N lotes» / «Recorte dibujado» |
| 2 | Detección | `detect_btn`, `progress` | «Pendiente» / «Detectando…» / «Completa» |
| 3 | Ajustes de polígonos | ver 3.3 | «Sin aplicar» (`warn`) / «Aplicado» |
| 4 | Prescripción | ver 3.4 | «Pendiente» / «Generada» |

Al abrir un orto: abrir 1 y 2. Al terminar la detección: plegar 1 y 2, abrir 3. Al aplicar: dejar 3 abierta.
El estado «Sin aplicar» debe salir de la misma condición que hoy habilita `self.apply_btn`.

### 3.3 Ajustes: Básico / Avanzado

Control segmentado (dos QPushButton checkables en un QButtonGroup exclusivo) arriba de la sección.

- **Básico:** `s_conf`, `s_exg`, `c_orphans`.
- **Avanzado** (además de lo básico): `s_orphan_area`, `s_orphan_peak` (en un bloque con fondo `elevated`
  bajo `c_orphans`), y el subtítulo «Limpieza de falsos positivos» con `s_border`, `s_peak`, `s_area`, `c_keep`.
- Ocultar un slider no debe resetear su valor: siguen aplicando aunque estén ocultos.
  Si en Básico hay algún valor avanzado distinto del default de `config.yaml`, mostrar debajo
  «N ajustes avanzados modificados» en `text2`.
- Recordar el modo elegido en `ui.ajustes_modo` (o QSettings).

Nota (2026-11-16): esto reemplaza la agrupación por tipo de mancha (modelo / sin detección / avanzado) hecha
el 2026-11-16 en un commit previo al rediseño. Al implementar este paso, decidir con el usuario si el
Básico/Avanzado de B convive con esa agrupación por color (rojo/naranja) o la reemplaza del todo.

### 3.4 Prescripción

Orden: `s_buffer` → `c_grid` + `s_grid` → `heading_btn` + `heading_lbl` → `c_bg` → `rx_table` → unidad →
monitor + `rx_monitor_note` → subsección plegable «Agrandar manchones según la máquina» (`c_machine`,
`s_section`, `s_speed`, `s_delay`, `rx_patch_note`) → fila con «Generar» (primario) y «Exportar…» (secundario)
→ `rx_status`. No cambiar el texto de los monitores ni sus notas: vienen de `PROFILES`.

### 3.5 Pie fijo del panel

Fuera del QScrollArea, siempre visible: texto «Hay cambios sin aplicar» (`warn`, visible solo en ese estado)
y `self.apply_btn` como botón primario. Mantener `setEnabled` tal como está hoy.

### 3.6 Barra de resultados (reemplaza el grupo «5. Resultado»)

Una fila de 4 bloques **encima del mapa, no flotante** (decisión 2026-11-16, sección 0): un QWidget en un
QVBoxLayout junto con `self.view`, como hermano de layout, no superpuesto. Reusar `self.cards` (la clase
`Card` con nuevo estilo, sin el borde izquierdo de 6 px). Etiquetas: «Lote», «Con malezas», «Sin malezas»,
«A aplicar» (este último con fondo `accent` 15 % y texto `accent`). Números con dígitos tabulares.

`self.status` pasa a una línea `text2` debajo de la barra. La leyenda y `c_boxes` se mueven a la barra o a un
menú «Capas» a la derecha de la barra.

## 4. Colores de las capas en el mapa

**Decisión (2026-11-16, paso 7): no se cambia.** El usuario pidió terminar los pasos que quedaban del
rediseño dejando rojo/naranja como están. Esta sección queda como referencia de la propuesta que se
evaluó y no se adoptó, por si se retoma más adelante.

Hoy: rojo = detectado por el modelo, naranja = verde sin detección. Rojo/naranja se confunden con protanopia,
y el contorno rojo sobre vegetación verde es el par rojo-verde. Buscar dónde se definen en `mapa.py`.

Propuesta (paleta Okabe-Ito), **a validar sobre el orto real**:
- Modelo (`source` del modelo): borde `#CC79A7` 2 px continuo, relleno mismo color al 35–45 %.
- Verde sin detección (`source=exg`): borde `#56B4E9` 2 px **punteado** (`dashArray: "6 4"`), relleno 25–35 %.
- La diferencia de trazo (continuo/punteado) es obligatoria: no depender solo del color.
- Actualizar la leyenda de la app con los mismos colores y nombrando el trazo.
- Dejar los colores como constantes en `mapa.py` (o en `THEMES`) para poder volver atrás.
- La franja de color de las secciones de Ajustes (`section()` en `app.py`) imita los colores del mapa;
  como el mapa no cambió, tampoco hizo falta decidir nada ahí.

Validación: captura del mapa en zoom 18 y 21 sobre `viscon-rgb-orthophoto-recortado.tif`, revisada con un
simulador de daltonismo (protan, deutan, tritan). Si el púrpura se pierde sobre suelo desnudo, subir la opacidad
del relleno antes de cambiar el tono. Reportar el resultado al usuario; no darlo por validado sin que lo vea.

## 5. Orden de implementación

1. ✅ (2026-11-16) Tokens + QSS + QPalette (tema grafito, acento azul — ver decisión sección 0) sin tocar
   el layout. `THEMES`, `build_qss`, `build_palette`, `DEFAULT_THEME` en `app.py`; `ui.tema` en
   `config.yaml`. Los 3 botones principales (`detect_btn`, `apply_btn`, `rx_btn`) llevan
   `objectName("primary")`. Probado con capturas de la ventana reconstruida sin la app real (sliders,
   checkboxes con tilde, botones primarios, tabla, combos).
2. ✅ (2026-11-16) Barra superior y encabezado del orto. Como pestañas y modelo seguían ocultos (pedido
   aparte del usuario, sin relación con el rediseño) y el selector de tema es el paso 8, la barra
   quedó con solo el nombre de la app, como anticipaba la nota de la sección 3 — vacía del lado derecho
   por ahora, lista para sumar controles cuando corresponda. Además: se ocultó la tira de QTabWidget
   (un solo tab no aporta nada sin Entrenamiento/Revisión) y el encabezado del orto (3.1) pasó a una
   sola línea (`info_lbls` en un QHBoxLayout en vez de QFormLayout; mismos labels, mismas claves).
   Probado con capturas de la ventana reconstruida sin la app real.
3. ✅ (2026-11-16) Widget `Section` (clase nueva en `app.py`, junto a `Collapsible`) y migración de los
   grupos 1–4: `area_section` (antes "1. Ortomosaico", renombrada "Área de trabajo" como en la tabla de
   3.2), `detect_section`, `settings_box` y `rx_box` (estos dos ya existían con ese nombre; solo cambió
   de qué clase son). Ningún widget de adentro se recreó: `bl = box.body_layout` en vez de
   `bl = QVBoxLayout(box)`, el resto de cada bloque sin tocar. "5. Resultado" queda como QGroupBox (lo
   reemplaza la barra de resultados en el paso 6, no este paso).
   - Badges (`_refresh_sections`, junto a `_set_result_enabled`): de las mismas condiciones que ya
     existían (`self.lots`/`self.perim`, `self.det`, `self.progress.isVisible()`, `self.apply_btn.isEnabled()`,
     `self.rx`). Ajuste sobre la tabla original: la sección 3 agrega un tercer estado "Pendiente" (ni "sin
     aplicar" ni "aplicado" tiene sentido antes de detectar una vez; se notó recién al probarlo con datos).
   - Varias secciones abiertas a la vez: cada Section tiene su propio booleano (`_open`), no un acordeón
     exclusivo. Apertura automática: al abrir un orto (1 y 2); al terminar la detección (plegar 1 y 2,
     abrir 3). "Al aplicar: dejar 3 abierta" no necesitó código (nada la cierra).
   - Teclado: el encabezado es un QWidget con foco (Tab lo alcanza) que responde a click y a
     Enter/Espacio/Return, con el foco visible (QSS `:focus`). Probado con QTest (click y tecla).
   - Probado reconstruyendo la ventana sin la app real: estado inicial, las 4 secciones con datos
     simulados (circulo con tilde + badge), las 4 abiertas a la vez con el contenido (incluidas las
     franjas rojo/naranja de Ajustes, intactas), y el toggle por mouse y por teclado.
4. ✅ (2026-11-16) Básico/Avanzado en Ajustes. Decisión con el usuario (ver 3.3): el agrupamiento por
   color (rojo/naranja) queda igual, visible en los dos modos; el control segmentado (`btn_basico`,
   `btn_avanzado`, `QButtonGroup` exclusivo) solo decide si se ven `s_exg` y `s_border` — lo mismo que
   ocultaba el "Avanzado" plegable de ayer, que se reemplazó por este control. "N ajustes avanzados
   modificados" (`adv_note`, `_update_advanced_note`) compara contra los valores de `config.yaml` leídos
   al construir la UI. Modo recordado con `QSettings` (clave `ajustes_modo`; `app.setOrganizationName`
   agregado para que tenga una ruta fija), no en `config.yaml`: es una preferencia de UI, no una
   calibración. Ocultar un slider no le resetea el valor (es solo `setVisible`, confirmado con pruebas).
   Probado reconstruyendo la ventana sin la app real: toggle por click, nota con y sin modificaciones,
   persistencia entre dos ventanas.
5. ✅ (2026-11-16) Pie fijo con «Aplicar ajustes» (`_build_footer`). La pestaña Detección pasa a ser
   [QScrollArea con el panel, pie fijo] en un QVBoxLayout, en vez de que el QScrollArea sea directamente
   el contenido de la pestaña: así "Aplicar ajustes" y "Hay cambios sin aplicar" (`apply_warn`, nuevo)
   quedan siempre visibles, no se pierden al scrollear. apply_btn/apply_warn se siguen creando en
   "3. Ajustes" (`_build_detection_panel`, por el orden de construcción: `_set_result_enabled(False)`
   los necesita antes de que exista el pie) pero ya no se agregan a esa sección, sino al pie.
   Simplificación: el texto del botón ya no cambia a "Aplicar ajustes (hay cambios)" — lo avisa
   "Hay cambios sin aplicar" sin duplicarlo. setEnabled no cambió.
   Probado reconstruyendo la ventana chica a propósito (para forzar scroll): el pie queda fijo con el
   contenido scrolleado hasta "5. Resultado".
6. ✅ (2026-11-16) Barra de resultados sobre el mapa (`_build_results_bar`). Hermana de `self.view` en un
   panel derecho nuevo (antes `self.view` iba solo en el splitter), no superpuesta — como se decidió en
   la sección 0. Reemplaza al QGroupBox "5. Resultado": mismos `self.cards`/`self.status`/`self.c_boxes`
   y misma API (`Card.set`, etc.), self.results_bar.setEnabled(...) en vez de self.result_box. Etiquetas
   acortadas ("Lote", "Con malezas", "Sin malezas", "A aplicar") y la última con fondo/texto en acento
   (`Card(..., accent=True)`, reemplaza el borde izquierdo de 6 px). La leyenda y "Cajas del modelo" se
   movieron a la misma barra (no a un menú aparte, para no agregar un popup nuevo).
   Se probó "dígitos de ancho fijo" (OpenType `tnum`) para los números y se sacó: en el panel completo
   (no en una card aislada) el punto decimal dejaba de verse ("22 31 ha" en vez de "22.31 ha"), aunque
   el texto interno seguía bien — se confirmó agarrando el QLabel solo. No vale el riesgo de leer mal un
   número por una mejora cosmética menor; se dejó la fuente normal más `TextSelectableByMouse`.
   Probado reconstruyendo la ventana sin la app real: sin datos, con datos simulados y habilitado/
   deshabilitado.
7. ✅ (2026-11-16) Colores de capas en `mapa.py`: **sin cambios, a pedido del usuario** (rojo/naranja se
   quedan como están; no se adoptó la paleta Okabe-Ito ni el trazo punteado que proponía este doc). No
   se tocó `mapa.py` ni las franjas rojo/naranja de `section()` en Ajustes.
8. ✅ (2026-11-16) Selector de tema (`self.theme_combo`, en la barra superior: grafito / gris / claro).
   Cambia en caliente (`_set_theme`: regenera QSS + QPalette sobre la QApplication, sin reabrir la app)
   y guarda la elección en `config.yaml` (`_save_tema`): reemplaza solo el valor de `ui.tema` con una
   regex, no reescribe el archivo entero con pyyaml (perdería todos los comentarios). Si no hay orto
   cargado, también refresca el placeholder del mapa con el tema nuevo.
   Probado con un config.yaml de prueba (no el real): los tres temas cambian la ventana completa en
   vivo, y después del cambio el archivo de prueba solo difiere del original en el valor de `tema:` —
   el resto, comentarios incluidos, quedó idéntico.

Un commit por paso en `dev`. No mergear a `prod`.

**Bug encontrado después de cerrar los 8 pasos (2026-11-17):** el usuario abrió la app real y la vio
"completamente rota" — cada `QLabel`/`QWidget` sin fondo propio (título de sección, badge, chevron,
etc.) se pintaba con un recuadro opaco de `bg` encima del fondo `panel`/`elevated` del contenedor, por
la regla general `QWidget {background: ...}` del paso 1. Se notó recién ahora porque hace falta un
contenedor con un tono *distinto* al fondo general detrás de texto suelto para que se vea (apareció con
`sectionHeader`/`appHeader`, que son de los pasos 2 y 3). Arreglo: sacar `background` de esa regla
general (el fondo de la ventana ya lo da `QMainWindow`, y cada contenedor con tono propio tiene su
regla por nombre). Confirmado con capturas en grafito y claro, con y sin datos en la barra de
resultados, con el panel completo de Ajustes abierto.

**Otro del paso 1 (2026-11-17):** el QSS dejaba las barras de progreso de 6 px con el texto transparente,
así que no se leía "Reproyectando el ortomosaico a UTM… 37 %" ni "Detectando… tile 12/40". Pasó a 20 px con
el texto en `text` y el relleno en un token nuevo, `progress` (el acento mezclado hacia `elevated` hasta que el
texto encima llegue a 4.5:1: 4.59 / 4.57 / 4.66 en grafito / gris / claro).

## 6. Criterios de aceptación

Estado al cerrar los 8 pasos (2026-11-16). Lo marcado como hecho se probó reconstruyendo la ventana sin
la app real (capturas, QTest) y mirando la app real abierta para los pasos 1 a 5; **nadie corrió todavía
un detect → aplicar → generar prescripción → exportar de punta a punta en la app real** con estos
cambios, así que el primer ítem queda pendiente de esa prueba.

- [ ] El flujo completo funciona igual que antes: abrir orto → recorte dibujado y por perímetro → detectar →
      mover sliders → aplicar → generar prescripción → exportar. Mismos resultados numéricos que antes del cambio
      con los mismos ajustes. **Sin probar de punta a punta en la app real; no se tocó la lógica, solo la UI.**
- [x] Ningún hex suelto fuera de `THEMES` (y las constantes de capas del mapa): las únicas excepciones son
      los dos `section("...", "#ff2d2d"/"#ff8c00", ...)` de Ajustes, que a propósito repiten los colores
      de `mapa.py` (de antes del rediseño, sin tocar por el paso 7).
- [x] Popups de combos, tabla de dosis, scrollbars, tooltips y QMessageBox respetan el tema: probado en los
      tres temas (grafito/gris/claro) con capturas y QPalette aplicada a nivel QApplication.
- [x] Los sliders ocultos en Básico conservan su valor y se aplican (confirmado con pruebas).
- [x] Varias secciones pueden estar abiertas a la vez; los badges reflejan el estado real.
- [x] Teclado: Tab recorre los headers de sección y los controles; Enter/Espacio pliega y despliega
      (probado con QTest en el encabezado de Section).
- [x] Las capas del mapa se distinguen por trazo además de por color: **no aplica** — el paso 7 no cambió
      los colores de las capas (decisión del usuario), siguen siendo solo color (rojo/naranja).
- [ ] `outputs/app.log` sin errores nuevos al abrir con `abrir_app.bat`: se abrió con `python -m maleza app`
      (consola visible, no el .bat) en los pasos 1 a 5 y no tiró errores; no se repitió para 6-8 ni se
      revisó específicamente `outputs/app.log`.

## 7. Fuentes del criterio de diseño

- Polaridad y legibilidad: Piepenbrock, Mayr & Buchner (2013), *Human Factors*, doi:10.1177/0018720813515509;
  Piepenbrock et al. (2014), *Ergonomics*, doi:10.1080/00140139.2014.948496.
- Elegir modo: Budiu, R. (2020), *Dark Mode vs. Light Mode*, Nielsen Norman Group.
- Superficies grises y acentos desaturados: Material Design, *Dark theme* (m2.material.io/design/color/dark-theme).
- Entorno neutro para evaluar imágenes: darktable, *color assessment* (ISO 12646).
- Contraste: WCAG 2.1, 1.4.3 (texto 4.5:1) y 1.4.11 (controles 3:1).
- Daltonismo: paleta Okabe & Ito (2008).
- Mostrar lo avanzado bajo demanda y límites del asistente paso a paso: Nielsen Norman Group,
  *Progressive Disclosure* y *Wizards*. Es recomendación de expertos, no resultado de experimentos controlados.

## 8. Etapa 3: pulido "profesional" (2026-11-29)

El usuario seguía viendo la app poco profesional (además del mapa trabado, resuelto en las etapas 1 y 2). Se
armaron dos maquetas en un lienzo de Claude Design («Rediseño app malezas — etapa 3»): **A · Refinada** (misma
estructura, pulida) y **B · Mapa protagonista** (paneles flotando sobre el mapa). El usuario eligió **A**. Se mantuvo el
tema grafito con acento azul de la sección 0. Cambios (todos de UI; la lógica, los nombres de widgets y los valores
no cambiaron):

- **Tipografía Inter** (`assets/fonts/Inter.ttf`, SIL OFL, licencia al lado), cargada en `main()` y embebida en la
  página del mapa: la misma letra en Windows, Mac y Linux. Con Inter, los dígitos tabulares (`tnum`) de las tarjetas
  ya no se comen el punto decimal (lo que pasaba con Segoe UI, sección 5 paso 6).
- **Íconos** propios en SVG (`iconos.py`), pintados con los colores del tema y repintados al cambiarlo (`_apply_icons`).
- **Barra superior**: chip con el orto abierto (nombre · resolución · tamaño · CRS, antes una fila en el paso 1),
  botón «Abrir ortomosaico» (`open_btn`) y menú de configuración (engranaje) con Tema y «Empezar de cero» (antes un
  combo de tema en la barra y un botón ancho en el pie). `ortho_combo` sigue siendo la fuente de verdad, oculto.
- **Pantalla de inicio** sin orto (`right_stack` página 0): abrir, arrastrar un .tif a la ventana (`dropEvent`; el
  mapa no acepta drops para no navegar al archivo) y **recientes** (QSettings `recientes`, los últimos 5 que existen).
- **Pasos**: una línea de resumen debajo del título (`Section.set_summary`: «1146 detecciones · modelo v4», «751
  polígonos», «506 zonas»), borde del acento en el paso abierto, badge solo para «Sin aplicar» y «Generada».
- **Ajustes**: rótulos que dicen qué hacen («Intensidad de verde mínima»; el «pico 2G−R−B» pasó al tooltip), unidad
  en el valor (recuadro `valueChip`), muestra de color en el título del grupo en vez de la franja lateral, e
  interruptor (`QCheckBox#switch`) para «Verde sin detección».
- **Pie**: «● Cambios sin aplicar» + «Aplicar ajustes» a la derecha.
- **Resultados**: cuatro tarjetas del mismo ancho, número grande + unidad chica, barra de proporción en «A aplicar»;
  «Con malezas» pasa a «Zona de aplicación» con la prescripción generada. Lo técnico («751 polígonos de 1146
  detecciones…», «Hectáreas según…») va en una línea de estado debajo del mapa.
- **Mapa**: controles oscuros, botón «Capas» con texto y una **leyenda** con muestras de color de lo que hay en el mapa,
  con la casilla «Mostrar cajas del modelo» (avisa a la app con `CAJAS:`; `c_boxes` queda oculta salvo con el mapa de
  respaldo de Leaflet, que no tiene leyenda).
- **Prescripción** en tres bloques: Zonas (margen, interruptor de grilla, tamaño, pasada), Dosis (filas con muestra de
  color, campo y hectáreas; reemplazan la QTableWidget con los campos cortados, `rx_table` queda como `_DoseTable` con
  la misma API) con la unidad al lado del título, y Monitor (combo + nota en un recuadro). «Agrandar manchones chicos»
  es un interruptor y sus tres ajustes se ven solo prendido (ocultos conservan el valor). «Generar» y «Exportar…» en
  una fila.
- Panel izquierdo de 420 px (mínimo 400): con 380 los controles de la derecha se cortaban al aparecer el scroll.

Probado en la app real con el recorte del Lote 28: capturas en grafito y claro, la prueba de punta a punta del mapa
(detección, tooltip, cajas, flecha, prescripción, edición de celda, recorte dibujado, sin errores de JS, 60 cuadros/s)
y una prueba de las interacciones nuevas (soltar un .tif, leyenda → cajas, tema desde el menú, empezar de cero,
recientes). No se probó el tema «gris» con capturas ni una pantalla chica (< 1366 px de ancho).
