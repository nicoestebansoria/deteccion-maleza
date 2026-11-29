"""Servidor local de teselas XYZ del ortomosaico, para verlo en el mapa con su resolución original.

La vista previa (mapa.ortho_preview) es una sola imagen reducida y alcanza para zooms lejanos; de cerca,
Leaflet pide teselas de 256 px a http://127.0.0.1:<puerto>/<clave>/{z}/{x}/{y}.webp.

Velocidad (2026-11-29): los ortos no traen overviews, y sin ellas una tesela alejada tiene que leer y promediar
millones de píxeles (z18: 0.4-1.2 s por tesela, varios segundos por pantalla). Ahora:
- al registrar un orto se arman sus overviews en segundo plano, una sola vez, en <outputs>/_vista_mapa/: un VRT que
  apunta al orto más su .ovr. El orto original no se toca. Tarda 3-9 s y ocupa ~1/3 del orto.
- cada tesela se lee del orto ya reducida (src.read con out_shape, que sí usa las overviews; el WarpedVRT de antes no
  las usaba) y se reproyecta a EPSG:3857 solo esa imagen chica. Con overviews: z16-22 en 5-50 ms por tesela.
- caché en memoria de las teselas ya dibujadas (LRU por bytes).
"""
import hashlib
import io
import math
import os
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import rasterio
from affine import Affine
from PIL import Image
from rasterio.enums import Resampling
from rasterio.shutil import copy as raster_copy
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from maleza.mapa import PREVIEW_MAX_PX, stretch_8bit, stretch_limits
from maleza.multiespectral import display_bands

TILE = 256
ORIGIN = math.pi * 6378137  # medio ancho del mundo en Web Mercator (m)
OVERVIEW_LEVELS = (2, 4, 8, 16, 32, 64, 128)
OVERVIEW_MIN_PX = 2048  # ortos más chicos no necesitan overviews
CACHE_BYTES = 256 * 2**20
OVERSAMPLE = 1.5  # se lee el orto a 1.5x la resolución de la tesela y se reproyecta bilineal: sin serrucho
MAX_RENDERS = max(2, min(8, os.cpu_count() or 2))  # teselas dibujándose a la vez (cada una ocupa memoria)


def _empty_tile():
    buf = io.BytesIO()
    Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0)).save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


EMPTY_TILE = _empty_tile()


def tile_bounds(z, x, y):
    size = 2 * ORIGIN / 2 ** z
    minx, maxy = -ORIGIN + x * size, ORIGIN - y * size
    return minx, maxy - size, minx + size, maxy


def _zoom_for(res_m, lat):
    """Primer zoom cuyo píxel de tesela en el terreno es igual o más chico que res_m."""
    return math.ceil(math.log2(2 * ORIGIN * math.cos(math.radians(lat)) / (TILE * res_m)))


def overview_path(path, cache_dir):
    """VRT con overviews para `path` en cache_dir. La clave incluye tamaño y fecha: si el orto cambia, se rearma."""
    st = os.stat(path)
    ident = f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}"
    return os.path.join(cache_dir, hashlib.md5(ident.encode()).hexdigest()[:16] + ".vrt")


def build_overviews(path, vrt):
    """Arma vrt (apunta a path) y vrt.ovr con las overviews. Escribe con nombres temporales y renombra al final: si
    se corta a la mitad no queda un VRT a medias que parezca listo."""
    os.makedirs(os.path.dirname(vrt), exist_ok=True)
    tmp = vrt[:-4] + f".tmp{threading.get_ident()}.vrt"
    with rasterio.open(path) as src:
        dtype, size = src.dtypes[0], max(src.width, src.height)
    levels = [f for f in OVERVIEW_LEVELS if size / f >= TILE] or [2]
    env = {"COMPRESS_OVERVIEW": "DEFLATE", "INTERLEAVE_OVERVIEW": "PIXEL", "GDAL_NUM_THREADS": "ALL_CPUS",
           "PREDICTOR_OVERVIEW": "3" if dtype.startswith("float") else "2", "BIGTIFF_OVERVIEW": "IF_SAFER"}
    try:
        raster_copy(path, tmp, driver="VRT")
        with rasterio.Env(**env), rasterio.open(tmp, "r+") as ds:
            ds.build_overviews(levels, Resampling.average)
        os.replace(tmp + ".ovr", vrt + ".ovr")
        os.replace(tmp, vrt)
    finally:
        for f in (tmp, tmp + ".ovr"):
            if os.path.exists(f):
                os.remove(f)


class TileServer:
    def __init__(self, cache_dir=None):
        """cache_dir: carpeta para las overviews (None: sin overviews, se lee siempre el orto)."""
        self.cache_dir = cache_dir
        self.orthos = {}  # clave -> {"path", "read" (orto u overviews), "bounds" (3857), "res" (m/px), "bands", ...}
        self._cache, self._cache_bytes = OrderedDict(), 0
        self._lock = threading.Lock()
        self._renders = threading.Semaphore(MAX_RENDERS)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    key, z, x, y = self.path.split("?")[0].strip("/").removesuffix(".webp").split("/")
                    body = server.tile(key, int(z), int(x), int(y))
                except Exception:
                    body = None
                if body is None:  # fuera del orto o sin datos: tesela transparente (con un 404 el mapa anota un error)
                    body = EMPTY_TILE
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "image/webp")
                    # el mapa (MapLibre) pide las teselas con fetch desde una página file://: sin esto CORS las bloquea
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Cache-Control", "max-age=3600")
                    self.end_headers()
                    self.wfile.write(body)
                except ConnectionError:  # Leaflet cancela las teselas que dejan de verse al mover el mapa
                    pass

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):  # conexiones cortadas: no ensuciar el log
                pass

        self.httpd = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def register(self, path):
        """Devuelve (url de teselas para Leaflet, zoom nativo máximo, zoom desde el que conviene pedir teselas).
        No espera a las overviews: se arman en segundo plano y las teselas las usan apenas están."""
        key = hashlib.md5(path.encode()).hexdigest()[:12]
        if key not in self.orthos:
            with rasterio.open(path) as src:
                bounds = transform_bounds(src.crs, "EPSG:3857", *src.bounds)
                # resolución en metros sobre el terreno (en ortos geográficos se aproxima desde grados)
                res = src.res[0] * (111_320 if src.crs.is_geographic else 1)
                size = max(src.width, src.height)
                bands, per_band = display_bands(src)  # multiespectral: falso color NIR-Rojo-Verde
                stretch = None
                if src.dtypes[0] != "uint8" or per_band:  # estirar al rango 2-98% (igual que la vista previa)
                    stretch = stretch_limits(src.read(bands, out_shape=(3, 512, 512)), per_band)
                has_overviews = bool(src.overviews(1))
            lat = math.degrees(math.atan(math.sinh(((bounds[1] + bounds[3]) / 2) / ORIGIN)))
            native = _zoom_for(res, lat)
            # la vista previa tiene PREVIEW_MAX_PX de lado: las teselas valen la pena desde que se ve más fino que ella.
            # Margen de 1.5: la vista previa está comprimida y reproyectada, se ve borrosa un poco antes.
            preview_res = res * max(size / PREVIEW_MAX_PX, 1)
            min_zoom = max(min(_zoom_for(preview_res * 1.5, lat), native), 12)
            o = {"path": path, "read": path, "bounds": bounds, "res": res, "bands": bands, "per_band": per_band,
                 "stretch": stretch, "native_zoom": native, "min_zoom": min_zoom}
            self.orthos[key] = o
            if self.cache_dir and not has_overviews and size > OVERVIEW_MIN_PX:
                threading.Thread(target=self._prepare_overviews, args=(o,), daemon=True).start()
        o = self.orthos[key]
        url = f"http://127.0.0.1:{self.httpd.server_port}/{key}/{{z}}/{{x}}/{{y}}.webp"
        return url, o["native_zoom"], o["min_zoom"]

    def _prepare_overviews(self, o):
        try:
            vrt = overview_path(o["path"], self.cache_dir)
            if not os.path.exists(vrt):
                build_overviews(o["path"], vrt)
            o["read"] = vrt
        except Exception as e:  # sin overviews anda igual, más lento de lejos
            print(f"No se pudieron armar las overviews de {o['path']}: {e}")

    def tile(self, key, z, x, y):
        """Tesela en WebP (bytes), de la caché si ya se dibujó. None si cae fuera del orto o no tiene datos."""
        ck = (key, z, x, y)
        with self._lock:
            if ck in self._cache:
                self._cache.move_to_end(ck)
                return self._cache[ck]
        with self._renders:
            body = self.render(key, z, x, y)
        with self._lock:
            if ck not in self._cache:
                self._cache[ck] = body
                self._cache_bytes += len(body or b"")
                while self._cache_bytes > CACHE_BYTES and self._cache:
                    self._cache_bytes -= len(self._cache.popitem(last=False)[1] or b"")
        return body

    def render(self, key, z, x, y):
        o = self.orthos.get(key)
        if o is None:
            return None
        minx, miny, maxx, maxy = tile_bounds(z, x, y)
        b = o["bounds"]
        if maxx <= b[0] or minx >= b[2] or maxy <= b[1] or miny >= b[3]:
            return None
        with rasterio.open(o["read"]) as src:
            # ventana del orto que cubre la tesela (en su CRS), recortada a la imagen
            want = from_bounds(*transform_bounds("EPSG:3857", src.crs, minx, miny, maxx, maxy), transform=src.transform)
            c0, r0 = max(math.floor(want.col_off), 0), max(math.floor(want.row_off), 0)
            c1 = min(math.ceil(want.col_off + want.width), src.width)
            r1 = min(math.ceil(want.row_off + want.height), src.height)
            if c1 <= c0 or r1 <= r0:
                return None
            win = Window(c0, r0, c1 - c0, r1 - r0)
            # tamaño de lectura: ~OVERSAMPLE veces la tesela, nunca más que la resolución original
            k = min(TILE * OVERSAMPLE / max(want.width, want.height), 1)
            out_w, out_h = max(1, round(win.width * k)), max(1, round(win.height * k))
            # de lejos promedio (como antes); de cerca no hay nada que promediar
            resampling = Resampling.average if k < 1 else Resampling.nearest
            data = src.read(o["bands"], window=win, out_shape=(3, out_h, out_w), resampling=resampling)
            mask = src.dataset_mask(window=win, out_shape=(out_h, out_w), resampling=Resampling.nearest)
            if not mask.any():
                return None
            src_transform = src.window_transform(win) @ Affine.scale(win.width / out_w, win.height / out_h)
            crs = src.crs
        px = (maxx - minx) / TILE
        common = dict(src_transform=src_transform, src_crs=crs, dst_transform=from_origin(minx, maxy, px, px),
                      dst_crs="EPSG:3857")
        rgb = np.zeros((3, TILE, TILE), data.dtype)
        alpha = np.zeros((TILE, TILE), np.uint8)
        reproject(data, rgb, resampling=Resampling.bilinear, **common)
        reproject(mask, alpha, resampling=Resampling.nearest, **common)
        if not alpha.any():
            return None
        if o["stretch"]:
            rgb = stretch_8bit(rgb, o["per_band"], o["stretch"])
        buf = io.BytesIO()
        Image.fromarray(np.dstack([np.moveaxis(rgb.astype(np.uint8), 0, -1), alpha])).save(buf, format="WEBP",
                                                                                             quality=88)
        return buf.getvalue()

    def close(self):
        self.httpd.shutdown()
