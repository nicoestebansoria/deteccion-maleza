"""Verifica una salida de export_for_monitor contra lo que el perfil (PROFILES) dice que tiene que tener.

Uso:  .venv/Scripts/python .claude/skills/verificar-prescripcion/scripts/verificar.py <carpeta_o_zip> [--monitor KEY]

<carpeta_o_zip> es <lote>_<monitor>/ o <lote>_<monitor>.zip (lo que arma la app en outputs/<orto>/prescripcion/).
Si se pasa la carpeta y existe el .zip al lado, también compara que tengan el mismo contenido.
Sale con código 1 si hay errores. No reemplaza la prueba en máquina: solo controla que el archivo sea el que la app
pretende generar según docs/prescripciones_monitores.md.
"""
import argparse
import os
import struct
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

import maleza  # noqa: F401  (primero: limpia PROJ_LIB/GDAL_DATA de MapWinGIS)
import numpy as np
import geopandas as gpd

from maleza.prescripcion import PROFILES, RATE_FIELD, UNITS, WGS84_PRJ

ERR, WARN, OK = [], [], []


def err(msg):
    ERR.append(msg)


def warn(msg):
    WARN.append(msg)


def ok(msg):
    OK.append(msg)


def read_dbf_fields(path):
    with open(path, "rb") as f:
        head = f.read(32)
        n_rec, head_len, rec_len = struct.unpack("<IHH", head[4:12])
        fields = []
        while True:
            d = f.read(32)
            if not d or d[0] == 0x0D:
                break
            name = d[:11].split(b"\0")[0].decode("ascii", "replace")
            fields.append((name, chr(d[11]), d[16], d[17]))
        f.seek(head_len)
        recs = [f.read(rec_len) for _ in range(n_rec)]
    return head[0], n_rec, fields, recs


def shp_type(path):
    with open(path, "rb") as f:
        f.seek(32)
        return struct.unpack("<i", f.read(4))[0]


def is_ascii_short(name):
    return all(c.isascii() and (c.isalnum() or c in "-_.") for c in name)


def check_shapefile(shp, monitor):
    base = os.path.splitext(shp)[0]
    name = os.path.basename(base)
    for ext in (".shp", ".shx", ".dbf", ".prj"):
        if not os.path.exists(base + ext):
            err(f"Falta {name}{ext}")
    if not is_ascii_short(name):
        err(f"Nombre con caracteres no ASCII o raros: {name!r}")
    if os.path.exists(base + ".prj"):
        prj = open(base + ".prj", encoding="ascii", errors="replace").read().strip()
        (ok if prj == WGS84_PRJ else err)(".prj = WGS84 en WKT de ESRI" if prj == WGS84_PRJ
                                          else f".prj distinto del WGS84 de ESRI esperado: {prj[:80]}…")
    t = shp_type(shp)
    (ok if t == 5 else err)(f"Tipo de shape {t} (esperado 5 = Polygon)")

    version, n_rec, fields, recs = read_dbf_fields(base + ".dbf")
    if version != 3:
        warn(f"DBF versión {version} (esperado 3, dBase III)")
    gdf = gpd.read_file(shp)
    if len(gdf) != n_rec:
        err(f"El .dbf tiene {n_rec} registros y el .shp {len(gdf)}")

    if monitor.as_boundary:
        exp = [("rx", "N", 5, 4)]
        (ok if fields == exp else err)(f"Campos DBF {fields} (esperado {exp}, como el archivo de Avansys)")
        vals = [r[1:].decode("ascii").strip() for r in recs]
        shown = sorted(set(vals))[:5]
        (ok if vals == ["0.000"] else err)(f"Valores de rx {shown} en {len(vals)} registros (esperado ['0.000'] en 1)")
        (ok if len(gdf) == 1 else err)(f"{len(gdf)} registros (esperado 1 multiparte)")
        cpg = base + ".cpg"
        if not os.path.exists(cpg):
            err("Falta el .cpg ISO-8859-1 (el archivo de Avansys lo trae)")
        elif open(cpg).read().strip() != "ISO-8859-1":
            err(f".cpg = {open(cpg).read().strip()!r} (esperado ISO-8859-1)")
        if not (len(name) > 9 and name[:8].isdigit() and name[8] == "-"):
            err(f"Nombre {name!r}: el perfil de límite usa AAAAMMDD-<lote>, como Avansys")
    else:
        exp = [(RATE_FIELD, "N", 10, 2)]
        (ok if fields == exp else err)(f"Campos DBF {fields} (esperado {exp})")
        if os.path.exists(base + ".cpg"):
            warn("Hay un .cpg que el perfil no genera (¿export viejo?)")

    if not len(gdf):
        err("El shapefile no tiene polígonos")
        return
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        err(f"CRS leído: {gdf.crs} (esperado EPSG:4326)")
    minx, miny, maxx, maxy = gdf.total_bounds
    if not (-180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90):
        err(f"Coordenadas fuera de rango lon/lat: {gdf.total_bounds} (¿quedó en UTM?)")
    elif not (-74 <= minx and maxx <= -53 and -56 <= miny and maxy <= -21):
        warn(f"Coordenadas fuera de Argentina: {np.round(gdf.total_bounds, 4)}")
    invalid = (~gdf.is_valid).sum()
    (ok if not invalid else err)(f"{invalid} geometrías inválidas")

    parts = sum(len(getattr(g, "geoms", [g])) for g in gdf.geometry)
    rings = sum(len(p.interiors) for g in gdf.geometry for p in getattr(g, "geoms", [g]))
    if not monitor.as_boundary:
        multi = (gdf.geom_type == "MultiPolygon").sum()
        (ok if not multi else err)(f"{multi} filas multiparte (el perfil escribe una fila por polígono)")
    if monitor.max_polys:
        (ok if parts <= monitor.max_polys else err)(
            f"{parts} polígonos (máximo del perfil: {monitor.max_polys})")
    else:
        ok(f"{parts} polígonos (el perfil no tiene máximo)")
    if not monitor.holes:
        rates = gdf[RATE_FIELD] if RATE_FIELD in gdf else None
        weed = gdf[rates == rates.max()] if rates is not None and rates.nunique() > 1 else gdf
        weed_rings = sum(len(p.interiors) for g in weed.geometry for p in getattr(g, "geoms", [g]))
        (ok if not weed_rings else err)(
            f"{weed_rings} huecos en la zona de maleza (el perfil pide maleza sin anillos)")
    else:
        ok(f"{rings} huecos (el perfil los admite)")
    if RATE_FIELD in gdf and not monitor.as_boundary:
        counts = gdf[RATE_FIELD].value_counts().sort_index()
        ok("Dosis: " + ", ".join(f"{r:g} ({n} pol.)" for r, n in counts.items()))
        if counts.index.nunique() == 1:
            ok("Una sola dosis: sin fondo (va solo si se marcó la casilla)")
    small = (gdf.to_crs(gdf.estimate_utm_crs()).area < 1).sum()
    if small:
        warn(f"{small} polígonos de menos de 1 m²")


def check_isoxml(root):
    task = os.path.join(root, "TASKDATA")
    xml_p, bin_p = os.path.join(task, "TASKDATA.XML"), os.path.join(task, "GRD00001.BIN")
    for p in (xml_p, bin_p):
        if not os.path.exists(p):
            err(f"Falta {os.path.relpath(p, root)}")
            return
    tree = ET.parse(xml_p).getroot()
    v = (tree.get("VersionMajor"), tree.get("VersionMinor"))
    (ok if v == ("3", "3") else warn)(f"ISOXML versión {'.'.join(v)}")
    tsk = tree.find("TSK")
    grd = tsk.find("GRD") if tsk is not None else None
    if grd is None:
        err("No hay TSK/GRD")
        return
    (ok if grd.get("I") == "1" else err)(f"Grilla tipo {grd.get('I')} (esperado 1)")
    ncols, nrows = int(grd.get("E")), int(grd.get("F"))
    data = np.fromfile(bin_p, dtype=np.uint8)
    (ok if data.size == ncols * nrows else err)(f"BIN de {data.size} bytes; grilla {ncols}x{nrows} = {ncols * nrows}")
    codes = set(np.unique(data).tolist())
    tzn = {int(z.get("A")): z for z in tsk.findall("TZN")}
    (ok if codes <= set(tzn) else err)(f"Códigos en el BIN {sorted(codes)}; TZN definidas {sorted(tzn)}")
    (ok if {0, 1, 2} <= set(tzn) else err)("TZN 0 (fuera), 1 (fondo) y 2 (maleza)")
    ddis = {int(p.get("A"), 16) for z in tzn.values() for p in z.findall("PDV")}
    valid = {d for d, _ in UNITS.values()}
    (ok if ddis <= valid and len(ddis) == 1 else err)(f"DDI {sorted(ddis)} (válidos: {sorted(valid)}, uno solo)")
    if 2 in tzn and 2 not in codes:
        warn("Ninguna celda de maleza en el BIN")
    lat, lon = float(grd.get("A")), float(grd.get("B"))
    if not (-56 <= lat <= -21 and -74 <= lon <= -53):
        warn(f"Esquina SO de la grilla fuera de Argentina: {lat}, {lon}")
    grid = data.reshape(nrows, ncols) if data.size == ncols * nrows else None
    if grid is not None and (grid[0] == 0).all() and (grid[-1] != 0).any():
        warn("Primera fila del BIN vacía y la última con datos: revisar el orden (la primera celda es la esquina SO)")
    pfd = tree.find("PFD")
    if pfd is None or pfd.find("PLN") is None:
        err("Falta el límite del lote (PFD/PLN)")
    ok(f"Celdas: fuera {int((data == 0).sum())}, fondo {int((data == 1).sum())}, maleza {int((data == 2).sum())}")


def check_dji(root):
    shp_dir, rx_dir = os.path.join(root, "DJI", "Shapefile"), os.path.join(root, "DJI", "Rx")
    shps = [f for f in os.listdir(shp_dir) if f.endswith(".shp")] if os.path.isdir(shp_dir) else []
    tifs = [f for f in os.listdir(rx_dir) if f.endswith(".tif")] if os.path.isdir(rx_dir) else []
    (ok if len(shps) == 1 else err)(f"DJI/Shapefile: {len(shps)} .shp (esperado 1, el límite)")
    (ok if len(tifs) == 1 else err)(f"DJI/Rx: {len(tifs)} .tif (esperado 1, la dosis)")
    if shps:
        g = gpd.read_file(os.path.join(shp_dir, shps[0]))
        (ok if g.crs and g.crs.to_epsg() == 4326 else err)(f"Límite en {g.crs}")
    if tifs:
        import rasterio
        with rasterio.open(os.path.join(rx_dir, tifs[0])) as src:
            (ok if src.crs and src.crs.to_epsg() == 4326 else err)(f"GeoTIFF en {src.crs}")
            a = src.read(1)
            ok(f"GeoTIFF {src.width}x{src.height}, dosis presentes: {sorted(np.unique(a).tolist())[:6]}")


def find_shapefiles(root):
    return [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.lower().endswith(".shp")]


def check_folder(root, key):
    monitor = PROFILES[key]
    ok(f"Perfil {key}: {monitor.label} (formato {monitor.format}, carpeta '{monitor.folder or '(raíz)'}')")
    if monitor.format == "shp":
        shps = find_shapefiles(root)
        if len(shps) != 1:
            err(f"{len(shps)} shapefiles en la salida (esperado 1)")
        for shp in shps:
            rel = os.path.relpath(os.path.dirname(shp), root).replace("\\", "/")
            rel = "" if rel == "." else rel
            (ok if rel == monitor.folder else err)(f"Carpeta del shapefile '{rel or '(raíz)'}' "
                                                    f"(esperada '{monitor.folder or '(raíz)'}')")
            check_shapefile(shp, monitor)
    elif monitor.format == "isoxml":
        check_isoxml(root)
    elif monitor.format == "dji":
        check_dji(root)
    else:
        err(f"La app no genera archivos para {monitor.label}")


def zip_matches(folder, zip_path):
    on_disk = {os.path.relpath(os.path.join(d, f), folder).replace("\\", "/")
               for d, _, fs in os.walk(folder) for f in fs}
    with zipfile.ZipFile(zip_path) as z:
        in_zip = {n.replace("\\", "/") for n in z.namelist() if not n.endswith("/")}
    if on_disk == in_zip:
        ok(f"El .zip tiene lo mismo que la carpeta ({len(in_zip)} archivos), listo para descomprimir en la raíz")
    else:
        err(f"Carpeta y .zip difieren: solo carpeta {sorted(on_disk - in_zip)}, solo zip {sorted(in_zip - on_disk)}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("salida", help="carpeta <lote>_<monitor> o su .zip")
    ap.add_argument("--monitor", help="clave de PROFILES; por defecto se deduce del sufijo del nombre")
    a = ap.parse_args()
    path = os.path.abspath(a.salida.rstrip("/\\"))
    stem = os.path.basename(path)[:-4] if path.lower().endswith(".zip") else os.path.basename(path)
    key = a.monitor or next((k for k in sorted(PROFILES, key=len, reverse=True) if stem.endswith("_" + k)), None)
    if key not in PROFILES:
        sys.exit(f"No pude deducir el monitor de {stem!r}. Pasá --monitor (claves: {', '.join(PROFILES)})")

    if path.lower().endswith(".zip"):
        tmp = tempfile.mkdtemp(prefix="rx_")
        with zipfile.ZipFile(path) as z:
            z.extractall(tmp)
        check_folder(tmp, key)
    else:
        check_folder(path, key)
        if os.path.exists(path + ".zip"):
            zip_matches(path, path + ".zip")
        else:
            warn("No está el .zip al lado de la carpeta")

    for tag, items in (("OK", OK), ("AVISO", WARN), ("ERROR", ERR)):
        for m in items:
            print(f"[{tag}] {m}")
    print(f"\n{len(ERR)} errores, {len(WARN)} avisos. "
          "Esto no valida la carga en el monitor: probar en máquina con agua y un archivo chico.")
    sys.exit(1 if ERR else 0)


if __name__ == "__main__":
    main()
