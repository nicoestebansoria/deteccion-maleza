"""Ubica la config actual de config.yaml en calibracion.csv y muestra las alternativas que la mejoran.

Uso:  .venv/Scripts/python .claude/skills/calibrar/scripts/comparar.py [ruta/calibracion.csv] [--recall-min 0.95]

Sin ruta usa outputs/<orto o1>/calibracion.csv. "Mejora" = no baja el recall y tiene menos falsas estimadas
(falsas_est si hay revisión rápida; si no, manchas_falsas). Asume que las manchas sin detección están activadas
(casilla de la app prendida por defecto).
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd
import yaml

KEYS = {  # columna del csv -> (sección, clave) en config.yaml
    "exg_threshold": ("polygonize", "exg_threshold"),
    "green_close_m": ("polygonize", "green_close_m"),
    "conf": ("predict", "conf"),
    "green_min_peak": ("polygonize", "green_min_peak"),
    "green_min_area_m2": ("polygonize", "green_min_area_m2"),
    "green_orphan_min_m2": ("polygonize", "green_orphan_min_m2"),
    "green_orphan_min_peak": ("polygonize", "green_orphan_min_peak"),
}
SHOW = list(KEYS) + ["recall", "recall_val", "precision", "manchas", "manchas_falsas", "prec_revisada",
                     "reales_est", "falsas_est"]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", nargs="?")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--recall-min", type=float, help="piso de recall para las alternativas (default: el actual)")
    ap.add_argument("-n", type=int, default=10)
    a = ap.parse_args()

    cfg = yaml.safe_load(open(a.config, encoding="utf-8"))
    path = a.csv or os.path.join(cfg["paths"]["outputs_dir"], Path(cfg["orthos"][0]["path"]).stem, "calibracion.csv")
    df = pd.read_csv(path)
    print(f"{path}: {len(df)} combinaciones (modificado {pd.Timestamp(os.path.getmtime(path), unit='s'):%Y-%m-%d})")

    current = {col: cfg[sec].get(key) for col, (sec, key) in KEYS.items()}
    mask = pd.Series(True, index=df.index)
    for col, val in current.items():
        mask &= (df[col].isna() if val is None else (df[col] - float(val)).abs() < 1e-9)
    cols = [c for c in SHOW if c in df]
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)

    print("\nConfig actual:", ", ".join(f"{k}={v}" for k, v in current.items()))
    if not mask.any():
        off = [c for c, v in current.items() if v is not None and not ((df[c] - float(v)).abs() < 1e-9).any()]
        print(f"No está en la grilla de la calibración. Valores fuera de la grilla: {off}")
        print("Agregarlos a calibrate.GRID y volver a correr `maleza calibrar`, o comparar a mano.")
        base = None
    else:
        base = df[mask].iloc[0]
        print(base[cols].to_frame().T.round(3).to_string(index=False))

    falsas = "falsas_est" if "falsas_est" in df and df["falsas_est"].notna().any() else "manchas_falsas"
    floor = a.recall_min if a.recall_min is not None else (base["recall"] if base is not None else 0.95)
    better = df[df["recall"] >= floor - 1e-9]
    if base is not None:
        better = better[better[falsas] < base[falsas]]
    better = better.sort_values([falsas, "recall"], ascending=[True, False]).head(a.n)
    print(f"\nAlternativas con recall >= {floor:.3f} y menos {falsas} (top {a.n}):")
    print(better[cols].round(3).to_string(index=False) if len(better) else "  ninguna: la config actual ya está en el frente.")
    print("\nOjo: falsas_est / reales_est solo valen para exg_threshold 0.05 y green_close_m 0.3 (la muestra revisada).")


if __name__ == "__main__":
    main()
