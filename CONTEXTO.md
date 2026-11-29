# Contexto del proyecto (para retomar)

Última actualización: 2026-11-19 (detección por NDVI para ortos multiespectrales; mapa sin recargas).

## Qué es

Porte local del notebook de Colab de detección de malezas en ortomosaicos de dron
(`legacy/yolo_limpio.py`). Detecta con YOLOv8, poligoniza y exporta. Tiene una app de escritorio PySide6 (antes era Streamlit; esa versión quedó en
`legacy/app_streamlit.py`).
Ver [README.md](README.md) para instalación y uso.

Skills de Claude Code del proyecto (2026-11-16) en `.claude/skills/`: `abrir-app`, `verificar-prescripcion` (script
que controla una salida `<lote>_<monitor>` contra su perfil), `calibrar` (script que ubica la config actual en
`calibracion.csv`), `revisar-orto-nuevo` (pipeline de la app sin UI + recortes para revisar a ojo), `reentrenar` y
`actualizar-contexto`.

**Rediseño de la interfaz (2026-11-16), completo:** spec en [REDISENO_UI.md](REDISENO_UI.md) (tema oscuro +
panel por pasos), 8 pasos, un commit por paso en `dev`. Resumen:
1. Tokens + QSS + QPalette; tema **grafito con acento azul `#7AA2F7`**, elegido por el usuario entre varias
   opciones con contraste WCAG verificado (sección 0 del doc).
2. Barra superior (con solo el nombre de la app: pestañas y modelo siguen ocultos, sin relación con el
   rediseño) y el encabezado del orto en una sola línea.
3. Secciones plegables (`Section` en app.py): los 4 grupos numerados del panel izquierdo (Área de
   trabajo, Detección, Ajustes de polígonos, Prescripción) con círculo de estado, badge de texto y
   flecha; varias pueden estar abiertas a la vez. Se abren/pliegan solas al abrir un orto y al terminar
   de detectar.
4. Básico/Avanzado en Ajustes: control segmentado arriba de la sección que solo esconde ExG y el borde
   (reemplaza al "Avanzado" plegable de ayer). El agrupamiento rojo/naranja sigue visible en los dos
   modos, a pedido del usuario. Modo recordado con QSettings (no en config.yaml).
5. Pie fijo con "Aplicar ajustes" y "Hay cambios sin aplicar": queda fuera del scroll del panel, siempre
   visible. El botón ya no cambia de texto al haber cambios (lo avisa el nuevo texto de al lado).
   Debajo, desde 2026-11-18, "Empezar de cero (otro ortomosaico)" (`reset_session`): sin reiniciar la app,
   descarga orto, perímetro, detección, prescripción, celdas editadas, flecha de la pasada y cachés de esos
   archivos. Conserva ajustes y modelos cargados; no borra nada del disco. Sube `self._session` y `run` descarta
   lo que termine en segundo plano de la sesión anterior. No se puede usar mientras corre una detección, una
   reproyección o un recorte (avisa). Reemplazó a un botón que relanzaba el proceso, a pedido del usuario.
6. Barra de resultados (`self.cards`/`self.status`/`self.c_boxes`) arriba del mapa, hermana de
   `self.view` (no superpuesta), en vez del QGroupBox "5. Resultado". Etiquetas más cortas y "A aplicar"
   resaltada con el acento. Se probaron números con dígitos de ancho fijo (OpenType `tnum`) y se
   sacaron: en el panel completo el punto decimal dejaba de verse.
7. Colores de capas del mapa: **sin cambios**, a pedido del usuario (quedan rojo/naranja; no se adoptó
   la paleta Okabe-Ito que proponía el doc).
8. Selector de tema (grafito/gris/claro) en la barra superior, cambia en caliente y guarda la elección
   en `config.yaml` (reemplaza solo el valor de `ui.tema`, sin tocar los comentarios del archivo).

**Pendiente real:** nadie corrió todavía un detect → aplicar → generar prescripción → exportar de punta a
punta en la app real con estos 8 pasos aplicados (si se tocó la lógica, fue solo para quitar un texto
duplicado en apply_btn; nada del pipeline). Antes de dar el rediseño por cerrado, probarlo así.

**Bug grave encontrado y arreglado (2026-11-17):** al abrir la app real después del commit de los
8 pasos, se veía "completamente rota": cada texto suelto (títulos de sección, badges, flechas) tenía un
recuadro opaco tapando el fondo del contenedor. Causa: la regla general `QWidget {background: ...}`
del tema (paso 1) le pintaba un fondo propio a todo widget sin uno explícito, sobre cualquier contenedor
de otro tono detrás. Solo se notaba donde había texto suelto sobre un contenedor con tono distinto al
fondo general — no existía antes del paso 2/3. Arreglado sacando `background` de esa regla; ver
REDISENO_UI.md para el detalle. Confirmado con capturas, pero **todavía no se volvió a abrir la app real**
después de este arreglo puntual — haría falta reabrirla para confirmarlo a ojo una vez más.

## Entorno

- Venv con uv (`.venv`, Python 3.12). Torch en CPU: no hay CUDA (Intel Ultra 7 155H + Arc iGPU).
- GPU (2026-11-29): extras excluyentes `cpu` / `cuda` en pyproject (cuda = índice `pytorch-cu130`, torch
  2.14.1+cu130; cpu = PyPI, torch 2.15). `abrir_app.bat` detecta `nvidia-smi` y corre `uv sync --extra cuda|cpu`
  antes de abrir; si el sync falla (sin internet o entrenamiento corriendo) abre igual. Probado en una PC con
  RTX 3070 (driver 591.74, CUDA 13.1): ~40 ms/tile de 1024 px en GPU contra ~1.1 s en CPU. `uv run` sin
  `--extra cuda` vuelve torch a CPU.
- Abrir la app: doble click en `abrir_app.bat`, o `.venv/Scripts/python -m maleza app`.
  El .bat usa pythonw (sin consola) y los mensajes van a `outputs/app.log`.
  Mientras corre un entrenamiento, `uv run` falla porque Windows bloquea `maleza.exe`: usar
  `uv run --no-sync` o el python del venv.
- `src/maleza/__init__.py` borra PROJ_LIB/GDAL_DATA de MapWinGIS (rompían rasterio).
  Si un script no importa `maleza` primero, aparecen errores de DLL de MapWinGIS.
- Repo público: https://github.com/nicoestebansoria/deteccion-maleza. Ramas: `dev` (donde se hacen las mejoras),
  `prod` (versión definitiva) y `main` (backup). De las corridas solo se versiona `runs/v4/weights/best.pt`; `data/`,
  `outputs/` y los zips quedan fuera del repo.

## Datos

- Ortomosaico de prueba: `data/orthos/viscon-rgb-orthophoto-recortado.tif`. Es 14151x9494, RGBA,
  EPSG:32720, 5 cm/px y el lote está en barbecho.
- `data/tiles`: 120 tiles reales + `tiles_metadata.json`, más 146 `tile_aug_*` viejos que se ignoran.
  `data/labels`: etiquetas actuales. `data/labels_backup_pre_revision`: copia de respaldo.
- En la raíz quedan tiles.zip y dos zips de labels, que se pueden borrar.

## Modelo

- **v4** (`runs/v4/weights/best.pt`) es el predeterminado en `config.yaml`. El v3 de Colab no está acá.
  - Entrenamiento: desde COCO, 114 épocas en 6.1 h, con corte anticipado. La mejor época fue la 84.
  - Validación con split espacial: P 0.71, R 0.52, mAP50 0.61, mAP50-95 0.24.
  - La validación es chica (21 tiles, 86 cajas): las métricas son ruidosas. El punto débil es el recall.
- Hallazgo: las etiquetas mezclan criterios. La mayoría son plantas individuales (mediana de 1.7 m
  de lado), pero hay 108 cajas que encierran un manchón entero, de más de 5 m y hasta 51 m. Por eso
  el modelo detecta los manchones grandes en partes. Pendiente: unificar el criterio de etiquetado.

## Multiespectral (2026-11-19)

- Uso previsto por el usuario: detección **verde sobre verde** (maleza en cultivo). El NDVI se usa **solo en
  vuelos multiespectrales**; los vuelos RGB siguen con el método actual (pedido del usuario, 2026-11-19).
- Ortos: ortomosaico_2/3/4 (`Desktop/Deteccion de malezas/ortomosaicos`; Green, Red, Red edge, NIR, Alpha;
  float32; ~4.5 cm; EPSG:32721) y el de ODM de Visconti (`Desktop/Vuelos Dron/Task-of-2026-06-17T141614987Z-
  orthophoto.tif`; Red, Green, NIR, RedEdge; uint16; 5 cm; EPSG:32720; mismo vuelo y campo que
  `viscon-rgb`). Los cuatro son barbecho/rastrojo: **ninguno tiene cultivo**. Para verde sobre verde falta un
  vuelo multiespectral sobre un lote sembrado, y etiquetarlo.
- En o2/o3/o4 el suelo da NDVI ~0.23-0.25 (en Visconti 0.15-0.17) y los valores son muy bajos (mediana ~0.002):
  probable calibración radiométrica distinta. Un umbral fijo de NDVI puede no servir entre ortos.
- Prueba en Visconti contra las 936 cajas de `data/labels` llevadas por coordenadas (recall = la caja tiene al
  menos 0.01 m² detectados; no es el criterio de `maleza calibrar`). Alineación global MS vs RGB: 0 m medido a
  0.25 m, pero en los recortes varias plantas quedan ~0.5 m al lado de la mancha: puede haber desfasajes locales.
  - Polígonos RGB guardados (`outputs/viscon.../malezas_poligonos.gpkg`): recall 0.79, 1676 manchas fuera de
    etiquetas.
  - NDVI con la limpieza de `green_components` (motas 0.04 m², cierre 0.3 m), sin modelo: NDVI > 0.30, pico >=
    0.30, área >= 0.1 m² → recall 0.79 y 1624 manchas fuera de etiquetas. Subir el área mínima a 0.25 m² baja el
    recall a 0.58 y el pico a 0.50 lo baja a 0.55: en el MS las malezas quedan chicas.
  - Lo de fuera de etiquetas: casi todo el **área** son franjas de borde del campo (cientos a miles de m²), que
    hay que cortar con el perímetro como hace la app. Las manchas chicas con pico >= 0.50 son en su mayoría
    plantas reales sin etiquetar; entre 0.45 y 0.50 hay de todo.
- Scripts de la prueba: en el scratchpad de la sesión (no en el repo).
- **En la app (2026-11-19, a pedido del usuario):** `multiespectral.py`. Un orto es multiespectral si sus bandas
  se llaman Red y NIR (`is_multispectral`, por la descripción de la banda). Entonces:
  - "Detectar" no usa el modelo: `ndvi_components` (NDVI > `multiespectral.ndvi_threshold`, motas, cierre de
    0.3 m) y `polygonize_ndvi` (área >= `ndvi_min_area_m2`, pico >= `ndvi_min_peak`). Polígonos con source
    "ndvi" (rojo en el mapa). Ajustes: "Umbral de vegetación (NDVI)" y "NDVI mínimo de la mancha"; se ocultan los
    del modelo, los de sin detección y el ExG (`MainWindow._apply_kind`). Área mínima y borde se comparten.
  - Recorte y copia en UTM conservan todas las bandas con sus nombres (`lote._open_rgba` con `src`,
    `data_bands`); antes guardaban solo las 3 primeras y se perdía el NIR. `is_fresh` descarta un recorte viejo de 3
    bandas de un orto multiespectral. Los RGB se escriben igual que antes.
  - Mapa: falso color NIR-Rojo-Verde, estirado por banda (`display_bands`, `mapa.stretch_8bit`), en la vista
    previa y en las teselas. La vegetación sale roja.
  - Memoria: NDVI en int16 y lectura por bloques. Borrar las motas sobre el orto entero llegaba a 17 GB en
    ortomosaico_4 (OpenCV con millones de motas); por franjas con margen (`_remove_specks`) da el mismo resultado
    píxel a píxel y el pico bajó a 4.8 GB. ortomosaico_4 entero: 100 s. Visconti entero: 25 s, 2457 manchas.
  - ortomosaico_4 entero da 8.3 ha: casi todo es la vegetación de los bordes y de la esquina sudeste (NDVI alto
    real); el interior del lote está por debajo de 0.30. Recortar por el perímetro del lote.
  - Pendiente: probarlo en la app con el usuario, y con cultivo (verde sobre verde) el NDVI solo no alcanza.

## Pipeline actual de la app

Ventana Qt: panel izquierdo con pestaña Detección y mapa MapLibre GL (antes Leaflet/folium, ver abajo) en un
QWebEngineView a la derecha. Interfaz pulida en la etapa 3 (2026-11-29, REDISENO_UI.md sección 8): letra Inter
incluida, íconos propios (`iconos.py`), barra superior con el orto y menú de configuración, pantalla de inicio con
recientes y arrastrar-soltar, resúmenes por paso, leyenda en el mapa y prescripción en bloques. Los cálculos largos (vista previa, detección, polígonos) corren en hilos (`Task`); los sliders recalculan
con un debounce de 400 ms.

Mapa MapLibre GL y fluidez (2026-11-29, etapa 2 del plan; ver "Fluidez del mapa" más abajo): la página es
`mapa.build_map_page` (`src/maleza/web/mapa.html` + `mapa.js`, MapLibre 5.24.1 guardado en `web/vendor/maplibre`,
verificado contra el paquete de npm). Va todo embebido en un HTML de ~1.1 MB porque el visor de Qt no deja que una
página local cargue otros archivos locales (`LocalContentCanAccessFileUrls` viene apagado): ya no se baja nada de
internet salvo el satélite. Misma interfaz JS que antes (`window.maleza.set/setOrtho/showBoxes/setEdit/startDraw`,
`malezaPickPass`, prefijos de consola), así app.py casi no cambió. Dibujo del recorte, flecha de la pasada, edición de
celdas, control de capas y tooltips están hechos a mano en mapa.js (MapLibre no trae dibujo). Ojo: zoom de MapLibre
= zoom de Leaflet - 1; los `min_zoom`/`native_zoom` de las teselas (256 px) van tal cual a las fuentes.
Sin WebGL2 la página avisa `MAPA_SIN_WEBGL` y la app carga la de Leaflet de antes (`mapa.build_leaflet_map`,
`_map_without_webgl`). `window.malezaMap` expone el mapa para pruebas. El servidor de teselas manda CORS y, fuera del
orto, una tesela transparente (con 404 MapLibre anotaba errores).

Mapa sin recargas (2026-11-19, a pedido del usuario por los lags al pasar de paso y al mover el mapa): la página
(hoy `mapa.build_map_page`; entonces `build_base_map`, Leaflet) se carga una sola vez. `MainWindow.render_map` le manda por `runJavaScript` solo las capas
que cambiaron (`_push` compara por identidad el GeoDataFrame de cada capa); del lado JS, `window.maleza.set`,
`setOrtho`, `showBoxes` y `setEdit` (en `mapa._MapBridge`). Los polígonos se dibujan en canvas (`prefer_canvas`)
y no en SVG; el orden de las capas lo mantiene `reorder()` con `bringToFront`. Las coordenadas van con 7
decimales (~1 cm). Medido con el orto de prueba (1472 polígonos): antes cada cambio rearmaba un HTML de 5.6 MB
(1.2 s en Python) y recargaba la página entera; ahora la página pesa 17 KB, los polígonos se mandan una vez
(3.3 MB, ~0.8 s) y un click de edición manda solo esa capa. `_show_placeholder` reemplaza el mapa por un aviso, y
el mapa se vuelve a cargar entero en el próximo `render_map`. Migrar la app a otro lenguaje no se hizo: el
mapa lo dibuja Chromium, no Python.

Ocultos a pedido del usuario (2026-11-16), no eliminados del código: el selector de modelo (siempre usa
`predict.weights` de config.yaml; `self.weights_combo` sigue existiendo, solo que `box.hide()`) y las
pestañas Entrenamiento y Revisión (temporal) (`tabs.addTab(...)` comentado en `app.py`, `TrainingTab` y
`revision_rapida.ReviewTab` siguen ahí). Volver a mostrarlos cuando haga falta reentrenar o revisar nuevo.

Rueda del mouse (2026-11-17, pedido del usuario): no cambia el valor de ningún control (sliders,
desplegables, cuadros numéricos como la tabla de dosis). Lo hace un solo filtro de eventos de toda la app
(`NoWheelOnValues`, instalado en `MainWindow.__init__`), que reenvía la rueda al área con scroll más
cercana para que el panel siga scrolleando. Reemplaza a `NoWheelSlider`, que solo cubría los sliders.
Los controles nuevos que se agreguen quedan cubiertos solos, sin tener que acordarse.

Logo (2026-11-17, dado por el usuario): `src/maleza/assets/logo.svg` (`LOGO_PATH` en app.py), con el trazo
cambiado a `#7AA2F7` para que coincida con el acento del tema grafito. Se usa como ícono de la ventana y
de la barra de tareas (`main()` fija un AppUserModelID de Windows; sin eso la barra de tareas muestra el
ícono de Python) y a 36 px junto al título en la barra superior. A 16 px, el tamaño del ícono en la barra
de título de Windows, el dibujo se empasta: si molesta, hace falta una versión simplificada para tamaños
chicos.

1. **Ortomosaico:** la app arranca vacía (2026-11-09: ya no lista `data/orthos`); se abre con **Abrir…** desde
   cualquier carpeta. Debajo se muestran tamaño, resolución, bandas y CRS, con avisos si algo no cuadra.
   El recorte se hace con un perímetro cargado o **dibujado en el mapa** (polígono o rectángulo, herramienta propia de
   mapa.js; con el respaldo de Leaflet, Leaflet.draw): el mapa
   avisa por la consola de JS (`mapa.DRAWN_PREFIX`, `MapPage`) y `lote.drawn_lot` lo convierte en una capa de un lote.
   **Vista rápida y preparación en segundo plano (2026-11-17, pedido del usuario):** el mapa ya no espera al orto
   a resolución completa. La vista previa sale del archivo elegido (aunque esté en grados) y, con recorte,
   recortada al lote (`_preview_key` = (orto elegido, recorte), `_request_preview`). La copia en UTM y el recorte a
   resolución completa siguen en segundo plano, con la barra de progreso (que antes del arreglo de ese día no
   mostraba texto). Se puede dibujar y tocar Recortar mientras se reproyecta (el recorte queda guardado con
   `perim["for"]`, y al terminar la reproyección no se vuelve a buscar el lote, que lo pisaría; el lote dibujado ya
   no se busca nunca). "Detectar" se puede tocar antes: queda en espera (`detect_queued`, badge "En espera") y
   arranca solo cuando el orto está listo. Medido con "RGB. Px 5" (en grados): mapa a los 3 s (antes ~211 s), recorte
   visible a los 6 s, detección arrancando sola al terminar la reproyección y el recorte (133 s). La sección "Área de
   trabajo" ya no dice "Todo el orto" sin perímetro, y la fila de datos del orto (tamaño, resolución...) se oculta
   hasta que hay uno listo, en vez de mostrar "— · — · — · —".
2. **Detección:** sobre el .tif con ventana deslizante (1024 px, 200 de solape), con
   conf = `review_conf_min` (0.1). Las cajas duplicadas entre tiles se eliminan por solape:
   IoU, o IoS para cajas truncadas en el borde del tile.
3. **Resultado:** modelo + complemento por índice de verde. Está fijo; no hay selector de método.
   - `green_components`: ExG de todo el orto a resolución original (`green_resolution_m: 0`), borrado de
     motas < 0.04 m², cierre de 0.3 m y separación en manchas conexas. Calcula el área, el ExG medio y el
     ExG pico (sobre el ExG promediado a 10 cm) de cada mancha. La app lo cachea. Tarda ~8 s y ~3.7 GB.
   - Por qué resolución original: a 10 cm, las plantas chicas o pálidas se promediaban con el suelo y
     el modelo las detectaba pero quedaban "sin verde" (28 descartadas → 13 ahora; las 15 recuperadas
     son plantas reales, verificado con recortes). Sin el borrado de motas, a 5 cm el rastrojo deja
     píxeles sueltos que el cierre une en manchones falsos (el área se multiplicaba por 4). Un filtro de
     mediana también lo evitaba, pero borraba plantas chicas (32 descartadas).
   - `polygonize_green`: cada detección toma las manchas que toca, completas. Las detecciones que
     comparten mancha se unen en un polígono (`n_det`).
   - Opcionalmente suma manchas sin detección de 0.25 m² o más (`source=exg`, naranja).
   - Descarta las manchas con ExG pico < 0.13, que son rastrojo, y las detecciones sin verde.
     Este umbral se calibró con recortes de muestra: por debajo de 0.13 casi no hay plantas.
   - `green_max_expand_m = 0`: sin límite. Con el límite de 5 m aparecían cortes rectos en los manchones.
   - Todos los ajustes son sliders visibles. Los polígonos se recalculan solos; la máscara de verde
     se cachea (2 entradas) por orto + umbral + resolución + cierre.
   - Orto en el mapa: de lejos, una vista previa WebP de 2048 px (~35 cm/px) mandada como data URI (`mapa.ortho_js`); desde
     el zoom en que la vista previa se ve borrosa (`min_zoom`, ~19), teselas a resolución completa de `tiles.TileServer`
     (servidor HTTP local en 127.0.0.1, puerto aleatorio). Ambas en un panel propio debajo de los polígonos.
   - Teselas rápidas (2026-11-29, etapa 1 del plan de fluidez del mapa): los ortos no traen overviews y sin ellas una
     tesela alejada promediaba millones de píxeles (z18: 0.4-1.2 s por tesela). Ahora `register` arma en segundo plano un
     VRT + .ovr en `outputs/_vista_mapa/` (clave = ruta + tamaño + fecha; el orto no se toca; 3-9 s, ~1/3 del orto), cada
     tesela se lee ya reducida con `out_shape` (usa las overviews; el WarpedVRT de antes no) y se reproyecta solo esa
     imagen chica, y hay caché LRU en memoria (256 MB). Con los recortes del Lote 28 y de mi_lote_ortomosaico3: z16 de
     575-2544 ms a 15-18 ms por tesela, z18 de 364-1041 a ~50 ms, z22 igual (~30 ms). Diferencia de color media con la
     versión anterior 2-7/255 (a ojo iguales). En la app, una pantalla de 35 teselas en z19 o z21: 0.7-0.8 s.
     `outputs/_vista_mapa/` no se limpia sola: se puede borrar entera, se rearma al abrir cada orto.
     Etapas siguientes propuestas: MapLibre GL en lugar de Leaflet (hecho, ver abajo), rediseño de la interfaz (hecho:
     REDISENO_UI.md sección 8), instaladores por SO.
   - **Fluidez del mapa (2026-11-29, medido en la app con un monitor de trabas del hilo principal):** el visor de Qt
     dibuja el mapa a través del hilo principal de Python: si ese hilo está ocupado o no consigue el GIL, el mapa se
     congela, sea Leaflet o MapLibre. Causas encontradas en mi_lote_ortomosaico3 (25000 x 16000 px, 1611 polígonos):
     `rasterio.features.shapes` retiene el GIL todo el cálculo (4.7-7.5 s), `np.maximum.at`/`np.bincount` sobre todo el
     orto en `green_components` (1.2 s) y el GeoJSON de los polígonos armado en el hilo principal (2 s, 8.3 MB porque
     los contornos siguen el píxel). Arreglos: `polygonize._shapes_by_strips` (franjas de 128 filas en coordenadas de
     píxel, se unen sin costuras y se pasan a metros; también en `polygonize_ndvi`), `_rows_maximum_at`/`_rows_bincount`,
     GeoJSON de polys/cajas/prescripción armado en el hilo de fondo (`MainWindow._layer_cache`, `_layer_text`) y
     polígonos simplificados a 5 cm solo para el mapa (`mapa.DISPLAY_TOL_M`; 1.9 MB, área ~1%). Resultados: trabas
     durante la detección 9.6 s → 1.0 s (peor 4.7 → 0.65 s), polígonos al mapa 4.8 s → 90 ms, fluidez después de
     detectar 1-9 → 43 cuadros/s; Lote 28: 59 cuadros/s. Mismos resultados que antes: manchas, áreas y atributos
     idénticos; contornos con diferencias de simplificación (mediana 0%, peor polígono 1.8%) porque el contorno
     unido por franjas puede arrancar en otro vértice. Leaflet vs MapLibre en esta PC (RTX 3070) daban parecido una vez
     arreglado lo anterior; MapLibre sigue más suave (sin el tirón al terminar el zoom, capas más rápidas, zoom
     continuo). Pendiente: `grid_lines`/`grid_layer` (0.5 s en el hilo principal al generar con grilla), el primer
     `render_map` (~0.7 s) y `ortho_preview` en ortos grandes (hasta 1.7 s de traba al abrir).
   - `mapa.ortho_preview` (reescrita 2026-11-17): lee el orto ya reducido, por franjas en 8 hilos
     (`_read_reduced`), y reproyecta a EPSG:3857 solo esa imagen chica. Antes reproyectaba el orto entero con
     WarpedVRT y lo leía dos veces: 139 s en Lote26, 146 s en RGB Px 5; ahora 1-2 s, y 6 s en RGB Px 2.5 (1 GB).
     Los ortos reales no tienen overviews, así que igual hay que descomprimir todo; `GDAL_NUM_THREADS` no
     ayuda en lecturas reducidas (probado), las franjas en paralelo sí. Con `clip=` lee solo la ventana del lote.
     Los ortos multiespectrales se muestran en falso color (ver "Multiespectral").
   - El mapa muestra los polígonos (las cajas se prenden con un checkbox o el selector de capas). El orto se reproyecta
     a EPSG:3857 con WarpedVRT; sin eso quedaba corrido hasta 12 m.
   - El botón de exportar polígonos (GPKG/GeoJSON/SHP) se sacó de la app a pedido del usuario (2026-11-08);
     la salida es la prescripción. `polygonize.export` sigue para el CLI (`maleza predict`).
   - Resultado típico en el orto de prueba (conf 0.35): unos 2020 polígonos y unos 6220 m²
     (a 10 cm eran 1470 y 5050 m²).
4. **Pestaña Entrenamiento (oculta, ver arriba):** ver el pool de entrenamiento y el estado de las corridas, y
   reentrenar en segundo plano (`launch_training`, con un dataset por corrida en `data/datasets/<nombre>`).

## Calibración de ajustes (`maleza calibrar`, 2026-11-03)

`src/maleza/calibrate.py` mide la salida contra `data/labels` (749 cajas tras deduplicar, 120 tiles, 21 de
validación del v4). Recall = cajas tocadas por alguna mancha; precisión por área (por cantidad premiaba
manchones gigantes). Tabla en `outputs/<orto>/calibracion.csv`; detecciones crudas cacheadas al lado.

- Config actual: recall 0.955 (val 0.986), precisión 0.71 por área, 1074 manchas que no tocan etiquetas.
- Sin manchas sin detección, el recall cae a 0.52: el índice de verde hace la mayor parte del trabajo.
  La confianza mínima casi no cambia nada (0.94-0.97). El umbral ExG 0.07 baja el recall a 0.86 y 0.03
  une todo en manchones. El área mínima < 0.2 no influye.
- La palanca fuerte es el área mínima de manchas sin detección: 0.5 → recall 0.86 y 438 manchas sin etiqueta.
- **Las "manchas falsas" en su mayoría son plantas chicas reales sin etiquetar** (muestra de 16 recortes):
  las etiquetas cubren sobre todo plantas grandes. Para medir precisión de verdad hace falta revisar
  manchas sí/no (idea: modo revisión en la app que muestre manchas al azar).

- **Revisión rápida (TEMPORAL, pedido 2026-11-03):** pestaña "Revisión (temporal)" en la app,
  código en `src/maleza/revision_rapida.py`. Muestra 4 x 50 manchas sin etiqueta, estratificadas por
  ExG pico (0.08/0.11/0.14/0.18), para responder sí/no; guarda en `outputs/<orto>/revision_manchas.json`.
  `maleza calibrar` agrega prec_revisada / reales_est / falsas_est. Para sacarla: borrar el archivo y
  las 2 líneas marcadas `revision_rapida` en app.py.

- **Resultado de la revisión (192 respuestas, 74 sí):** el ExG pico separa bien. 0.08-0.11: 4% maleza;
  0.11-0.14: 17%; 0.14-0.18: 48%; >= 0.18: 88%. Por área: < 0.25 m² 15%, >= 1 m² 100%.
- **Config calibrada (aplicada):** conf 0.1, verde mínimo de manchas del modelo 0.08, verde mínimo de
  manchas sin detección 0.14 (slider/clave nueva `green_orphan_min_peak_exg`), resto igual.
  Contra la anterior: recall 0.977 vs 0.955 (val 0.958 vs 0.986, son 2 cajas), malezas chicas sin
  etiqueta estimadas 1565 vs 1228, manchas falsas estimadas en todo el orto 136 vs 244.
  Con 0.13 para las manchas sin detección: recall 0.98, val 0.986, pero 274 falsas.
  Las estimaciones solo valen para ExG 0.05 y cierre 0.3, la configuración con que se tomó la muestra.

- **Verde pico absoluto (2026-11-03, reemplaza lo anterior):** el usuario vio falsos positivos en el medio del
  lote sobre rastrojo puro. Causa: el ExG normalizado (2G-R-B)/(R+G+B) se dispara en las sombras oscuras
  del rastrojo (divisor chico). Con las 192 respuestas, el pico de 2G-R-B absoluto (escala 0-255, promediado a
  10 cm) separa sí/no con AUC 0.98, contra 0.90 del normalizado. Claves nuevas `green_min_peak: 25` (manchas
  del modelo) y `green_orphan_min_peak: 40` (sin detección); reemplazan `green_min_peak_exg*`. Columna
  exportada `verde_pico` (antes `exg_pico`). Calibración: recall 0.981 (val 0.986), ninguna mancha revisada
  como «no» pasa el filtro. En el orto de prueba: 1746 polígonos, 6073 m², 568 naranjas (antes 742).
  El umbral ExG normalizado (0.05) sigue usándose para armar las manchas.
- Recorte del borde del orto (`border_exclude_m`, slider): implementado pero en 0. El 31% del área está a
  < 2 m del borde, pero el usuario aclaró que sus falsos positivos no son esos.

- `runs/app_v1` (2026-11-03): fine-tuning desde v4 lanzado desde la app y **detenido a pedido en la época 15/60**.
  Usaba las mismas 120 etiquetas que v4, así que no aportaba. Reentrenar cuando haya etiquetas nuevas
  (otro ortomosaico, plantas chicas, criterio unificado). Ojo: su split de validación difiere del de v4.

## Archivos clave

- `src/maleza/app.py`: la app Qt (`MainWindow`, `TrainingTab`).
- `src/maleza/calibrate.py`: calibración de ajustes contra las etiquetas (`maleza calibrar`).
- `src/maleza/tiles.py`: servidor de teselas del orto a resolución completa.
- `src/maleza/lote.py`: reproyección a UTM de los ortos en grados (`reproject_to_utm`; en la app, `self.utm` y
  `prepare_ortho`, y `base_ortho()` devuelve la copia) y perímetro del lote (`read_lots`, `lot_perimeter`, `clip_ortho` por franjas
  de 1024 filas a GeoTIFF RGBA con deflate, `clip_to_perimeter`). En la app, `ortho()` devuelve el orto recortado si
  hay recorte aplicado (None mientras se recorta) y `base_ortho()` el elegido en la lista. `self.lots` es la capa
  cargada; `best_lot` preselecciona en el desplegable el lote que cubre el orto, y el recorte se aplica recién con el
  botón **Recortar** (`self.perim`). Un lote = un elemento del archivo. Si el lote no tiene datos en el orto,
  `clip_ortho` lo rechaza y la app avisa y vuelve al orto completo.
- `src/maleza/prescripcion.py`: zonas de prescripción (`build_prescription`), perfiles por monitor (`PROFILES`,
  desplegable en la app), adaptación de las zonas al generar (`adapt_to_monitor`) y export (`export_for_monitor`:
  `<lote>_<monitor>/` con la estructura del pendrive + `.zip`).
  - Buffer de la maleza (2026-11-09): un solo valor d (`buffer_m`): +2d, disolver, -d. Se probaron en la app cierre +
    apertura, DBSCAN + envolvente cóncava y grilla orientada a la pasada; el usuario los descartó porque no le sirvieron.
  - Grilla cuadrada opcional (`_to_grid`, al lado del buffer en la app). Desde el 2026-11-10 se orienta según la
    dirección de la pasada: flecha A → B marcada en el mapa (`mapa.PASS_PREFIX`, `window.malezaPickPass`), que se
    activa al prender la grilla; `pass_heading` da el rumbo en el CRS de los polígonos. La flecha no se guarda en
    config: se pierde al cerrar la app o al abrir un orto de otro campo. Esto sí lo pidió el usuario: es la grilla de
    bloques, no la variante de buffer que se descartó. Antes hubo un slider de grados y un botón "lado largo del lote";
    el usuario prefirió la flecha.
  - La grilla es un `GridFrame` (`grid_frame`: origen en el centroide del lote, rumbo de la pasada, esquina NO del
    lote girado y sin simplificar). `cell_at`, `grid_cell` y `grid_lines` usan el mismo frame que `_to_grid`, así
    que la grilla dibujada en el mapa es la misma de la prescripción.
  - Edición de celdas (2026-11-17, pedido del usuario): botón "Editar celdas en el mapa" en la sección
    Prescripción, habilitado cuando hay prescripción. Dibuja la grilla (`mapa.GRID_STYLE`) y cada click
    (`mapa.CELL_PREFIX`, `MainWindow.on_cell_clicked`) cambia la celda: si hoy tiene maleza en más de la mitad se
    saca, si no se agrega; otro click la vuelve a cambiar. Cada click solo actualiza la capa "Celdas editadas" (borde
    blanco = agregada, rayada y oscura = sacada), sin recargar el mapa. La prescripción **no** se regenera en cada
    click: las ediciones se aplican al tocar "Exportar prescripción…" (o "Generar prescripción"). Reemplaza lo
    anterior (regenerar 700 ms después del último click con `_edit_timer`), a pedido del usuario el 2026-11-19.
    `rx_edits` guarda las ediciones que tiene la prescripción generada; si difieren (`_edits_pending`),
    `export_prescription` llama a `make_prescription(then=export_prescription)` y sigue con la exportación. Mientras
    tanto, la tabla de hectáreas y el conteo de polígonos son los de antes de editar. Las ediciones (`self.cell_edits`) se conservan al cambiar buffer, dosis o monitor; se borran
    al cambiar la detección, con "Borrar ediciones", y se descartan con aviso si cambia el tamaño de celda o la
    pasada (`_drop_stale_edits`), porque ya no calzan con la grilla. No se guardan en disco. En
    `adapt_to_monitor`, `apply_cell_edits` va después del buffer y la grilla y antes de simplificar. Mientras se
    marca la pasada o se dibuja un recorte, los clicks no editan celdas.
  - Shapefile en WGS84 (.prj de ESRI), una fila por polígono, con `RATE` (N 10.2) como único campo. El fondo va
    solo si se marca la casilla. Excepción: Pro 700 / IntelliView III-IV (`as_boundary`) copia el archivo de Avansys
    que funciona cargado como límite: solo maleza, un registro multiparte con huecos, `rx` N 5.4 = 0.
    Desde 2026-11-18 une los manchones a menos de 10 m con puentes de 0,5 m (`_bridge_patches`), como ese archivo.
  - ISOXML v3.3 con grilla tipo 1: TZN 0 = fuera del lote, 1 = fondo, 2 = maleza. DDI 1 (L/ha, ×100
    mm³/m²) o DDI 6 (kg/ha, ×100 mg/m²). La primera celda del BIN es la esquina sudoeste.
  - DJI: carpeta `DJI/Shapefile` (límite) + `DJI/Rx` (GeoTIFF de dosis), copiando lo que exporta
    Pix4Dfields.
  - **Ningún perfil se probó todavía en un monitor ni en un dron real.** Probar con un archivo
    chico antes de usarlo en campo.
  - Config en `prescripcion:` de `config.yaml`.
  - **Formatos por monitor (carpetas de pendrive, límites, dosis 0, requisitos pendientes):** ver
    [docs/prescripciones_monitores.md](docs/prescripciones_monitores.md) (relevamiento 2026-11-06).
- `src/maleza/mapa.py`: vista previa del orto, página del mapa (`build_base_map`, `_MapBridge`), capas para mandarle
  (`*_layer`, `layer_js`, `ortho_js`) y listados de ortos/pesos.
- `src/maleza/polygonize.py`: `green_components`, `polygonize_green`, `polygonize` (GrabCut, que ya
  no se usa en la app) y `export`.
- `src/maleza/predict.py`: `detect_ortho`, `merge_tiles_nms`.
- `src/maleza/dataset.py`: split espacial por bloques geográficos de 3x3 tiles, con sintéticos solo en train.
- `src/maleza/review.py`: revisión manual y pool de entrenamiento. **Se sacó de la UI a pedido del
  usuario, para agregarla más adelante.** El código sigue ahí. `outputs/<orto>/revision.json`
  tiene 1 tile revisado.
- `config.yaml`: claves `polygonize.green_*` y `exg_threshold`. Para volver al modo anterior:
  `green_resolution_m: 0.1`.

## Pendientes / ideas

- Uso posterior: a los polígonos exportados se les va a hacer un buffer + disolve (se probó +10/−10 m en la
  app y se sacó; se van a probar otras opciones). Por eso un polígono chico de más o de menos importa poco.
  Lo que más pesa: no perder plantas enteras y no meter falsos positivos sueltos.

- Volver a agregar la revisión manual de otra forma. Antes se usaba streamlit-image-annotation;
  en Qt habría que hacer un editor de cajas propio (QGraphicsView).
- Unificar el criterio de etiquetado y reentrenar partiendo de v4 (fine-tuning).
- `predict.conf` está en 0.35. El usuario prefería umbrales bajos; podría bajarse a 0.1.
- Filtro opcional para excluir la franja verde del borde del lote o del ortomosaico.
- Ortomosaicos con cultivo, donde "todo lo verde es maleza" deja de valer: hace falta un vuelo (multiespectral,
  para el uso que planea el usuario) sobre un lote sembrado, y etiquetarlo.
