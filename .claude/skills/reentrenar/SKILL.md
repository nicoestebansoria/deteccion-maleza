---
name: reentrenar
description: Flujo para reentrenar o hacer fine-tuning del modelo YOLO de malezas (dataset por corrida, split espacial, lanzar en segundo plano, seguir el progreso y comparar contra v4). Usar cuando el usuario quiera entrenar, sumar etiquetas nuevas, cambiar el modelo predeterminado o preguntar por el estado de una corrida.
---

# Reentrenar el modelo

## Antes de lanzar: ¿vale la pena?

- Reentrenar **solo con etiquetas nuevas**: otro ortomosaico, plantas chicas o el criterio de etiquetado
  unificado. `runs/app_v1` se detuvo en la época 15/60 porque usaba las mismas 120 etiquetas que v4 y no
  aportaba.
- Pendiente conocido: las etiquetas mezclan plantas individuales (mediana de 1.7 m) con 108 cajas de manchones
  enteros (> 5 m, hasta 51 m). Unificar el criterio antes de reentrenar.
- El índice de verde hace la mayor parte del trabajo: sin manchas sin detección, el recall cae a 0.52. Un
  modelo mejor importa sobre todo para confirmar manchas tenues y para ortos con cultivo.

## Lanzar

- Fine-tuning desde v4, la opción recomendada, con un dataset propio de la corrida en `data/datasets/<nombre>`
  que no pisa otros:
  ```
  .venv/Scripts/python -m maleza train --name <nombre> --weights runs/v4/weights/best.pt --rebuild [--epochs 60]
  ```
  Es lo mismo que hace la pestaña Entrenamiento (`train.launch_training`, proceso independiente, log en
  `runs/<nombre>_train.log`). Lanzarlo en segundo plano: en CPU cada época tarda unos 3 minutos y v4 llevó
  6.1 h.
- Mientras corre, `uv run` falla porque Windows bloquea `maleza.exe`. Usar el python del venv o
  `uv run --no-sync`.
- No lanzar dos entrenamientos a la vez: es una sola CPU. Revisar `train.run_status("runs")` antes.

## Seguir el progreso

- `runs/<nombre>/results.csv`: época, `metrics/mAP50(B)`, precisión y recall.
- `train.run_status("runs")` da época, mejor mAP50 y si sigue corriendo (actividad en los últimos 15 min).
- Para seguirlo, usar un monitor con condición de corte (el archivo deja de cambiar o aparece la última
  época), no sondear seguido.

## Comparar contra v4

- v4: P 0.71, R 0.52, mAP50 0.61, mAP50-95 0.24, con 21 tiles y 86 cajas de validación (métricas ruidosas).
- **El split de validación cambia entre corridas** (cada `--rebuild` arma el suyo), así que el mAP de dos
  corridas no se compara directamente. Para comparar bien:
  1. Correr `maleza calibrar --weights runs/<nombre>/weights/best.pt` y comparar con la skill `calibrar`. Ojo:
     el `recall_val` de calibrar usa `data/dataset/images/val`, que es el split de v4.
  2. Mirar recortes en un orto que ninguno de los dos vio (skill `revisar-orto-nuevo`).
- Cambiar el predeterminado (`predict.weights` en config.yaml) solo con acuerdo del usuario. De las corridas
  solo se versiona `runs/v4/weights/best.pt`: si el nuevo pasa a ser el predeterminado, actualizar
  .gitignore para versionar su `best.pt`.

## Al terminar

Anotar en CONTEXTO.md (skill `actualizar-contexto`): nombre de la corrida, desde qué pesos, qué etiquetas,
épocas y duración, métricas, si se adoptó y por qué.
