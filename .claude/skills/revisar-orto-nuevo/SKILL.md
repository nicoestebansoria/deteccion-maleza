---
name: revisar-orto-nuevo
description: Protocolo para probar la detección en un ortomosaico nuevo (o2, o3, o4 u otro .tif). Chequea CRS, resolución y bandas, corre el mismo pipeline que la app sin abrirla, resume polígonos y saca recortes estratificados para revisar a ojo. Usar cuando llegue un orto nuevo, cuando el usuario pregunte qué tal anda la detección en otro campo o reporte falsos positivos o plantas perdidas.
---

# Revisar un ortomosaico nuevo

El pipeline se calibró en un solo orto: barbecho, 5 cm/px, EPSG:32720. Antes de confiar en otro, revisarlo.

## Pasos

1. **Correr el análisis** en segundo plano, porque la detección en CPU tarda minutos:
   ```
   .venv/Scripts/python .claude/skills/revisar-orto-nuevo/scripts/analizar_orto.py "<orto.tif>" --n 24
   ```
   - Primero chequea bandas, CRS y resolución contra `predict.train_resolution_m`, con los mismos avisos que la
     app. Si el orto está en grados, se corta: reproyectar con `lote.reproject_to_utm`, que es lo que hace la
     app, o abrirlo en la app.
   - Después corre el mismo pipeline que la pestaña Detección con config.yaml: detecta con
     `review_conf_min`, filtra por `predict.conf` y pasa por `green_components` + `polygonize_green` con
     manchas sin detección. No usar `maleza predict`, que poligoniza con GrabCut.
   - Deja en `outputs/<orto>/analisis/`: `poligonos.gpkg`, `resumen.txt` y `recortes/*.png`.
   - `--solo-recortes` saca otra muestra sin volver a detectar.
2. **Leer el resumen:** cantidad de polígonos y m², cuántos son `modelo` y cuántos `exg` (naranjas, sin
   detección), distribución del verde pico y fracción verde del área.
   - Referencia del orto de prueba: unos 1746 polígonos, 6073 m², 568 naranjas.
   - **Fracción verde > 10%:** probablemente hay cultivo o mucha cobertura. Ahí "todo lo verde es maleza"
     deja de valer y el índice de verde va a marcar el cultivo. Avisar al usuario y no seguir ajustando
     umbrales: hace falta otro enfoque.
3. **Mirar los recortes con Read.** Cada nombre dice origen, verde pico y área; el polígono va en rojo
   (modelo) o naranja (sin detección). Clasificarlos como maleza, rastrojo/sombra o dudoso. Contar por
   origen y por verde pico, y comparar con la revisión del orto de prueba: con pico ≥ 40 casi todo era
   maleza.
4. **Reportar:** problemas de formato, si el pipeline parece transferir o no y qué umbral convendría mirar.
   No cambiar config.yaml sin acuerdo del usuario. Si hace falta recalibrar en este orto, se necesitan
   etiquetas o una revisión sí/no (skill `calibrar`).

## Señales conocidas

- Falsos positivos sobre rastrojo puro: venían del ExG normalizado en sombras. Ya se resolvió usando el pico
  de 2G-R-B absoluto. Si reaparecen, mirar el verde pico de esos polígonos.
- Franjas verdes en el borde (alambrado, banquina, cultivo vecino): `border_exclude_m` existe pero está en 0.
  El usuario aclaró que sus falsos positivos no venían del borde.
- Manchones grandes detectados en partes: es por el criterio de etiquetado mezclado (plantas individuales y
  manchones). El índice de verde lo compensa.
- Resolución distinta de 5 cm: las plantas cambian de tamaño para el modelo. Considerar remuestrear.
