---
name: verificar-prescripcion
description: Verifica una salida de prescripción (carpeta <lote>_<monitor> o su .zip en outputs/<orto>/prescripcion/) contra el perfil del monitor y docs/prescripciones_monitores.md. Usar después de tocar src/maleza/prescripcion.py o los exports, antes de entregar un archivo para una pulverizadora o dron, o cuando el usuario pregunte si un export está bien o por qué un monitor no lo lee.
---

# Verificar una prescripción

Controla que el archivo sea el que la app quiere generar para ese monitor. **No valida que el monitor lo lea**:
ningún perfil se probó todavía en máquina (salvo que docs/prescripciones_monitores.md diga lo contrario).

## Pasos

1. Ubicar la salida: `outputs/<orto>/prescripcion/<lote>_<clave>/` y `<lote>_<clave>.zip`. La clave del monitor
   es el sufijo (`case_pro700`, `trimble_piq`, `deere_gen4`…; lista en `PROFILES` de `prescripcion.py`).
2. Correr el verificador con el python del venv:

   ```
   .venv/Scripts/python .claude/skills/verificar-prescripcion/scripts/verificar.py "<carpeta o zip>" [--monitor <clave>]
   ```

   Si se pasa la carpeta, también compara que el .zip del lado tenga lo mismo. Sale con código 1 si hay errores.
3. Si se cambió el exportador y no hay una salida reciente, generar exports sintéticos de varios perfiles
   (un lote de 400 x 300 m en EPSG:32720 con círculos y un polígono con hueco). Pasarlos por
   `build_prescription` → `adapt_to_monitor` → `export_for_monitor` en el scratchpad y verificar cada uno.
   Cubrir como mínimo `shp_generico`, `trimble_piq` (con fondo), `case_pro700`, `deere_gen4`,
   `isoxml_generico` y `dji_agras`.
4. Si se tocó un perfil o un formato, revisar que docs/prescripciones_monitores.md siga coincidiendo con el
   código. El doc es la fuente y el script lee las expectativas de `PROFILES`, así que un cambio en el código
   "pasa" aunque contradiga el doc.

## Qué controla

- **Shapefile:** carpeta del pendrive = `Monitor.folder`; .shp/.shx/.dbf/.prj presentes; .prj = `WGS84_PRJ`
  (ESRI); tipo 5; coordenadas lon/lat dentro de Argentina; geometrías válidas; una fila por polígono;
  `RATE` N 10.2 como único campo; máximo de polígonos del perfil; sin huecos en la maleza si `holes=False`;
  dosis presentes (una sola = sin fondo).
- **Perfil de límite** (`as_boundary`, Pro 700 / IntelliView): un registro multiparte, campo `rx` N 5.4 = `0.000`,
  .cpg ISO-8859-1 y nombre `AAAAMMDD-<lote>`. Es la copia byte a byte del archivo de Avansys.
- **ISOXML:** TASKDATA.XML v3.3, grilla tipo 1, tamaño del BIN = E x F, códigos 0/1/2 con sus TZN, un solo DDI
  (1 = L/ha, 6 = kg/ha), límite PFD/PLN y orden de filas (la primera celda es la esquina SO).
- **DJI:** `DJI/Shapefile` con el límite y `DJI/Rx` con el GeoTIFF, ambos en EPSG:4326.

## Al reportar

- Separar "el archivo cumple el perfil" de "funciona en el monitor". Lo segundo solo lo confirma una prueba con
  agua y un archivo chico en la máquina.
- Los exports viejos (anteriores a un cambio de perfil) fallan aunque estén bien para su época. Por ejemplo,
  `outputs/Lote26/.../Lote_26_cuadricula_case_pro700` es anterior al perfil de límite del 2026-11-08. Antes
  de buscar un bug, mirar la fecha del archivo.
- No inventar requisitos de un monitor que no estén en el doc con fuente. Si falta algo, marcarlo como
  "sin verificar" y preguntar.
- Si el usuario confirma una prueba en máquina, anotarla en docs/prescripciones_monitores.md con fecha, monitor,
  firmware si lo sabe y resultado.
