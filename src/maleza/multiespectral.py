"""Ortos multiespectrales (Verde, Rojo, RedEdge, NIR; p. ej. DJI Mavic 3M procesado con DJI Terra u ODM).

En un vuelo multiespectral la maleza se detecta por NDVI, sin modelo: manchas de vegetación con la misma limpieza
que `polygonize.green_components` (motas, cierre, área mínima, pico). En barbecho toda vegetación es maleza. Los
vuelos RGB no pasan por acá: siguen con YOLO + ExG (pedido del usuario, 2026-11-19).

Se reconoce un orto multiespectral por los nombres de sus bandas (descripciones del GeoTIFF): tiene que tener Red y
NIR. Prueba contra las etiquetas de Visconti (2026-11-19, CONTEXTO.md): NDVI > 0.30, pico >= 0.30 y área >= 0.1 m²
dieron el mismo recall que el pipeline RGB (0.79)."""
import re

import cv2
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.windows import Window
from shapely.affinity import affine_transform
from shapely.ops import unary_union

from maleza.polygonize import _shapes_by_strips

ROLES = {"red": "red", "r": "red", "green": "green", "g": "green", "blue": "blue", "b": "blue",
         "nir": "nir", "nearinfrared": "nir", "rededge": "rededge", "re": "rededge"}
ROWS = 2048  # filas por bloque al leer el orto


def band_roles(src):
    """{"red": índice (desde 1), "nir": ..., ...} según la descripción de cada banda."""
    roles = {}
    for i, d in enumerate(src.descriptions, start=1):
        role = ROLES.get(re.sub(r"[\s_\-]", "", (d or "").lower()))
        if role and role not in roles:
            roles[role] = i
    return roles


def is_multispectral(src):
    """src: dataset abierto o ruta. Multiespectral = tiene bandas Red y NIR con nombre."""
    if isinstance(src, str):
        with rasterio.open(src) as ds:
            return is_multispectral(ds)
    roles = band_roles(src)
    return "red" in roles and "nir" in roles


def data_bands(src):
    """Bandas a conservar al recortar o reproyectar: en un orto multiespectral, todas menos la alfa; en uno RGB,
    las tres primeras (como siempre)."""
    if not is_multispectral(src):
        return [1, 2, 3]
    return [i for i, (ci, d) in enumerate(zip(src.colorinterp, src.descriptions), start=1)
            if ci != ColorInterp.alpha and (d or "").lower() != "alpha"]


def display_bands(src):
    """(bandas para ver el orto, estirar cada banda por separado). Multiespectral: falso color NIR-Rojo-Verde (la
    vegetación sale roja); no hay banda azul para un color natural."""
    if is_multispectral(src):
        r = band_roles(src)
        return [r["nir"], r["red"], r.get("green", r["red"])], True
    return [1, 2, 3], False


def ndvi_components(ortho_path, mc, pc, progress=None):
    """Manchas de vegetación (NDVI > mc["ndvi_threshold"]) del orto entero, a resolución original.

    mc: config `multiespectral`; pc: config `polygonize` (de ahí salen green_speck_m2, green_close_m y
    green_peak_window_m, los mismos que usa el verde del RGB).
    Devuelve (labels int32, transform, área m², NDVI medio, NDVI pico) por mancha, como green_components.
    Ahorra memoria para ortos grandes (ortomosaico_2: 700 M píxeles): lee Rojo y NIR por bloques y guarda el NDVI
    en int16 (x 10000)."""
    t = mc.get("ndvi_threshold", 0.30)
    with rasterio.open(ortho_path) as src:
        roles = band_roles(src)
        h, w = src.height, src.width
        transform = src.transform
        nd = np.zeros((h, w), np.int16)  # NDVI x 10000; fuera de datos: -10000
        for y in range(0, h, ROWS):
            win = Window(0, y, w, min(ROWS, h - y))
            red = src.read(roles["red"], window=win).astype(np.float32)
            nir = src.read(roles["nir"], window=win).astype(np.float32)
            valid = src.dataset_mask(window=win) > 0
            v = (nir - red) / np.maximum(nir + red, 1e-9)
            v[~valid | (nir + red <= 0)] = -1
            nd[y:y + win.height] = np.round(v * 10000).astype(np.int16)
            if progress:
                progress(y + win.height, h)
    px = abs(transform.a)
    fg = (nd > t * 10000).astype(np.uint8)
    speck = (pc.get("green_speck_m2", 0) or 0) / (px * px)
    if speck > 1:  # motas: como en green_components, se borran antes del cierre
        fg = _remove_specks(fg, speck)
    k = max(1, round(pc.get("green_close_m", 0.3) / px)) | 1
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    del fg
    areas = stats[:, cv2.CC_STAT_AREA].astype(np.float64) * px * px
    areas[0] = 0
    # medio y pico solo sobre los píxeles de alguna mancha (unos pocos %): mucho más rápido que en todo el orto
    kp = max(1, round(pc.get("green_peak_window_m", 0.1) / px))
    inside = labels > 0
    ids = labels[inside]
    vals = nd[inside].astype(np.float32) / 10000
    mean = np.bincount(ids, weights=vals, minlength=n) / np.maximum(np.bincount(ids, minlength=n), 1)
    del vals
    if kp > 1:  # el pico se mide promediado (un píxel suelto no define el pico)
        nd = cv2.blur(nd, (kp, kp))
    peak = np.full(n, -1.0, np.float32)
    np.maximum.at(peak, ids, nd[inside].astype(np.float32) / 10000)
    del nd, inside, ids
    print(f"Vegetación (NDVI > {t:.2f}): {n - 1} manchas a {px:.2f} m/px | {areas.sum():.0f} m²")
    return labels, transform, areas, mean, peak


def _remove_specks(fg, min_px):
    """Borra los grupos conexos de menos de min_px píxeles. Por franjas: sobre el orto entero, con millones de motas,
    OpenCV llegó a 17 GB en ortomosaico_4 (2026-11-19). El resultado es el mismo que de una vez: cada franja suma un
    margen de min_px + 2 filas, y un grupo conexo con al menos min_px píxeles tiene min_px de ellos a menos de
    min_px pasos de cualquiera de sus píxeles, así que dentro de la franja ya se ve que no es mota."""
    h = fg.shape[0]
    m = int(min_px) + 2
    out = np.zeros_like(fg)
    for y in range(0, h, ROWS):
        rows = min(ROWS, h - y)
        y0, y1 = max(0, y - m), min(h, y + rows + m)
        _, lab, st, _ = cv2.connectedComponentsWithStats(fg[y0:y1], connectivity=8)
        keep = st[:, cv2.CC_STAT_AREA] >= min_px
        keep[0] = False
        out[y:y + rows] = keep[lab[y - y0:y - y0 + rows]]
    return out


def polygonize_ndvi(components, mc, crs):
    """Polígonos de las manchas que pasan área mínima y NDVI pico mínimo. Cada mancha es un polígono (source
    "ndvi", sin modelo: confianza 0)."""
    labels, transform, areas, mean, peak = components
    ok = (areas >= mc.get("ndvi_min_area_m2", 0.1)) & (peak >= mc.get("ndvi_min_peak", 0.30))
    ok[0] = False
    lut = np.where(ok, np.arange(len(ok), dtype=np.int32), 0).astype(np.int32)
    groups = lut[labels]
    parts = _shapes_by_strips(groups)  # por franjas: shapes de una vez congelaba la app (ver la función)
    del groups
    to_world = [transform.a, transform.b, transform.d, transform.e, transform.c, transform.f]
    tol = abs(transform.a) / 2
    rows = []
    for l, ps in parts.items():
        poly = affine_transform(unary_union(ps), to_world).simplify(tol)
        rows.append({"geometry": poly, "confidence": 0.0, "area_m2": poly.area, "source": "ndvi", "metodo": "ndvi",
                     "ndvi_medio": round(float(mean[l]), 3), "ndvi_pico": round(float(peak[l]), 3)})
    print(f"Manchas por NDVI: {len(rows)} (de {len(areas) - 1})")
    if not rows:
        return gpd.GeoDataFrame({"confidence": [], "area_m2": [], "source": [], "metodo": []}, geometry=[], crs=crs)
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)
