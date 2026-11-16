"""Corre el pipeline de la app sobre un orto sin abrir la app y saca recortes de muestra para revisar a ojo.

Uso:
  .venv/Scripts/python .claude/skills/revisar-orto-nuevo/scripts/analizar_orto.py <orto.tif> [--n 24] [--solo-recortes]

Mismo pipeline que la pestaña Detección con la config de config.yaml: detección con review_conf_min, filtro por
predict.conf, green_components + polygonize_green con manchas sin detección (casilla prendida por defecto) y
recorte del borde (border_exclude_m). No usa `maleza predict`, que poligoniza con GrabCut (el método viejo).

Salida en outputs/<orto>/analisis/: poligonos.gpkg, resumen.txt y recortes/*.png. Cada recorte tiene el polígono
en rojo (modelo) o naranja (sin detección) y el nombre dice origen, verde pico y área, para revisarlos con Read.
"""
import argparse
import os
import sys
import time
from pathlib import Path

import maleza  # noqa: F401  (primero: limpia PROJ_LIB/GDAL_DATA de MapWinGIS)
import cv2
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.windows import from_bounds

from maleza.common import load_config
from maleza.mapa import ortho_info
from maleza.polygonize import clip_border, green_components, ortho_footprint, polygonize_green
from maleza.predict import detect_ortho, load_model


def check_info(path, cfg, out):
    info = ortho_info(path)
    out(f"Orto: {path}")
    out(f"  {info['ancho']} x {info['alto']} px, {info['bandas']} bandas ({info['dtype']}), CRS {info['crs']}, "
        f"resolución {info['res']}")
    problems = []
    if info["bandas"] < 3:
        problems.append("ERROR: no es RGB (menos de 3 bandas)")
    if info["geografico"]:
        problems.append("CRS geográfico (grados): reproyectar a UTM (la app lo hace sola con lote.reproject_to_utm)")
    train = cfg["predict"].get("train_resolution_m")
    if train and not info["geografico"] and abs(info["res"][0] - train) / train > 0.3:
        problems.append(f"Resolución {info['res'][0] * 100:.1f} cm/px vs {train * 100:.1f} de entrenamiento: "
                        "las plantas se ven de otro tamaño, la detección puede empeorar")
    for p in problems:
        out("  AVISO: " + p)
    return info, problems


def run_pipeline(path, cfg, out):
    t0 = time.time()
    model = load_model(cfg["predict"]["weights"])
    raw, n_raw = detect_ortho(model, path, cfg, conf=cfg["predict"]["review_conf_min"])
    final = raw[raw["confidence"] >= cfg["predict"]["conf"]].reset_index(drop=True)
    out(f"Detecciones: {n_raw} crudas, {len(raw)} tras deduplicar, {len(final)} con conf >= {cfg['predict']['conf']} "
        f"({time.time() - t0:.0f} s)")
    comps = green_components(path, cfg)
    polys = polygonize_green(final, path, cfg, components=comps, include_orphans=True)
    margin = cfg["polygonize"].get("border_exclude_m", 0)
    if margin:
        polys = clip_border(polys, ortho_footprint(path), margin)
    # superficie verde total vs área con datos: en barbecho es baja; con cultivo, "todo lo verde es maleza" no vale
    _, _, areas, _, _ = comps
    foot = ortho_footprint(path)
    green_frac = float(np.sum(areas[1:])) / foot.area if foot.area else 0
    out(f"Área con datos: {foot.area / 1e4:.2f} ha · verde (todas las manchas, antes de filtros): {green_frac:.1%}")
    if green_frac > 0.10:
        out("  AVISO: mucho verde para un barbecho. Si hay cultivo, el índice de verde va a marcarlo como maleza.")
    out(f"Tiempo total: {time.time() - t0:.0f} s")
    return polys


def summarize(polys, out):
    if not len(polys):
        out("Sin polígonos.")
        return
    out(f"Polígonos: {len(polys)}, {polys['area_m2'].sum():.0f} m²")
    for src, g in polys.groupby("source"):
        out(f"  {src}: {len(g)} polígonos, {g['area_m2'].sum():.0f} m², área mediana {g['area_m2'].median():.2f} m²")
    q = polys["verde_pico"].quantile([0.1, 0.5, 0.9]).round(0).tolist()
    out(f"  verde pico p10/p50/p90: {q}")
    big = polys.nlargest(3, "area_m2")
    out("  más grandes (m²): " + ", ".join(f"{a:.0f}" for a in big["area_m2"]))


def sample(polys, n, seed=0):
    """Muestra estratificada: mitad del modelo, mitad sin detección, repartida por cuartiles de verde pico."""
    rng = np.random.default_rng(seed)
    picks = []
    groups = [g for _, g in polys.groupby("source")]
    per_group = max(1, n // max(1, len(groups)))
    for g in groups:
        bins = np.unique(g["verde_pico"].quantile([0, 0.25, 0.5, 0.75, 1]).to_numpy())
        strata = [g[(g["verde_pico"] >= lo) & (g["verde_pico"] <= hi)] for lo, hi in zip(bins[:-1], bins[1:])] or [g]
        k = -(-per_group // len(strata))  # redondeo hacia arriba; después se recorta a per_group
        got = [s.iloc[rng.choice(len(s), min(k, len(s)), replace=False)] for s in strata if len(s)]
        picks.append(gpd.pd.concat(got).head(per_group))
    return gpd.GeoDataFrame(gpd.pd.concat(picks)).drop_duplicates("geometry").head(n)


def crops(path, polys, out_dir, n, pad_m=2.0, min_px=320):
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".png"):
            os.remove(os.path.join(out_dir, f))
    chosen = sample(polys, n)
    with rasterio.open(path) as src:
        for i, row in enumerate(chosen.itertuples()):
            minx, miny, maxx, maxy = row.geometry.buffer(pad_m).bounds
            win = from_bounds(minx, miny, maxx, maxy, src.transform).round_offsets().round_lengths()
            img = np.moveaxis(src.read([1, 2, 3], window=win, boundless=True), 0, -1).copy()
            inv = ~src.window_transform(win)
            scale = max(1.0, min_px / max(img.shape[:2]))
            img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
            color = (255, 140, 0) if row.source == "exg" else (255, 0, 0)
            for p in getattr(row.geometry, "geoms", [row.geometry]):
                for ring in [p.exterior, *p.interiors]:
                    pts = np.array([inv * c for c in ring.coords]) * scale
                    cv2.polylines(img, [pts.astype(np.int32)], True, color, 1)
            name = f"{i:02d}_{row.source}_pico{row.verde_pico}_{row.area_m2:.2f}m2.png"
            cv2.imwrite(os.path.join(out_dir, name), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    return len(chosen)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("orto")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--n", type=int, default=24, help="cantidad de recortes")
    ap.add_argument("--solo-recortes", action="store_true", help="reusar poligonos.gpkg de una corrida anterior")
    a = ap.parse_args()

    cfg = load_config(a.config)
    path = os.path.abspath(a.orto)
    out_dir = os.path.join(cfg["paths"]["outputs_dir"], Path(path).stem, "analisis")
    os.makedirs(out_dir, exist_ok=True)
    lines = []

    def out(msg):
        print(msg, flush=True)
        lines.append(msg)

    info, problems = check_info(path, cfg, out)
    if info["bandas"] < 3 or info["geografico"]:
        sys.exit("Corregir el orto antes de seguir (ver avisos).")
    gpkg = os.path.join(out_dir, "poligonos.gpkg")
    if a.solo_recortes:
        polys = gpd.read_file(gpkg)
    else:
        polys = run_pipeline(path, cfg, out)
        if len(polys):
            polys.to_file(gpkg, driver="GPKG")
    summarize(polys, out)
    if len(polys):
        k = crops(path, polys, os.path.join(out_dir, "recortes"), a.n)
        out(f"{k} recortes en {os.path.join(out_dir, 'recortes')}")
    if not a.solo_recortes:
        with open(os.path.join(out_dir, "resumen.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
