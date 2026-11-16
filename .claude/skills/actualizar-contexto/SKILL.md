---
name: actualizar-contexto
description: Mantener al día CONTEXTO.md (y, si corresponde, docs/prescripciones_monitores.md y README.md) después de un cambio de comportamiento, un experimento, una calibración, un entrenamiento o un pedido del usuario. Usar al cerrar una tarea que cambió cómo funciona la app o el pipeline, o cuando el usuario pida dejar registro.
---

# Actualizar CONTEXTO.md

CONTEXTO.md es la memoria del proyecto: se lee al empezar cada sesión. Tiene que decir cómo están las cosas
**ahora** y por qué se llegó ahí.

## Cuándo

- Cambió el comportamiento de la app, el pipeline, la config por defecto o un formato de salida.
- Se probó algo, haya funcionado o no. Lo descartado se anota para no volver a proponerlo.
- El usuario pidió algo explícito: agregar, sacar o preferir una opción.
- Terminó una calibración o un entrenamiento.

No hace falta para refactors sin cambio de comportamiento ni para arreglos chicos que ya explica el commit.

## Cómo

1. Leer la sección afectada y **editarla en el lugar**. No agregar un párrafo nuevo al final que contradiga
   uno anterior. Si algo reemplaza a lo anterior, decirlo ("reemplaza lo anterior") o reescribirlo.
2. Fechas absolutas (AAAA-MM-DD), nunca "ayer" ni "la semana pasada". Actualizar "Última actualización" arriba.
3. Escribir el qué y el porqué, con números si los hay: "con X pasaba Y (N casos); se cambió a Z".
4. Marcar el origen: "a pedido del usuario" cuando lo pidió; "el usuario lo descartó porque no le sirvió" para
   lo que probó y rechazó. Así no se vuelve a proponer.
5. Nombrar funciones, claves de config y archivos tal como están en el código (`polygonize_green`,
   `green_orphan_min_peak`), para poder buscarlos.
6. Lo temporal se marca como TEMPORAL y se explica cómo sacarlo.
7. Español rioplatense, oraciones cortas, el mismo tono del archivo.

## Otros documentos

- **docs/prescripciones_monitores.md:** todo cambio en perfiles, formatos, carpetas o atributos, y toda
  información nueva sobre un monitor, **con fuente y fecha**. Sin fuente, va como **sin verificar**. Las
  pruebas en máquina confirmadas por el usuario se anotan ahí, en "Pendientes de validar", con fecha y
  resultado. Nunca presentar un perfil como validado sin esa confirmación.
- **README.md:** solo si cambia la instalación o el uso para el usuario final.
- **config.yaml:** los comentarios de las claves que se recalibran (valor y fecha).

## Antes de cerrar

Releer el diff de los documentos: que no queden datos viejos que contradigan lo nuevo, que las cifras
coincidan con lo medido y que no se haya presentado como validado algo que no se probó.
