"""Mapa folium y datos del ortomosaico para la app (sin UI)."""
import glob
import html
import io
import json
import math
import os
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

PREVIEW_MAX_PX = 2048
PREVIEW_WORKERS = min(8, os.cpu_count() or 1)  # más de 8 hilos no acelera (medido con los ortos reales)
LOT_LABEL_STYLE = ("transform:translate(-50%,-50%);width:max-content;background:rgba(0,0,0,.6);color:#fff;"
                   "padding:1px 6px;border-radius:3px;font:12px sans-serif")
DRAWN_PREFIX = "RECORTE_DIBUJADO:"  # así avisa el mapa a la app, por la consola de JS, del polígono dibujado
PASS_PREFIX = "PASADA_MARCADA:"  # ídem para la flecha de la pasada: [[latA, lonA], [latB, lonB]], o null si se cancela
PASS_COLOR = "#ffeb3b"
CELL_PREFIX = "CELDA_CLICK:"  # click en el mapa con la edición de celdas activa: [lat, lon]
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


class _DrawBridge(MacroElement):
    """Herramientas de dibujo en castellano y envío del polígono terminado a la app. Va antes del control Draw, que lee
    los textos al crearse."""
    _template = Template("""{% macro script(this, kwargs) %}
        (function () {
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
            {{ this._parent.get_name() }}.on("draw:created", function (e) {
                console.log("{{ this.prefix }}" + JSON.stringify(e.layer.toGeoJSON().geometry));
            });

            // flecha de la pasada: click en A, click en B (hacia donde avanza la máquina). Esc cancela.
            var map = {{ this._parent.get_name() }};
            window.malezaCancelPass = function () { if (window._passPick) window._passPick(); };
            window.malezaPickPass = function () {
                window.malezaCancelPass();
                var a = null, line = null, layer = L.layerGroup().addTo(map), box = map.getContainer();
                var tip = L.DomUtil.create("div", "", box);
                tip.style.cssText = "{{ this.hint_style }}";
                tip.innerHTML = "Dirección de la pasada: hacé click en el punto <b>A</b> (Esc cancela)";
                box.style.cursor = "crosshair";
                function stop() {
                    map.off("click", click); map.off("mousemove", move);
                    document.removeEventListener("keydown", key);
                    tip.remove(); layer.remove(); box.style.cursor = ""; window._passPick = null;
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
            };
            {% if this.pick %}window.malezaPickPass();{% endif %}

            // edición de celdas: cada click avisa a la app, que decide si la celda se agrega o se saca
            var drawing = false;
            map.on("draw:drawstart", function () { drawing = true; });
            map.on("draw:drawstop", function () { drawing = false; });
            var marks = L.layerGroup().addTo(map);
            window.malezaMarkCell = function (geom, add) {  // la app marca la celda al instante, antes de regenerar
                L.geoJSON(geom, {style: add ? {{ this.added_style }} : {{ this.removed_style }},
                                 interactive: false}).addTo(marks);
            };
            {% if this.edit %}
            var ebox = map.getContainer(), etip = L.DomUtil.create("div", "", ebox);
            etip.style.cssText = "{{ this.edit_hint_style }}";
            etip.innerHTML = "Edición de celdas: click en una celda para agregarla o sacarla de la prescripción";
            ebox.style.cursor = "crosshair";
            map.on("click", function (e) {
                if (drawing || window._passPick) return;  // esos clicks son de otra herramienta
                console.log("{{ this.cell_prefix }}" + JSON.stringify([e.latlng.lat, e.latlng.lng]));
            });
            {% endif %}
        })();
    {% endmacro %}""")

    def __init__(self, pick=False, edit=False):
        super().__init__()
        self._name = "DrawBridge"
        self.prefix, self.pass_prefix, self.color, self.hint_style = DRAWN_PREFIX, PASS_PREFIX, PASS_COLOR, HINT_STYLE
        self.pick = pick  # abrir el mapa ya marcando la dirección de la pasada
        self.edit, self.cell_prefix = edit, CELL_PREFIX  # edición de celdas activa
        self.edit_hint_style = HINT_STYLE.replace("top:10px", "bottom:28px")  # abajo: arriba va el de la pasada
        self.added_style, self.removed_style = json.dumps(CELL_ADDED_STYLE), json.dumps(CELL_REMOVED_STYLE)


def _read_reduced(path, win, out_w, out_h):
    """RGB (bandas 1-3) y máscara de datos válidos de `win`, reducidos a out_w x out_h. Lee por franjas en paralelo,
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
            rgb = src.read([1, 2, 3], window=w, out_shape=(3, o1 - o0, out_w), resampling=Resampling.average)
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
    rgb, alpha = _read_reduced(path, win, out_w, out_h)
    if geom is not None:
        alpha &= geometry_mask([geom], out_shape=(out_h, out_w), transform=transform, invert=True)
    if rgb.dtype != np.uint8:  # ortos de 16 bits o float: estirar al rango 2-98%
        lo, hi = np.percentile(rgb[rgb > 0], [2, 98]) if (rgb > 0).any() else (0, 1)
        rgb = (np.clip((rgb - lo) / max(hi - lo, 1), 0, 1) * 255).astype(np.uint8)

    left, bottom, right, top = array_bounds(out_h, out_w, transform)
    dst_transform, dst_w, dst_h = calculate_default_transform(crs, "EPSG:3857", out_w, out_h, left, bottom, right, top)
    rgba = np.zeros((4, dst_h, dst_w), np.uint8)  # fuera de la imagen: transparente
    common = dict(src_transform=transform, src_crs=crs, dst_transform=dst_transform, dst_crs="EPSG:3857")
    reproject(rgb, rgba[:3], resampling=Resampling.bilinear, **common)
    reproject(alpha.astype(np.uint8) * 255, rgba[3], resampling=Resampling.nearest, **common)
    buf = io.BytesIO()
    # WebP: ~10 veces más liviano que PNG; va embebido en el HTML del mapa en cada redibujo
    Image.fromarray(np.moveaxis(rgba, 0, -1)).save(buf, format="WEBP", quality=85)
    # en 3857 el rectángulo está alineado con lon/lat: estos bounds son exactos
    bounds = transform_bounds("EPSG:3857", "EPSG:4326", *array_bounds(dst_h, dst_w, dst_transform))
    return buf.getvalue(), bounds


def ortho_info(path):
    with rasterio.open(path) as src:
        return {"ancho": src.width, "alto": src.height, "bandas": src.count, "dtype": src.dtypes[0],
                "crs": str(src.crs), "res": src.res, "geografico": bool(src.crs and src.crs.is_geographic)}


def available_weights(cfg):
    runs = cfg["paths"]["runs_dir"]
    found = sorted(glob.glob(os.path.join(runs, "**", "weights", "best.pt"), recursive=True))
    found += sorted(glob.glob(os.path.join(runs, "**", "*_openvino_model"), recursive=True))
    default = cfg["predict"]["weights"]
    if default and os.path.exists(default):  # el de config.yaml va primero: es el que la app elige al abrir
        found = [default] + [f for f in found if os.path.normcase(f) != os.path.normcase(default)]
    return found


def build_map(preview_url, bounds, boxes=None, polys=None, view=None, boxes_visible=False, tiles=None,
              tiles_min_zoom=18, rx=None, lots=None, pass_line=None, pick_pass=False, grid=None, cell_edits=(),
              edit_cells=False):
    """preview_url: URL (o data URI) de la imagen de ortho_preview; bounds: (w, s, e, n) en WGS84.
    view: (lat, lon, zoom) para conservar el encuadre al redibujar; sin view se encuadra el orto.
    tiles: (url XYZ, zoom nativo) de tiles.TileServer: desde tiles_min_zoom el orto se ve a resolución completa.
    rx: GeoDataFrame de prescripción.build_prescription (zonas maleza / fondo).
    lots: GeoDataFrame de lotes para elegir (columnas nombre, elegido): contorno con su nombre, celeste si está elegido.
    pass_line: ((latA, lonA), (latB, lonB)) dirección de la pasada, se dibuja como flecha de A a B.
    pick_pass: el mapa arranca con la herramienta de marcar la pasada activa.
    grid: líneas de la grilla de edición (GeoSeries en cualquier CRS); cell_edits: [(celda, agregada)] (GeoSeries de
    celdas y lista de bool), las editadas a mano; edit_cells: cada click en el mapa avisa a la app (CELL_PREFIX)."""
    w, s, e, n = bounds
    center, zoom = ([view[0], view[1]], view[2]) if view else ([(s + n) / 2, (w + e) / 2], 17)
    m = folium.Map(location=center, zoom_start=zoom, max_zoom=24, tiles=None)
    folium.TileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="Satélite", max_zoom=24,
        max_native_zoom=17,  # en zonas rurales Esri no tiene imagen más fina: de cerca muestra "Map data not available"
    ).add_to(m)
    # panel propio para el orto: arriba del satélite y debajo de los polígonos (overlayPane, z 400)
    folium.map.CustomPane("orto", z_index=350).add_to(m)
    orto = folium.FeatureGroup(name="Ortomosaico").add_to(m)
    folium.raster_layers.ImageOverlay(image=preview_url, bounds=[[s, w], [n, e]], pane="orto").add_to(orto)
    if tiles:
        url, native_zoom = tiles
        folium.TileLayer(url, attr="Ortomosaico", pane="orto", min_zoom=tiles_min_zoom, max_zoom=24,
                         max_native_zoom=native_zoom, bounds=[[s, w], [n, e]], overlay=True).add_to(orto)

    if lots is not None and len(lots):
        lots = lots[["nombre", "elegido", "geometry"]].to_crs("EPSG:4326")
        group = folium.FeatureGroup(name="Lotes").add_to(m)
        folium.GeoJson(lots, style_function=lambda f: {"color": "#00e5ff", "weight": 2.5, "fill": False}
                       if f["properties"]["elegido"] else {"color": "#ffffff", "weight": 1.5, "dashArray": "6 6",
                                                           "fill": False},
                       interactive=False).add_to(group)
        for nombre, geom in zip(lots["nombre"], lots.geometry):  # un tooltip permanente solo se abre en el primer lote
            at = geom.representative_point()
            folium.Marker([at.y, at.x], interactive=False, icon=folium.DivIcon(
                icon_size=(0, 0), html=f'<div style="{LOT_LABEL_STYLE}">{html.escape(nombre)}</div>')).add_to(group)
    if rx is not None and len(rx):
        folium.GeoJson(
            rx.to_crs("EPSG:4326"), name="Prescripción",
            style_function=lambda f: {"color": "#b000ff" if f["properties"]["zona"] == "maleza" else "#2e7d32",
                                      "weight": 1.5, "fillOpacity": 0.3 if f["properties"]["zona"] == "maleza" else 0.15},
            tooltip=folium.GeoJsonTooltip(["zona", "rx", "unidad", "ha"], aliases=["Zona", "rx", "Unidad", "ha"],
                                          localize=True),
        ).add_to(m)
    if polys is not None and len(polys):
        folium.GeoJson(
            polys.to_crs("EPSG:4326"), name="Malezas (polígonos)",
            style_function=lambda f: {"color": "#ff8c00" if f["properties"]["source"] == "exg" else "#ff2d2d",
                                      "weight": 1.5, "fillOpacity": 0.35},
            tooltip=folium.GeoJsonTooltip(
                [c for c in ("confidence", "area_m2", "source", "metodo", "verde_pico") if c in polys],
                aliases=[a for c, a in [("confidence", "Confianza"), ("area_m2", "Área m²"), ("source", "Origen"),
                                        ("metodo", "Método"), ("verde_pico", "Verde pico")] if c in polys],
                localize=True),
        ).add_to(m)
    if boxes is not None and len(boxes):
        folium.GeoJson(
            boxes[["confidence", "source", "geometry"]].to_crs("EPSG:4326"), name="Detecciones (cajas)",
            show=boxes_visible,
            style_function=lambda f: {"color": "#00b0ff" if f["properties"]["source"] == "manual" else "#ffd400",
                                      "weight": 1.2, "fillOpacity": 0},
            tooltip=folium.GeoJsonTooltip(["confidence", "source"], aliases=["Confianza", "Origen"], localize=True),
        ).add_to(m)
    if pass_line:
        (lat_a, lon_a), (lat_b, lon_b) = pass_line
        group = folium.FeatureGroup(name="Dirección de la pasada").add_to(m)
        folium.PolyLine(pass_line, color=PASS_COLOR, weight=3, interactive=False).add_to(group)
        # ángulo en pantalla (Web Mercator conserva los ángulos): x = lon, y = Mercator de la latitud
        merc = lambda lat: math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
        angle = math.degrees(math.atan2(math.radians(lon_b - lon_a), merc(lat_b) - merc(lat_a)))
        folium.Marker(pass_line[1], interactive=False,
                      icon=folium.DivIcon(icon_size=(0, 0), html=_arrow_head(angle))).add_to(group)
        for text, at in (("A", pass_line[0]), ("B", pass_line[1])):
            folium.Marker(at, interactive=False, icon=folium.DivIcon(icon_size=(0, 0), html=_point_label(text))).add_to(group)
    if grid is not None and not grid.empty:
        group = folium.FeatureGroup(name="Grilla de edición").add_to(m)
        folium.GeoJson(grid.to_crs("EPSG:4326"), style_function=lambda f: GRID_STYLE, interactive=False).add_to(group)
    if cell_edits:
        cells, added = cell_edits
        edited = gpd.GeoDataFrame({"agregada": added}, geometry=cells).to_crs("EPSG:4326")
        folium.GeoJson(edited, name="Celdas editadas", interactive=False,
                       style_function=lambda f: CELL_ADDED_STYLE if f["properties"]["agregada"]
                       else CELL_REMOVED_STYLE).add_to(m)
    folium.LayerControl().add_to(m)
    _DrawBridge(pick_pass, edit_cells).add_to(m)
    Draw(show_geometry_on_click=False, edit_options={"edit": False, "remove": False},
         draw_options={"polygon": {"allowIntersection": False, "showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "rectangle": {"showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "polyline": False, "circle": False, "marker": False, "circlemarker": False}).add_to(m)
    if not view:
        m.fit_bounds([[s, w], [n, e]])
    return m
