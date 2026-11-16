"""Mapa folium y datos del ortomosaico para la app (sin UI)."""
import glob
import html
import io
import math
import os

import folium
import numpy as np
import rasterio
from branca.element import MacroElement
from folium.plugins import Draw
from jinja2 import Template
from PIL import Image
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds

PREVIEW_MAX_PX = 2048
LOT_LABEL_STYLE = ("transform:translate(-50%,-50%);width:max-content;background:rgba(0,0,0,.6);color:#fff;"
                   "padding:1px 6px;border-radius:3px;font:12px sans-serif")
DRAWN_PREFIX = "RECORTE_DIBUJADO:"  # así avisa el mapa a la app, por la consola de JS, del polígono dibujado
PASS_PREFIX = "PASADA_MARCADA:"  # ídem para la flecha de la pasada: [[latA, lonA], [latB, lonB]], o null si se cancela
PASS_COLOR = "#ffeb3b"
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
        })();
    {% endmacro %}""")

    def __init__(self, pick=False):
        super().__init__()
        self._name = "DrawBridge"
        self.prefix, self.pass_prefix, self.color, self.hint_style = DRAWN_PREFIX, PASS_PREFIX, PASS_COLOR, HINT_STYLE
        self.pick = pick  # abrir el mapa ya marcando la dirección de la pasada


def ortho_preview(path):
    """Imagen reducida del ortomosaico (WebP con transparencia) + bounds en WGS84 para superponer en el mapa.

    Leaflet estira el ImageOverlay linealmente en Web Mercator: si la imagen quedara en su CRS
    original (ej. UTM) se dibujaría girada/corrida (en el orto de prueba, hasta 12 m en las
    esquinas). Por eso se reproyecta a EPSG:3857 antes.
    """
    with rasterio.open(path) as src, WarpedVRT(src, crs="EPSG:3857", resampling=Resampling.bilinear) as vrt:
        scale = max(vrt.width, vrt.height) / PREVIEW_MAX_PX
        out_w, out_h = int(vrt.width / max(scale, 1)), int(vrt.height / max(scale, 1))
        rgb = vrt.read([1, 2, 3], out_shape=(3, out_h, out_w), resampling=Resampling.average)
        rgb = np.moveaxis(rgb, 0, -1)
        if rgb.dtype != np.uint8:  # ortos de 16 bits: estirar al rango 2-98%
            lo, hi = np.percentile(rgb[rgb > 0], [2, 98]) if (rgb > 0).any() else (0, 1)
            rgb = (np.clip((rgb - lo) / max(hi - lo, 1), 0, 1) * 255).astype(np.uint8)
        # máscara de datos válidos (banda alfa / nodata del raster + áreas fuera tras reproyectar)
        alpha = vrt.dataset_mask(out_shape=(out_h, out_w), resampling=Resampling.nearest).astype(np.uint8)
        buf = io.BytesIO()
        # WebP: ~10 veces más liviano que PNG; va embebido en el HTML del mapa en cada redibujo
        Image.fromarray(np.dstack([rgb, alpha])).save(buf, format="WEBP", quality=85)
        # en 3857 el rectángulo está alineado con lon/lat: estos bounds son exactos
        bounds = transform_bounds("EPSG:3857", "EPSG:4326", *vrt.bounds)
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
              tiles_min_zoom=18, rx=None, lots=None, pass_line=None, pick_pass=False):
    """preview_url: URL (o data URI) de la imagen de ortho_preview; bounds: (w, s, e, n) en WGS84.
    view: (lat, lon, zoom) para conservar el encuadre al redibujar; sin view se encuadra el orto.
    tiles: (url XYZ, zoom nativo) de tiles.TileServer: desde tiles_min_zoom el orto se ve a resolución completa.
    rx: GeoDataFrame de prescripción.build_prescription (zonas maleza / fondo).
    lots: GeoDataFrame de lotes para elegir (columnas nombre, elegido): contorno con su nombre, celeste si está elegido.
    pass_line: ((latA, lonA), (latB, lonB)) dirección de la pasada, se dibuja como flecha de A a B.
    pick_pass: el mapa arranca con la herramienta de marcar la pasada activa."""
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
    folium.LayerControl().add_to(m)
    _DrawBridge(pick_pass).add_to(m)
    Draw(show_geometry_on_click=False, edit_options={"edit": False, "remove": False},
         draw_options={"polygon": {"allowIntersection": False, "showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "rectangle": {"showArea": False, "shapeOptions": {"color": "#00e5ff"}},
                       "polyline": False, "circle": False, "marker": False, "circlemarker": False}).add_to(m)
    if not view:
        m.fit_bounds([[s, w], [n, e]])
    return m
