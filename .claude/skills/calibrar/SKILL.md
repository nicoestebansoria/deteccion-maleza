---
name: calibrar
description: Medir y ajustar los parámetros de detección (conf, umbral ExG, cierre, verde pico, áreas mínimas, manchas sin detección) contra las etiquetas a mano y la revisión rápida, con `maleza calibrar` y outputs/<orto>/calibracion.csv. Usar cuando el usuario quiera cambiar un umbral, pregunte si un ajuste es mejor, vea falsos positivos o plantas perdidas, o después de cambiar polygonize.py o el modelo.
---

# Calibrar ajustes

## Qué mide

`src/maleza/calibrate.py` evalúa una grilla de ajustes (`GRID`) contra `data/labels`: 749 cajas en 120 tiles,
21 de validación del v4.

- `recall`: fracción de cajas tocadas por alguna mancha. `recall_val` es lo mismo en validación: es la única
  medida sin sesgo de la confianza del modelo, pero tiene pocas cajas (cada una vale ~1.4%).
- `precision`: por área, no por cantidad. Contar manchas premiaba unir todo en manchones.
- `manchas_falsas`: manchas que no tocan etiquetas. **La mayoría son plantas chicas reales sin etiquetar**, así
  que no sirve como medida de falsos positivos.
- `prec_revisada`, `reales_est` y `falsas_est`: vienen de la revisión rápida
  (`outputs/<orto>/revision_manchas.json`, 192 respuestas). Es la mejor medida de falsos positivos, pero
  **solo vale para exg_threshold 0.05 y green_close_m 0.3**, con los que se tomó la muestra.

## Pasos

1. Si cambió el modelo, `polygonize.py` o las etiquetas, recalcular. Tarda: corre `green_components` 9 veces.
   Lanzarlo en segundo plano:
   ```
   .venv/Scripts/python -m maleza calibrar
   ```
   Las detecciones crudas se cachean por pesos en `outputs/<orto>/detecciones_crudas_<hash>.gpkg`.
2. Ubicar la config actual y ver si algo la mejora:
   ```
   .venv/Scripts/python .claude/skills/calibrar/scripts/comparar.py [--recall-min 0.97] [-n 10]
   ```
   Si un valor de config.yaml no está en la grilla, el script lo avisa. Agregarlo a `GRID` y recalcular.
3. Para una pregunta puntual (qué pasa si sube X), filtrar `calibracion.csv` con pandas fijando el resto en
   los valores actuales y moviendo solo X.

## Criterio de decisión (el del usuario)

- Prioridad 1: **no perder plantas enteras** (recall, sobre todo `recall_val`).
- Prioridad 2: **no meter falsos positivos sueltos** sobre rastrojo (`falsas_est`). Después viene un buffer
  y disolve, así que un polígono chico de más o de menos casi no importa.
- Valores calibrados (2026-11-03): conf 0.1, green_min_peak 25, green_orphan_min_peak 40,
  green_orphan_min_m2 0.25. Resultado: recall 0.981, val 0.986, ninguna mancha revisada como «no» pasa.
- Las palancas fuertes conocidas son `green_orphan_min_m2` y los umbrales de verde pico. La confianza mínima
  casi no cambia nada.

## Al proponer un cambio

- Mostrar la fila actual y la propuesta lado a lado (recall, recall_val, falsas_est, manchas).
- Si la mejora en `recall_val` es de 1 o 2 cajas, decirlo: es ruido.
- Si el usuario reporta falsos positivos en un lugar concreto, mirar recortes de esa zona antes de mover
  umbrales. Así se descubrió que el ExG normalizado se dispara en las sombras del rastrojo.
- Si el cambio se aplica, actualizar el comentario de config.yaml y CONTEXTO.md (skill `actualizar-contexto`).
- Las métricas son de un solo orto en barbecho. No extrapolarlas a ortos con cultivo.
