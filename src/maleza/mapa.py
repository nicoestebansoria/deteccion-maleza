"""Mapa (Leaflet vía folium) y datos del ortomosaico para la app (sin UI).

La página del mapa se carga una sola vez (build_base_map). Después la app le manda cada capa por runJavaScript
(ortho_js, layer_js + *_layer) y solo cuando esa capa cambió: no se recarga la página al pasar de un paso a otro, al
prender una capa ni al editar celdas (pedido del usuario, 2026-11-19)."""
import glob
import io
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor

import folium
import geopandas as gpd
import numpy as np
import rasterio
from branca.element import MacroElement
from folium.plugins import Draw
from jinja2 import Template
from PIL import Image
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds
from rasterio.warp import calculate_default_transform, reproject, transform_bounds
from rasterio.windows import Window, from_bounds

from maleza.lote import perimeter_in
from maleza.multiespectral import display_bands, is_multispectral

PREVIEW_MAX_PX = 2048
PREVIEW_WORKERS = min(8, os.cpu_count() or 1)  # más de 8 hilos no acelera (medido con los ortos reales)
SAT_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
LOT_LABEL_STYLE = ("transform:translate(-50%,-50%);width:max-content;background:rgba(0,0,0,.6);color:#fff;"
                   "padding:1px 6px;border-radius:3px;font:12px sans-serif")
DRAWN_PREFIX = "RECORTE_DIBUJADO:"  # así avisa el mapa a la app, por la consola de JS, del polígono dibujado
PASS_PREFIX = "PASADA_MARCADA:"  # ídem para la flecha de la pasada: [[latA, lonA], [latB, lonB]], o null si se cancela
PASS_COLOR = "#ffeb3b"
CELL_PREFIX = "CELDA_CLICK:"  # click en el mapa con la edición de celdas activa: [lat, lon]
NO_WEBGL = "MAPA_SIN_WEBGL"  # la página de MapLibre avisa que no hay WebGL2: la app carga la de Leaflet
BOXES_PREFIX = "CAJAS:"  # casilla "Mostrar cajas del modelo" de la leyenda del mapa: "1" o "0"
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")
GRID_STYLE = {"color": "#ffffff", "weight": 0.8, "opacity": 0.45}  # líneas de la grilla de edición
CELL_ADDED_STYLE = {"color": "#ffffff", "weight": 2.5, "fill": False}  # celda agregada a mano
CELL_REMOVED_STYLE = {"color": "#ffffff", "weight": 1.5, "dashArray": "4 4", "fillColor": "#000000",
                      "fillOpacity": 0.45}  # celda sacada a mano: oscurecida, borde punteado
HINT_STYLE = ("position:absolute;top:10px;left:50%;transform:translateX(-50%);z-index:1000;background:rgba(0,0,0,.75);"
              "color:#fff;padding:4px 10px;border-radius:4px;font:13px sans-serif;pointer-events:none")


def _arrow_head(angle_deg):
    """Punta de flecha (SVG) girada angle_deg en sentido horario, con la punta en el centro del ícono."""
    return (f'<svg width="22" height="22" viewBox="-11 -11 22 22" style="transform:translate(-11px,-11px) rotate({angle_deg:.1f}deg);'
            f'overflow:visible"><path d="M0,0 L-8,14 L8,14 Z" fill="{PASS_COLOR}" stroke="#000" stroke-width="1"/></svg>')


def _point_label(text):
    return (f'<div style="transform:translate(-50%,-150%);font:bold 12px sans-serif;color:#000;background:{PASS_COLOR};'
            f'padding:0 4px;border-radius:3px;width:max-content">{text}</div>')


class _MapBridge(MacroElement):
    """Todo lo que el mapa hace después de cargarse, sin recargar la página. Arma las capas vacías y expone
    window.maleza para que la app las llene o las cambie (ver layer_js y ortho_js). También: textos de las
    herramientas de dibujo en castellano, envío del polígono dibujado, flecha de la pasada y clicks de la edición de
    celdas. Va antes del control Draw, que lee los textos al crearse."""
    _template = Template("""{% macro script(this, kwargs) %}
        (function () {
            var map = {{ this._parent.get_name() }};
            var d = L.drawLocal.draw;
            d.toolbar.buttons.polygon = "Dibujar polígono de recorte";
            d.toolbar.buttons.rectangle = "Dibujar rectángulo de recorte";
            d.toolbar.actions = {title: "Cancelar el dibujo", text: "Cancelar"};
            d.toolbar.finish = {title: "Terminar el dibujo", text: "Terminar"};
            d.toolbar.undo = {title: "Borrar el último punto", text: "Borrar último punto"};
            d.handlers.polygon.tooltip = {start: "Hacé click para empezar el recorte",
                cont: "Hacé click para seguir marcando el borde", end: "Hacé click en el primer punto para cerrar"};
            d.handlers.polyline.error = "<strong>Error:</strong> los bordes no se pueden cruzar";
            d.handlers.rectangle.tooltip = {start: "Hacé click y arrastrá para marcar el recorte"};
            d.handlers.simpleshape.tooltip = {end: "Soltá el mouse para terminar"};
            map.on("draw:created", function (e) {
                console.log("{{ this.prefix }}" + JSON.stringify(e.layer.toGeoJSON().geometry));
                // el dibujo no queda en el mapa: la app lo muestra como lote (antes lo borraba la recarga)
                setTimeout(function () { {{ this.drawn_group }}.clearLayers(); }, 0);
            });

            // ---- capas: grupos fijos que la app vacía y vuelve a llenar ----
            var NAMES = {orto: "Ortomosaico", lots: "Lotes", rx: "Prescripción", polys: "Malezas (polígonos)",
                         boxes: "Detecciones (cajas)", pass: "Dirección de la pasada", grid: "Grilla de edición",
                         edits: "Celdas editadas"};
            // orden de dibujo, de abajo hacia arriba. Con canvas todas las capas comparten un lienzo y lo agregado
            // último queda arriba: después de cada cambio se reordena (reorder).
            var ORDER = ["lots", "rx", "polys", "boxes", "pass", "grid", "edits"];
            map.createPane("orto").style.zIndex = 350;  // arriba del satélite y debajo de los polígonos (400)
            var sat = L.tileLayer("{{ this.sat_url }}", {attribution: "Esri World Imagery", maxZoom: 24,
                // en zonas rurales Esri no tiene imagen más fina: de cerca muestra "Map data not available"
                maxNativeZoom: 17}).addTo(map);
            var KEYS = Object.keys(NAMES), byName = {};
            KEYS.forEach(function (k) { byName[NAMES[k]] = KEYS.indexOf(k); });
            var ctl = L.control.layers({"Satélite": sat}, {}, {collapsed: true, sortLayers: true,
                sortFunction: function (a, b, na, nb) { return (byName[na] || 0) - (byName[nb] || 0); }}).addTo(map);
            var groups = {}, listed = {};
            Object.keys(NAMES).forEach(function (k) { groups[k] = L.featureGroup().addTo(map); });
            map.removeLayer(groups.boxes);  // las cajas arrancan ocultas (casilla de la barra de resultados)
            function listIt(k, has) {  // en el control de capas solo figuran las que tienen algo
                if (has && !listed[k]) { ctl.addOverlay(groups[k], NAMES[k]); listed[k] = true; }
                else if (!has && listed[k]) { ctl.removeLayer(groups[k]); listed[k] = false; }
            }
            function reorder() { ORDER.forEach(function (k) { groups[k].bringToFront(); }); }
            map.on("overlayadd", reorder);
            function esc(v) {
                return String(v).replace(/[&<>"]/g, function (c) {
                    return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; });
            }
            function tooltip(fields) {  // [[propiedad, título], ...]; números con el formato local, como antes
                return function (f, layer) {
                    var rows = fields.filter(function (p) { return f.properties[p[0]] != null; }).map(function (p) {
                        var v = f.properties[p[0]];
                        return "<tr><th style='text-align:left;padding-right:6px'>" + p[1] + "</th><td>" +
                               esc(typeof v === "number" ? v.toLocaleString() : v) + "</td></tr>";
                    });
                    if (rows.length) layer.bindTooltip("<table>" + rows.join("") + "</table>", {sticky: true});
                };
            }
            function icon(html) { return L.divIcon({iconSize: [0, 0], className: "", html: html}); }
            var BUILD = {
                lots: function (data) {
                    var out = [L.geoJSON(data, {interactive: false, style: function (f) {
                        return f.properties.elegido ? {color: "#00e5ff", weight: 2.5, fill: false}
                                                    : {color: "#ffffff", weight: 1.5, dashArray: "6 6", fill: false};
                    }})];
                    data.features.forEach(function (f) {  // un tooltip permanente solo se abre en el primer lote
                        out.push(L.marker([f.properties.ly, f.properties.lx], {interactive: false, icon: icon(
                            '<div style="{{ this.lot_label_style }}">' + esc(f.properties.nombre) + "</div>")}));
                    });
                    return out;
                },
                rx: function (data) {
                    return [L.geoJSON(data, {style: function (f) {
                        var w = f.properties.zona === "maleza";
                        return {color: w ? "#b000ff" : "#2e7d32", weight: 1.5, fillOpacity: w ? 0.3 : 0.15};
                    }, onEachFeature: tooltip([["zona", "Zona"], ["rx", "rx"], ["unidad", "Unidad"], ["ha", "ha"]])})];
                },
                polys: function (data) {
                    return [L.geoJSON(data, {style: function (f) {
                        return {color: f.properties.source === "exg" ? "#ff8c00" : "#ff2d2d", weight: 1.5,
                                fillOpacity: 0.35};
                    }, onEachFeature: tooltip([["confidence", "Confianza"], ["area_m2", "Área m²"], ["source", "Origen"],
                                               ["metodo", "Método"], ["verde_pico", "Verde pico"],
                                               ["ndvi_pico", "NDVI pico"]])})];
                },
                boxes: function (data) {
                    return [L.geoJSON(data, {style: function (f) {
                        return {color: f.properties.source === "manual" ? "#00b0ff" : "#ffd400", weight: 1.2,
                                fillOpacity: 0};
                    }, onEachFeature: tooltip([["confidence", "Confianza"], ["source", "Origen"]])})];
                },
                pass: function (p) {
                    return [L.polyline([p.a, p.b], {color: "{{ this.color }}", weight: 3, interactive: false}),
                            L.marker(p.b, {interactive: false, icon: icon(p.arrow)}),
                            L.marker(p.a, {interactive: false, icon: icon(p.label_a)}),
                            L.marker(p.b, {interactive: false, icon: icon(p.label_b)})];
                },
                grid: function (data) {
                    return [L.geoJSON(data, {interactive: false, style: function () { return {{ this.grid_style }}; }})];
                },
                edits: function (data) {
                    return [L.geoJSON(data, {interactive: false, style: function (f) {
                        return f.properties.agregada ? {{ this.added_style }} : {{ this.removed_style }};
                    }})];
                }
            };
            window.maleza = {
                // data: GeoJSON (FeatureCollection) o el objeto de la flecha; null vacía la capa
                set: function (k, data) {
                    groups[k].clearLayers();
                    var has = !!data && (!data.features || data.features.length > 0);
                    if (has) BUILD[k](data).forEach(function (l) { groups[k].addLayer(l); });
                    listIt(k, has);
                    reorder();
                },
                // vista previa (data URI) y teselas a resolución completa desde o.min_zoom; fit: encuadrar el orto
                setOrtho: function (o, fit) {
                    var b = L.latLngBounds([[o.bounds[1], o.bounds[0]], [o.bounds[3], o.bounds[2]]]);
                    groups.orto.clearLayers();
                    groups.orto.addLayer(L.imageOverlay(o.url, b, {pane: "orto"}));
                    if (o.tiles) groups.orto.addLayer(L.tileLayer(o.tiles, {pane: "orto", minZoom: o.min_zoom,
                        maxZoom: 24, maxNativeZoom: o.native_zoom, bounds: b, attribution: "Ortomosaico",
                        keepBuffer: 4}));
                    listIt("orto", true);
                    if (fit) map.fitBounds(b);
                },
                showBoxes: function (on) {
                    if (on) { map.addLayer(groups.boxes); reorder(); } else { map.removeLayer(groups.boxes); }
                },
                setEdit: function (on) { setEdit(on); },
                startDraw: function (t) {  // misma llamada que en la página de MapLibre
                    document.querySelector(".leaflet-draw-draw-" + (t || "polygon"))?.click();
                }
            };

            // ---- flecha de la pasada: click en A, click en B (hacia donde avanza la máquina). Esc cancela ----
            var box = map.getContainer(), editing = false;
            function cursor() { box.style.cursor = (window._passPick || editing) ? "crosshair" : ""; }
            window.malezaCancelPass = function () { if (window._passPick) window._passPick(); };
            window.malezaPickPass = function () {
                window.malezaCancelPass();
                var a = null, line = null, layer = L.layerGroup().addTo(map);
                var tip = L.DomUtil.create("div", "", box);
                tip.style.cssText = "{{ this.hint_style }}";
                tip.innerHTML = "Dirección de la pasada: hacé click en el punto <b>A</b> (Esc cancela)";
                function stop() {
                    map.off("click", click); map.off("mousemove", move);
                    document.removeEventListener("keydown", key);
                    tip.remove(); layer.remove(); window._passPick = null; cursor();
                }
                function click(e) {
                    if (!a) {
                        a = e.latlng;
                        L.circleMarker(a, {radius: 5, color: "#000", weight: 1, fillColor: "{{ this.color }}",
                                           fillOpacity: 1}).addTo(layer);
                        line = L.polyline([a, a], {color: "{{ this.color }}", weight: 3, dashArray: "6 6"}).addTo(layer);
                        tip.innerHTML = "Ahora hacé click en el punto <b>B</b>, hacia donde avanza la máquina";
                        return;
                    }
                    var b = e.latlng;
                    stop();
                    console.log("{{ this.pass_prefix }}" + JSON.stringify([[a.lat, a.lng], [b.lat, b.lng]]));
                }
                function move(e) { if (line) line.setLatLngs([a, e.latlng]); }
                function key(e) { if (e.key === "Escape") { stop(); console.log("{{ this.pass_prefix }}null"); } }
                map.on("click", click); map.on("mousemove", move);
                document.addEventListener("keydown", key);
                window._passPick = stop;
                cursor();
            };

            // ---- edición de celdas: cada click avisa a la app, que decide si la celda se agrega o se saca ----
            var drawing = false, etip = null;
            map.on("draw:drawstart", function () { drawing = true; });
            map.on("draw:drawstop", function () { drawing = false; });
            function setEdit(on) {
                editing = on;
                if (on && !etip) {
                    etip = L.DomUtil.create("div", "", box);
                    etip.style.cssText = "{{ this.edit_hint_style }}";
                    etip.innerHTML = "Edición de celdas: click en una celda para agregarla o sacarla de la prescripción";
                } else if (!on && etip) {
                    etip.remove(); etip = null;
                }
                cursor();
            }
            map.on("click", function (e) {
                if (!editing || drawing || window._passPick) return;  // esos clicks son de otra herramienta
                console.log("{{ this.cell_prefix }}" + JSON.stringify([e.latlng.lat, e.latlng.lng]));
            });
        })();
    {% endmacro %}""")

    def __init__(self, drawn_group):
        super().__init__()
        self._name = "MapBridge"
        self.drawn_group = drawn_group.get_name()
        self.prefix, self.pass_prefix, self.color, self.hint_style = DRAWN_PREFIX, PASS_PREFIX, PASS_COLOR, HINT_STYLE
        self.cell_prefix, self.sat_url, self.lot_label_style = CELL_PREFIX, SAT_URL, LOT_LABEL_STYLE
        self.edit_hint_style = HINT_STYLE.replace("top:10px", "bottom:28px")  # abajo: arriba va el de la pasada
        self.grid_style = json.dumps(GRID_STYLE)
        self.added_style, self.removed_style = json.dumps(CELL_ADDED_STYLE), json.dumps(CELL_REMOVED_STYLE)


def _read_reduced(path, win, out_w, out_h, bands=(1, 2, 3)):
    """Tres bandas (las RGB, o las que diga `bands`) y máscara de datos válidos de `win`, reducidos a out_w x out_h. Lee por franjas en paralelo,
    cada una con su propio handle del archivo: sin overviews hay que descomprimir todo el orto igual, y GDAL lo hace en
    un solo hilo aun con GDAL_NUM_THREADS (probado). En "RGB. Px 2.5" (1 GB): ~60 s de una vez, ~6 s así."""
    sy = win.height / out_h
    edges = np.linspace(0, out_h, PREVIEW_WORKERS * 4 + 1).astype(int)

    def strip(i):
        o0, o1 = edges[i], edges[i + 1]
        if o1 <= o0:
            return o0, o1, None, None
        w = Window(win.col_off, win.row_off + o0 * sy, win.width, (o1 - o0) * sy)
        with rasterio.open(path) as src:
            rgb = src.read(list(bands), window=w, out_shape=(3, o1 - o0, out_w), resampling=Resampling.average)
            mask = src.dataset_mask(window=w, out_shape=(o1 - o0, out_w), resampling=Resampling.nearest)
        return o0, o1, rgb, mask

    with ThreadPoolExecutor(PREVIEW_WORKERS) as pool:
        parts = [p for p in pool.map(strip, range(len(edges) - 1)) if p[2] is not None]
    rgb = np.empty((3, out_h, out_w), parts[0][2].dtype)
    mask = np.empty((out_h, out_w), bool)
    for o0, o1, r, m in parts:
        rgb[:, o0:o1], mask[o0:o1] = r, m > 0
    return rgb, mask


def ortho_preview(path, clip=None):
    """Imagen reducida del ortomosaico (WebP con transparencia) + bounds en WGS84 para superponer en el mapa.

    Lee el orto ya reducido (_read_reduced), en su CRS original, y reproyecta solo esa imagen chica a EPSG:3857.
    Antes se reproyectaba el orto entero con un WarpedVRT y se leía dos veces (colores y máscara): en los ortos
    reales (13000-27000 px, sin overviews) tardaba de 2 a varios minutos; así, de 1 a 6 s (2026-11-17). Igual hay
    que reproyectar: Leaflet estira el ImageOverlay linealmente en Web Mercator, y en UTM la imagen se dibujaría
    girada/corrida (en el orto de prueba, hasta 12 m en las esquinas). Sirve para ortos en cualquier CRS, también
    en grados, así que se puede mostrar antes de terminar la copia en UTM.

    clip: perímetro (GeoDataFrame, cualquier CRS). Lee solo esa ventana y deja transparente lo de afuera: muestra
    el recorte enseguida, sin esperar al orto recortado a resolución completa.
    """
    with rasterio.open(path) as src:
        win = Window(0, 0, src.width, src.height)
        geom = None
        if clip is not None:
            geom = perimeter_in(clip, src.crs)
            win = from_bounds(*geom.bounds, transform=src.transform).round_offsets().round_lengths()
            win = win.intersection(Window(0, 0, src.width, src.height))
        scale = max(max(win.width, win.height) / PREVIEW_MAX_PX, 1)
        out_w, out_h = max(1, int(win.width / scale)), max(1, int(win.height / scale))
        transform = src.window_transform(win) * Affine.scale(win.width / out_w, win.height / out_h)
        crs = src.crs
        bands, per_band = display_bands(src)  # multiespectral: falso color NIR-Rojo-Verde
    rgb, alpha = _read_reduced(path, win, out_w, out_h, bands)
    if geom is not None:
        alpha &= geometry_mask([geom], out_shape=(out_h, out_w), transform=transform, invert=True)
    rgb = stretch_8bit(rgb, per_band)

    left, bottom, right, top = array_bounds(out_h, out_w, transform)
    dst_transform, dst_w, dst_h = calculate_default_transform(crs, "EPSG:3857", out_w, out_h, left, bottom, right, top)
    rgba = np.zeros((4, dst_h, dst_w), np.uint8)  # fuera de la imagen: transparente
    common = dict(src_transform=transform, src_crs=crs, dst_transform=dst_transform, dst_crs="EPSG:3857")
    reproject(rgb, rgba[:3], resampling=Resampling.bilinear, **common)
    reproject(alpha.astype(np.uint8) * 255, rgba[3], resampling=Resampling.nearest, **common)
    buf = io.BytesIO()
    # WebP: ~10 veces más liviano que PNG; la app lo manda al mapa como data URI (ortho_js)
    Image.fromarray(np.moveaxis(rgba, 0, -1)).save(buf, format="WEBP", quality=85)
    # en 3857 el rectángulo está alineado con lon/lat: estos bounds son exactos
    bounds = transform_bounds("EPSG:3857", "EPSG:4326", *array_bounds(dst_h, dst_w, dst_transform))
    return buf.getvalue(), bounds


def stretch_8bit(rgb, per_band=False, limits=None):
    """3 bandas a 8 bits. uint8 queda igual (salvo per_band). Ortos de 16 bits o float: estirar al rango 2-98%, de
    las tres juntas o, con per_band (falso color multiespectral), de cada una. limits: [(lo, hi)] ya calculados."""
    if rgb.dtype == np.uint8 and not per_band:
        return rgb
    if limits is None:
        limits = stretch_limits(rgb, per_band)
    out = np.empty(rgb.shape, np.uint8)
    for i, (lo, hi) in enumerate(limits if per_band else limits * 3):
        out[i] = (np.clip((rgb[i].astype(np.float32) - lo) / max(hi - lo, 1e-9), 0, 1) * 255).astype(np.uint8)
    return out


def stretch_limits(rgb, per_band=False):
    """[(lo, hi)] del 2-98% de los valores > 0: uno por banda con per_band, uno solo para las tres si no."""
    def lim(a):
        a = a[a > 0]
        return tuple(float(v) for v in np.percentile(a, [2, 98])) if a.size else (0.0, 1.0)
    return [lim(b) for b in rgb] if per_band else [lim(rgb)]


def ortho_info(path):
    with rasterio.open(path) as src:
        return {"ancho": src.width, "alto": src.height, "bandas": src.count, "dtype": src.dtypes[0],
                "crs": str(src.crs), "res": src.res, "geografico": bool(src.crs and src.crs.is_geographic),
                "multiespectral": is_multispectral(src),
                "nombres": [d for d in src.descriptions if d and d.lower() != "alpha"]}


def available_weights(cfg):
    runs = cfg["paths"]["runs_dir"]
    found = sorted(glob.glob(os.path.join(runs, "**", "weights", "best.pt"), recursive=True))
    found += sorted(glob.glob(os.path.join(runs, "**", "*_openvino_model"), recursive=True))
    default = cfg["predict"]["weights"]
    if default and os.path.exists(default):  # el de config.yaml va primero: es el que la app elige al abrir
        found = [default] + [f for f in found if os.path.normcase(f) != os.path.normcase(default)]
    return found


# ---------- mapa ----------

def _inter_b64():
    path = os.path.join(os.path.dirname(__file__), "assets", "fonts", "Inter.ttf")
    if not os.path.exists(path):
        return ""
    import base64
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def build_map_page():
    """Página del mapa (HTML) con MapLibre GL, vacía: se carga una sola vez y después la app le manda las capas
    (ortho_js, layer_js). Dibuja con la placa de video (WebGL2): el zoom y el arrastre quedan fluidos con miles de
    polígonos. MapLibre está en web/vendor (no se baja de internet; solo el satélite lo necesita) y va embebido en la
    página junto con web/mapa.js: el visor no deja cargar archivos locales desde una página local. Sin WebGL2 la
    página avisa con NO_WEBGL y la app usa build_leaflet_map."""
    def read(*parts):
        with open(os.path.join(WEB_DIR, *parts), encoding="utf-8") as f:
            return f.read()

    cfg = {"drawn_prefix": DRAWN_PREFIX, "pass_prefix": PASS_PREFIX, "cell_prefix": CELL_PREFIX, "no_webgl": NO_WEBGL,
           "boxes_prefix": BOXES_PREFIX,
           "sat_url": SAT_URL, "pass_color": PASS_COLOR, "hint_style": HINT_STYLE, "lot_label_style": LOT_LABEL_STYLE,
           "center": [-34.6, -60.0], "zoom": 5,  # = zoom 6 de Leaflet
           "styles": {"grid": GRID_STYLE, "added": CELL_ADDED_STYLE, "removed": CELL_REMOVED_STYLE}}
    # </ dentro de un <script> cerraría la etiqueta antes de tiempo (los archivos de web/ no lo tienen)
    parts = {"__CFG__": json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/"),
             "__MAPLIBRE_CSS__": read("vendor", "maplibre", "maplibre-gl.css"),
             "__MAPLIBRE_JS__": read("vendor", "maplibre", "maplibre-gl.js"),
             "__MAPA_JS__": read("mapa.js"),
             # Inter, la letra de la app (assets/fonts, OFL): embebida por la misma razón que MapLibre
             "__INTER_B64__": _inter_b64()}
    # un solo reemplazo por marcador, de una pasada: el código embebido no se vuelve a revisar
    return re.sub("|".join(parts), lambda m: parts[m.group(0)], read("mapa.html"))


def build_leaflet_map():
    """Página del mapa con Leaflet (folium), la de antes de MapLibre: queda de respaldo para PCs sin WebGL2. Vacía:
    se carga una sola vez y después la app le manda las capas (ortho_js, layer_js). Los polígonos se dibujan en canvas
    y no en SVG: con miles de polígonos el zoom y el arrastre no se traban."""
    m = folium.Map(location=[-34.6, -60.0], zoom_start=6, max_zoom=24, tiles=None, prefer_canvas=True)
    drawn = folium.FeatureGroup(name="Dibujo", control=False).add_to(m)
    _MapBridge(drawn).add_to(m)
    Draw(feature_group=drawn, show_geometry_on_click=False, edit_options={"edit": False, "remove": False},
         draw_options={"polygon": {"allowIntersection": False, "showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "rectangle": {"showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "polyline": False, "circle": False, "marker": False, "circlemarker": False}).add_to(m)
    return m


def ortho_js(preview_url, bounds, tiles=None, fit=False):
    """preview_url: data URI de ortho_preview; bounds: (w, s, e, n) en WGS84; tiles: (url XYZ, zoom nativo, zoom
    mínimo) de tiles.TileServer.register, para ver el orto a resolución completa al acercarse; fit: encuadrar el orto."""
    o = {"url": preview_url, "bounds": list(bounds), "tiles": tiles[0] if tiles else None,
         "native_zoom": tiles[1] if tiles else None, "min_zoom": tiles[2] if tiles else None}
    return f"window.maleza.setOrtho({json.dumps(o)}, {'true' if fit else 'false'});"


def layer_js(name, data):
    """Llena una capa del mapa con data (texto JSON de uno de los *_layer de abajo) o la vacía (data None)."""
    return f"window.maleza.set({json.dumps(name)}, {data or 'null'});"


_LONG_DECIMALS = re.compile(r"(\.\d{7})\d+")


def _to_json(gdf):
    """GeoJSON en WGS84 con 7 decimales como máximo (~1 cm): sin recortar, los polígonos del orto de prueba pesan
    el doble y el mapa tarda más en recibirlos."""
    return _LONG_DECIMALS.sub(r"\1", gdf.to_crs("EPSG:4326").to_json(drop_id=True))


def _geojson(gdf, columns):
    """FeatureCollection (texto JSON) con solo las columnas que usa el mapa."""
    if gdf is None or not len(gdf):
        return None
    return _to_json(gdf[[c for c in columns if c in gdf] + ["geometry"]])


def lots_layer(lots):
    """lots: GeoDataFrame de lotes (columnas nombre, elegido): contorno con su nombre, celeste si está elegido."""
    if lots is None or not len(lots):
        return None
    lots = lots[["nombre", "elegido", "geometry"]].to_crs("EPSG:4326")
    at = lots.geometry.representative_point()
    return _to_json(lots.assign(lx=at.x, ly=at.y))


def rx_layer(rx):
    """rx: GeoDataFrame de prescripción.build_prescription (zonas maleza / fondo)."""
    return _geojson(rx, ["zona", "rx", "unidad", "ha"])


DISPLAY_TOL_M = 0.05  # simplificación solo para el mapa (los polígonos exportados no cambian)


def polys_layer(polys):
    """Polígonos de maleza para el mapa. Los contornos siguen el borde píxel a píxel: en un orto de 2.7 cm eran 285 mil
    vértices y 8.3 MB de GeoJSON, que se trababan al mandarlos. Simplificados a 5 cm: ~55 mil vértices y 1.9 MB; el
    área cambia ~1% y la diferencia solo se ve con el zoom al máximo (2026-11-29)."""
    if polys is not None and len(polys) and polys.crs is not None and polys.crs.is_projected:
        polys = polys.assign(geometry=polys.geometry.simplify(DISPLAY_TOL_M, preserve_topology=True))
    return _geojson(polys, ["confidence", "area_m2", "source", "metodo", "verde_pico", "ndvi_pico"])


def boxes_layer(boxes):
    return _geojson(boxes, ["confidence", "source"])


def pass_layer(pass_line):
    """pass_line: ((latA, lonA), (latB, lonB)) dirección de la pasada, se dibuja como flecha de A a B."""
    if not pass_line:
        return None
    (lat_a, lon_a), (lat_b, lon_b) = pass_line
    # ángulo en pantalla (Web Mercator conserva los ángulos): x = lon, y = Mercator de la latitud
    merc = lambda lat: math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    angle = math.degrees(math.atan2(math.radians(lon_b - lon_a), merc(lat_b) - merc(lat_a)))
    return json.dumps({"a": [lat_a, lon_a], "b": [lat_b, lon_b], "arrow": _arrow_head(angle),
                       "label_a": _point_label("A"), "label_b": _point_label("B")})


def grid_layer(grid):
    """grid: líneas de la grilla de edición (GeoSeries en cualquier CRS)."""
    if grid is None or grid.empty:
        return None
    return _to_json(gpd.GeoDataFrame(geometry=grid))


def edits_layer(cells, added):
    """Celdas editadas a mano: cells (GeoSeries) y added (lista de bool, True si se agregó)."""
    if cells is None or not len(cells):
        return None
    return _to_json(gpd.GeoDataFrame({"agregada": list(added)}, geometry=cells))
