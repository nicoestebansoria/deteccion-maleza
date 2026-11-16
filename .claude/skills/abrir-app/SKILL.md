---
name: abrir-app
description: Cómo abrir, correr y depurar la app de escritorio PySide6 y los comandos `maleza` en este Windows (venv de uv, pythonw, log en outputs/app.log, DLL de MapWinGIS). Usar para lanzar la app, probar un cambio en la app real, leer errores de la app, correr un script que importe rasterio/geopandas, o cuando `uv run` falle.
---

# Abrir y correr la app

Entorno: Windows, venv de uv en `.venv` (Python 3.12), torch en CPU (sin CUDA).

## Python a usar

- Por defecto: `.venv/Scripts/python` (en Bash) o `.venv\Scripts\python.exe` (en PowerShell).
- `uv run` sincroniza el entorno y falla si hay un entrenamiento corriendo, porque Windows bloquea
  `maleza.exe`. Usar `uv run --no-sync …` o directamente el python del venv.
- Antes de lanzar algo largo, ver si hay un entrenamiento en curso. `runs/*/results.csv` o `weights/last.pt`
  modificados en los últimos 15 minutos indican que sí (la misma heurística que `train.run_status`).

## Abrir la app

- Como el usuario: doble click en `abrir_app.bat`. Usa `pythonw -m maleza app`, sin consola.
- Para depurar con los mensajes visibles: `.venv/Scripts/python -m maleza app`. Correrlo en segundo plano: la
  ventana queda abierta hasta que el usuario la cierra.
- Con pythonw, stdout y stderr van a `outputs/app.log`, que se pisa en cada arranque. Para ver un error de la
  app abierta con el .bat, leer ese archivo.
- La app arranca vacía. El orto se abre con **Abrir…** y no hay forma de pasarlo por línea de comandos, así
  que probar un cambio visual requiere que el usuario lo abra. Para lógica sin UI, preferir un script que
  llame a las funciones de `src/maleza` directamente (ver `revisar-orto-nuevo`).

## Scripts sueltos

- **Importar `maleza` antes que rasterio, geopandas o pyproj.** `src/maleza/__init__.py` borra PROJ_LIB,
  GDAL_DATA y similares cuando apuntan fuera del venv (los deja MapWinGIS). Sin eso aparecen errores de DLL
  o de proj.db.

  ```python
  import maleza  # noqa: F401  (primero)
  import rasterio, geopandas as gpd
  ```
- Los scripts temporales van al scratchpad, no al repo.
- La consola de Windows puede romper los acentos: usar `sys.stdout.reconfigure(encoding="utf-8")` en los
  scripts que imprimen texto.

## Comandos del CLI (`python -m maleza <cmd>`)

`info`, `tile`, `dataset`, `train --name X [--weights W] [--epochs N] [--rebuild]`, `predict`,
`inspect <tile>`, `calibrar`, `app`. Ojo: `predict` poligoniza con GrabCut (el método viejo) y no con
el pipeline de la app (`polygonize_green`). Para reproducir lo que muestra la app, usar el script de
`revisar-orto-nuevo`.

## Costos a tener en cuenta

- `green_components` del orto de prueba: unos 8 s y 3.7 GB de RAM.
- La detección en CPU de un orto completo tarda varios minutos: correrla en segundo plano.
