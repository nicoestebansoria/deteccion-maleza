// Mapa de la app (MapLibre GL, dibujado por la placa de video). Reemplaza a la página de Leaflet/folium
// (2026-11-29, etapa 2 del plan de fluidez). La app (app.py) lo maneja con la misma interfaz que antes:
//   window.maleza.set(capa, geojson|null), setOrtho(o, fit), showBoxes(on), setEdit(on), startDraw(tipo)
//   window.malezaPickPass(), window.malezaCancelPass()
// y el mapa le avisa por la consola de JS con los prefijos de CFG (dibujo, flecha de la pasada, click en celda).
// Ojo con los zooms: el de MapLibre es el de Leaflet - 1 (mundo de 512 px). Los zooms de teselas (min_zoom,
// native_zoom) que manda la app son de teselas de 256 px, como en Leaflet: van a las fuentes tal cual.
(function () {
    "use strict";
    var CFG = window.MALEZA_CFG;

    function webglOk() {
        try { return !!document.createElement("canvas").getContext("webgl2"); } catch (e) { return false; }
    }
    if (!webglOk()) {  // la app carga el mapa viejo (Leaflet)
        console.log(CFG.no_webgl);
        return;
    }

    var EMPTY = {type: "FeatureCollection", features: []};
    var map = new maplibregl.Map({
        container: "map",
        style: {
            version: 8,
            sources: {
                sat: {type: "raster", tiles: [CFG.sat_url], tileSize: 256, maxzoom: 17,
                      attribution: "Esri World Imagery"}
            },
            layers: [
                {id: "fondo", type: "background", paint: {"background-color": "#20242a"}},
                {id: "sat", type: "raster", source: "sat"}
            ]
        },
        center: [CFG.center[1], CFG.center[0]],
        zoom: CFG.zoom,
        maxZoom: 23,  // = 24 de Leaflet
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        attributionControl: {compact: true},
        fadeDuration: 0
    });
    window.malezaMap = map;  // para pruebas y diagnóstico
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new maplibregl.NavigationControl({showCompass: false}), "top-left");
    map.addControl(new maplibregl.ScaleControl({unit: "metric"}), "bottom-left");

    var box = map.getContainer();
    var ready = false, queue = [];
    function whenReady(fn) { return function () { var a = arguments; if (ready) fn.apply(null, a); else queue.push(function () { fn.apply(null, a); }); }; }

    function esc(v) {
        return String(v).replace(/[&<>"]/g, function (c) {
            return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]; });
    }
    function el(html) {  // ícono HTML anclado en el punto (como los divIcon de 0x0 de Leaflet)
        var d = document.createElement("div");
        d.style.cssText = "width:0;height:0;overflow:visible;pointer-events:none";
        d.innerHTML = html;
        return d;
    }

    // ---------- capas ----------
    // grupo -> capas de MapLibre (en orden de dibujo, de abajo hacia arriba) y marcadores HTML
    var NAMES = {orto: "Ortomosaico", lots: "Lotes", rx: "Prescripción", polys: "Malezas (polígonos)",
                 boxes: "Detecciones (cajas)", pass: "Dirección de la pasada", grid: "Grilla de edición",
                 edits: "Celdas editadas"};
    var GROUP_LAYERS = {orto: ["orto-preview", "orto-tiles"], lots: ["lots-line"], rx: ["rx-fill", "rx-line"],
                        polys: ["polys-fill", "polys-line"], boxes: ["boxes-hit", "boxes-line"], pass: ["pass-line"],
                        grid: ["grid-line"], edits: ["edits-fill", "edits-line"]};
    var has = {}, visible = {}, markers = {};
    Object.keys(NAMES).forEach(function (k) { has[k] = false; visible[k] = k !== "boxes"; markers[k] = []; });
    var satVisible = true;

    var S = CFG.styles;
    function addVectorLayers() {
        ["lots", "rx", "polys", "boxes", "pass", "grid", "edits"].forEach(function (k) {
            map.addSource(k, {type: "geojson", data: EMPTY, tolerance: 0.2});
        });
        map.addLayer({id: "lots-line", type: "line", source: "lots",
            paint: {"line-color": ["case", ["get", "elegido"], "#00e5ff", "#ffffff"],
                    "line-width": ["case", ["get", "elegido"], 2.5, 1.5]}});
        // las líneas punteadas no pueden depender de una propiedad: los no elegidos van en otra capa
        map.addLayer({id: "lots-line-other", type: "line", source: "lots", filter: ["!", ["get", "elegido"]],
            paint: {"line-color": "#ffffff", "line-width": 1.5, "line-dasharray": [4, 4]}});
        map.setFilter("lots-line", ["get", "elegido"]);
        GROUP_LAYERS.lots.push("lots-line-other");

        map.addLayer({id: "rx-fill", type: "fill", source: "rx", paint: {
            "fill-color": ["case", ["==", ["get", "zona"], "maleza"], "#b000ff", "#2e7d32"],
            "fill-opacity": ["case", ["==", ["get", "zona"], "maleza"], 0.3, 0.15]}});
        map.addLayer({id: "rx-line", type: "line", source: "rx", paint: {
            "line-color": ["case", ["==", ["get", "zona"], "maleza"], "#b000ff", "#2e7d32"], "line-width": 1.5}});

        var polyColor = ["case", ["==", ["get", "source"], "exg"], "#ff8c00", "#ff2d2d"];
        map.addLayer({id: "polys-fill", type: "fill", source: "polys",
                      paint: {"fill-color": polyColor, "fill-opacity": 0.35}});
        map.addLayer({id: "polys-line", type: "line", source: "polys",
                      paint: {"line-color": polyColor, "line-width": 1.5}});

        // cajas: sin relleno visible, pero con uno transparente para que el tooltip aparezca dentro de la caja
        map.addLayer({id: "boxes-hit", type: "fill", source: "boxes",
                      paint: {"fill-color": "#000000", "fill-opacity": 0}});
        map.addLayer({id: "boxes-line", type: "line", source: "boxes", paint: {
            "line-color": ["case", ["==", ["get", "source"], "manual"], "#00b0ff", "#ffd400"], "line-width": 1.2}});

        map.addLayer({id: "pass-line", type: "line", source: "pass",
                      paint: {"line-color": CFG.pass_color, "line-width": 3}});

        map.addLayer({id: "grid-line", type: "line", source: "grid", paint: {
            "line-color": S.grid.color, "line-width": S.grid.weight, "line-opacity": S.grid.opacity}});

        map.addLayer({id: "edits-fill", type: "fill", source: "edits", filter: ["!", ["get", "agregada"]],
            paint: {"fill-color": S.removed.fillColor, "fill-opacity": S.removed.fillOpacity}});
        map.addLayer({id: "edits-line", type: "line", source: "edits", filter: ["get", "agregada"],
            paint: {"line-color": S.added.color, "line-width": S.added.weight}});
        map.addLayer({id: "edits-line-removed", type: "line", source: "edits", filter: ["!", ["get", "agregada"]],
            paint: {"line-color": S.removed.color, "line-width": S.removed.weight, "line-dasharray": [2.7, 2.7]}});
        GROUP_LAYERS.edits.push("edits-line-removed");

        // dibujo del recorte (arriba de todo)
        map.addSource("draw", {type: "geojson", data: EMPTY});
        map.addLayer({id: "draw-fill", type: "fill", source: "draw", filter: ["==", ["geometry-type"], "Polygon"],
                      paint: {"fill-color": "#00e5ff", "fill-opacity": 0.15}});
        map.addLayer({id: "draw-line", type: "line", source: "draw", filter: ["!=", ["geometry-type"], "Point"],
                      paint: {"line-color": "#00e5ff", "line-width": 2.5}});
        map.addLayer({id: "draw-guide", type: "line", source: "draw", filter: ["==", ["get", "guia"], true],
                      paint: {"line-color": "#00e5ff", "line-width": 2, "line-dasharray": [2, 2]}});
        map.addLayer({id: "draw-pts", type: "circle", source: "draw", filter: ["==", ["geometry-type"], "Point"],
                      paint: {"circle-radius": 4.5, "circle-color": "#ffffff", "circle-stroke-color": "#00a0b4",
                              "circle-stroke-width": 2}});
    }

    function applyVisibility(k) {
        var on = has[k] && visible[k];
        GROUP_LAYERS[k].forEach(function (id) {
            if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", on ? "visible" : "none");
        });
        markers[k].forEach(function (m) { if (on) m.addTo(map); else m.remove(); });
    }

    function setMarkers(k, list) {
        markers[k].forEach(function (m) { m.remove(); });
        markers[k] = list;
        applyVisibility(k);
    }

    var BUILD_MARKERS = {
        lots: function (data) {
            return data.features.map(function (f) {
                return new maplibregl.Marker({element: el('<div style="' + CFG.lot_label_style + '">' +
                    esc(f.properties.nombre) + "</div>")}).setLngLat([f.properties.lx, f.properties.ly]);
            });
        },
        pass: function (p) {
            return [[p.b, p.arrow], [p.a, p.label_a], [p.b, p.label_b]].map(function (x) {
                return new maplibregl.Marker({element: el(x[1])}).setLngLat([x[0][1], x[0][0]]);
            });
        }
    };

    function setLayer(k, data) {
        var present = !!data && (!data.features || data.features.length > 0);
        var geo = EMPTY;
        if (present) geo = k === "pass" ? {type: "Feature", properties: {}, geometry: {type: "LineString",
            coordinates: [[data.a[1], data.a[0]], [data.b[1], data.b[0]]]}} : data;
        map.getSource(k).setData(geo);
        has[k] = present;
        if (k === "polys") legendInfo.polys = keysOf(present ? data : null, "source");
        if (k === "rx") legendInfo.rx = keysOf(present ? data : null, "zona");
        setMarkers(k, present && BUILD_MARKERS[k] ? BUILD_MARKERS[k](data) : []);
        applyVisibility(k);
        refreshControl();
    }

    // ---------- ortomosaico: vista previa + teselas a resolución completa ----------
    var orthoTilesKey = null;
    function setOrtho(o, fit) {
        var b = o.bounds;  // w, s, e, n
        var coords = [[b[0], b[3]], [b[2], b[3]], [b[2], b[1]], [b[0], b[1]]];
        if (map.getSource("orto-preview")) map.getSource("orto-preview").updateImage({url: o.url, coordinates: coords});
        else {
            map.addSource("orto-preview", {type: "image", url: o.url, coordinates: coords});
            map.addLayer({id: "orto-preview", type: "raster", source: "orto-preview",
                          paint: {"raster-fade-duration": 0, "raster-resampling": "linear"}}, "lots-line");
        }
        var key = o.tiles ? o.tiles + "|" + o.min_zoom + "|" + o.native_zoom : null;
        if (key !== orthoTilesKey) {
            if (map.getLayer("orto-tiles")) map.removeLayer("orto-tiles");
            if (map.getSource("orto-tiles")) map.removeSource("orto-tiles");
            if (o.tiles) {
                map.addSource("orto-tiles", {type: "raster", tiles: [o.tiles], tileSize: 256, bounds: b,
                                             minzoom: o.min_zoom, maxzoom: o.native_zoom});
                // minzoom de la capa en zoom de MapLibre (= Leaflet - 1)
                map.addLayer({id: "orto-tiles", type: "raster", source: "orto-tiles", minzoom: o.min_zoom - 1,
                              paint: {"raster-fade-duration": 0}}, "lots-line");
            }
            orthoTilesKey = key;
        }
        has.orto = true;
        applyVisibility("orto");
        refreshControl();
        if (fit) map.fitBounds([[b[0], b[1]], [b[2], b[3]]], {padding: 30, animate: false});
    }

    // ---------- control de capas (arriba a la derecha) ----------
    var ctl = document.createElement("div");
    ctl.className = "maplibregl-ctrl maplibregl-ctrl-group capas";
    ctl.innerHTML = '<button type="button" title="Capas" class="capas-btn">' +
        '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" ' +
        'stroke-linecap="round" stroke-linejoin="round"><path d="M12 3 2 8.5l10 5.5 10-5.5L12 3Z"/>' +
        '<path d="M2 15.5 12 21l10-5.5"/></svg><span>Capas</span></button><div class="capas-lista"></div>';
    var lista = ctl.querySelector(".capas-lista");
    map.addControl({onAdd: function () { return ctl; }, onRemove: function () {}}, "top-right");
    ctl.addEventListener("mouseenter", function () { ctl.classList.add("abierto"); });
    ctl.addEventListener("mouseleave", function () { ctl.classList.remove("abierto"); });

    function refreshControl() {
        var rows = ['<label><input type="checkbox" data-k="__sat"' + (satVisible ? " checked" : "") + "> Satélite</label>",
                    '<div class="capas-sep"></div>'];
        Object.keys(NAMES).forEach(function (k) {
            if (has[k]) rows.push('<label><input type="checkbox" data-k="' + k + '"' + (visible[k] ? " checked" : "") +
                                  "> " + NAMES[k] + "</label>");
        });
        lista.innerHTML = rows.join("");
        refreshLegend();
    }
    lista.addEventListener("change", function (e) {
        var k = e.target.getAttribute("data-k");
        if (k === "__sat") {
            satVisible = e.target.checked;
            map.setLayoutProperty("sat", "visibility", satVisible ? "visible" : "none");
        } else {
            visible[k] = e.target.checked;
            applyVisibility(k);
            refreshLegend();
        }
    });

    // ---------- leyenda (abajo a la izquierda): muestras de color de lo que hay en el mapa ----------
    // Reemplaza el texto "Rojo: detectado por el modelo · Naranja: …" de la barra de resultados (etapa 3, 2026-11-29).
    // La casilla de las cajas avisa a la app (CFG.boxes_prefix), que la mantiene como c_boxes y llama a showBoxes.
    var legendInfo = {polys: {}, rx: {}};
    var legend = document.createElement("div");
    legend.className = "leyenda";
    box.appendChild(legend);
    function legendItem(color, kind, text) {
        var sw = kind === "line" ? '<span class="sw-line" style="background:' + color + '"></span>'
               : kind === "outline" ? '<span class="sw" style="border-color:' + color + '"></span>'
               : '<span class="sw" style="border-color:' + color + ';background:' + color + '73"></span>';
        return '<div class="leyenda-item">' + sw + esc(text) + "</div>";
    }
    function refreshLegend() {
        var rows = [], p = legendInfo.polys, z = legendInfo.rx;
        if (has.rx && visible.rx) {
            if (z.maleza) rows.push(legendItem("#b000ff", "fill", "Zona con maleza"));
            if (z.fondo) rows.push(legendItem("#2e7d32", "fill", "Fondo"));
        }
        if (has.polys && visible.polys) {
            if (p.modelo || p.manual) rows.push(legendItem("#ff2d2d", "fill", "Detectado por el modelo"));
            if (p.ndvi) rows.push(legendItem("#ff2d2d", "fill", "Vegetación por NDVI"));
            if (p.exg) rows.push(legendItem("#ff8c00", "fill", "Verde sin detección"));
        }
        if (has.lots && visible.lots) rows.push(legendItem("#00e5ff", "outline", "Perímetro del lote"));
        if (has.pass && visible.pass) rows.push(legendItem(CFG.pass_color, "line", "Dirección de la pasada"));
        if (has.boxes) rows.push('<label class="leyenda-cajas"><input type="checkbox"' + (visible.boxes ? " checked" : "") +
                                 "> Mostrar cajas del modelo</label>");
        legend.innerHTML = rows.length ? '<div class="leyenda-titulo">Leyenda</div>' + rows.join("") : "";
        legend.style.display = rows.length ? "flex" : "none";
    }
    legend.addEventListener("change", function (e) {
        visible.boxes = e.target.checked;
        applyVisibility("boxes");
        refreshControl();
        console.log(CFG.boxes_prefix + (e.target.checked ? "1" : "0"));
    });
    function keysOf(data, prop) {
        var out = {};
        (data && data.features || []).forEach(function (f) { out[f.properties[prop]] = true; });
        return out;
    }

    // ---------- tooltip al pasar el mouse ----------
    var TIPS = {
        "boxes-hit": [["confidence", "Confianza"], ["source", "Origen"]],
        "polys-fill": [["confidence", "Confianza"], ["area_m2", "Área m²"], ["source", "Origen"], ["metodo", "Método"],
                       ["verde_pico", "Verde pico"], ["ndvi_pico", "NDVI pico"]],
        "rx-fill": [["zona", "Zona"], ["rx", "rx"], ["unidad", "Unidad"], ["ha", "ha"]]
    };
    var popup = new maplibregl.Popup({closeButton: false, closeOnClick: false, offset: 14, maxWidth: "none",
                                      className: "tip"});
    function busy() { return drawing || window._passPick; }
    map.on("mousemove", function (e) {
        if (busy()) { popup.remove(); return; }
        var ids = Object.keys(TIPS).filter(function (id) { return map.getLayer(id) &&
            map.getLayoutProperty(id, "visibility") !== "none"; });
        var f = ids.length ? map.queryRenderedFeatures(e.point, {layers: ids})[0] : null;
        if (!f) { popup.remove(); return; }
        var rows = TIPS[f.layer.id].filter(function (p) { return f.properties[p[0]] != null; }).map(function (p) {
            var v = f.properties[p[0]];
            return "<tr><th>" + p[1] + "</th><td>" + esc(typeof v === "number" ? v.toLocaleString() : v) + "</td></tr>";
        });
        if (!rows.length) { popup.remove(); return; }
        popup.setLngLat(e.lngLat).setHTML("<table>" + rows.join("") + "</table>");
        if (!popup.isOpen()) popup.addTo(map);
    });
    box.addEventListener("mouseleave", function () { popup.remove(); });

    // ---------- avisos arriba del mapa ----------
    function hint(pos) {
        var d = document.createElement("div");
        d.style.cssText = pos === "bottom" ? CFG.hint_style.replace("top:10px", "bottom:28px") : CFG.hint_style;
        box.appendChild(d);
        return d;
    }

    // ---------- cursor ----------
    var editing = false, drawing = null;
    function cursor() {
        map.getCanvas().style.cursor = (window._passPick || editing || drawing) ? "crosshair" : "";
    }

    // ---------- dibujo del recorte: polígono (clicks) o rectángulo (arrastrar) ----------
    var drawCtl = document.createElement("div");
    drawCtl.className = "maplibregl-ctrl maplibregl-ctrl-group dibujo";
    drawCtl.innerHTML =
        '<button type="button" data-t="polygon" title="Dibujar polígono de recorte"><svg viewBox="0 0 24 24" ' +
        'width="18" height="18"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" ' +
        'd="M5 7 12 3l7 5-2 10H7Z"/></svg></button>' +
        '<button type="button" data-t="rectangle" title="Dibujar rectángulo de recorte"><svg viewBox="0 0 24 24" ' +
        'width="18" height="18"><rect x="4" y="6" width="16" height="12" fill="none" stroke="currentColor" ' +
        'stroke-width="2"/></svg></button>';
    map.addControl({onAdd: function () { return drawCtl; }, onRemove: function () {}}, "top-left");
    var actions = document.createElement("div");
    actions.className = "dibujo-acciones";
    box.appendChild(actions);
    drawCtl.addEventListener("click", function (e) {
        var b = e.target.closest("button");
        if (!b) return;
        var t = b.getAttribute("data-t");
        if (drawing && drawing.type === t) stopDraw(); else startDraw(t);
    });

    var pts = [], dtip = null, rectStart = null, mouse = null, dragPanWas = true;
    function drawData() {
        var feats = pts.map(function (p) { return {type: "Feature", properties: {}, geometry: {type: "Point", coordinates: p}}; });
        if (drawing && drawing.type === "polygon") {
            if (pts.length >= 2) feats.push({type: "Feature", properties: {}, geometry: {type: "LineString", coordinates: pts}});
            if (pts.length && mouse) feats.push({type: "Feature", properties: {guia: true}, geometry: {type: "LineString",
                coordinates: [pts[pts.length - 1], mouse]}});
        } else if (rectStart && mouse) {
            feats.push({type: "Feature", properties: {}, geometry: {type: "Polygon", coordinates: [rectRing(rectStart, mouse)]}});
        }
        map.getSource("draw").setData({type: "FeatureCollection", features: feats});
    }
    function rectRing(a, b) {
        return [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]], [a[0], a[1]]];
    }
    function setTip(text, error) {
        if (!dtip) return;
        dtip.innerHTML = text;
        dtip.style.background = error ? "rgba(183,28,28,.9)" : "rgba(0,0,0,.75)";
    }
    function polyTip() {
        setTip(pts.length === 0 ? "Hacé click para empezar el recorte"
             : pts.length < 3 ? "Hacé click para seguir marcando el borde"
             : "Hacé click en el primer punto (o en Terminar) para cerrar");
    }
    function renderActions() {
        if (!drawing) { actions.style.display = "none"; return; }
        var btns = drawing.type === "polygon"
            ? [["fin", "Terminar", "Terminar el dibujo"], ["undo", "Borrar último punto", "Borrar el último punto"],
               ["cancel", "Cancelar", "Cancelar el dibujo"]]
            : [["cancel", "Cancelar", "Cancelar el dibujo"]];
        actions.innerHTML = btns.map(function (b) {
            return '<button type="button" data-a="' + b[0] + '" title="' + b[2] + '">' + b[1] + "</button>"; }).join("");
        actions.style.display = "flex";
    }
    actions.addEventListener("click", function (e) {
        var a = e.target.getAttribute("data-a");
        if (a === "cancel") stopDraw();
        else if (a === "undo") { pts.pop(); drawData(); polyTip(); }
        else if (a === "fin") finishPolygon();
    });

    function startDraw(type) {
        stopDraw();
        if (window._passPick) window._passPick();
        drawing = {type: type};
        pts = []; rectStart = null; mouse = null;
        dtip = hint();
        if (type === "polygon") polyTip(); else setTip("Hacé click y arrastrá para marcar el recorte");
        map.doubleClickZoom.disable();
        drawCtl.querySelectorAll("button").forEach(function (b) {
            b.classList.toggle("activo", b.getAttribute("data-t") === type); });
        renderActions();
        cursor();
    }
    function stopDraw() {
        if (!drawing) return;
        drawing = null; pts = []; rectStart = null; mouse = null;
        if (dtip) { dtip.remove(); dtip = null; }
        map.getSource("draw").setData(EMPTY);
        map.doubleClickZoom.enable();
        if (!dragPanWas) { map.dragPan.enable(); dragPanWas = true; }
        drawCtl.querySelectorAll("button").forEach(function (b) { b.classList.remove("activo"); });
        renderActions();
        cursor();
    }
    var lastDrawEnd = 0;  // el click que cierra un dibujo no es un click de edición de celdas
    function emit(ring) {
        stopDraw();
        lastDrawEnd = Date.now();
        console.log(CFG.drawn_prefix + JSON.stringify({type: "Polygon", coordinates: [ring]}));
    }

    // ¿el segmento p-q cruza a alguno de los bordes ya marcados? (sin contar los que comparten punta)
    function cross(a, b, c, d) {
        function o(p, q, r) { return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]); }
        var d1 = o(c, d, a), d2 = o(c, d, b), d3 = o(a, b, c), d4 = o(a, b, d);
        return ((d1 > 0) !== (d2 > 0)) && ((d3 > 0) !== (d4 > 0)) && d1 && d2 && d3 && d4;
    }
    function crosses(p, q, skipFirst) {
        for (var i = skipFirst ? 1 : 0; i < pts.length - 2; i++) if (cross(p, q, pts[i], pts[i + 1])) return true;
        return false;
    }
    function crossError() {
        setTip("<strong>Error:</strong> los bordes no se pueden cruzar", true);
        clearTimeout(crossError.t);
        crossError.t = setTimeout(function () { if (drawing) polyTip(); }, 2000);
    }
    function finishPolygon() {
        if (pts.length < 3) return;
        if (crosses(pts[pts.length - 1], pts[0], true)) { crossError(); return; }
        emit(pts.concat([pts[0]]));
    }

    map.on("click", function (e) {
        if (!drawing || drawing.type !== "polygon") return;
        var p = [e.lngLat.lng, e.lngLat.lat];
        if (pts.length >= 3) {  // click sobre el primer punto: cerrar
            var first = map.project(pts[0]);
            if (Math.hypot(first.x - e.point.x, first.y - e.point.y) < 10) { finishPolygon(); return; }
        }
        if (pts.length >= 2 && crosses(pts[pts.length - 1], p, false)) { crossError(); return; }
        pts.push(p);
        drawData();
        polyTip();
    });
    map.on("mousedown", function (e) {
        if (!drawing || drawing.type !== "rectangle" || e.originalEvent.button !== 0) return;
        rectStart = [e.lngLat.lng, e.lngLat.lat];
        dragPanWas = map.dragPan.isEnabled();
        map.dragPan.disable();
        setTip("Soltá el mouse para terminar");
    });
    map.on("mousemove", function (e) {
        if (!drawing) return;
        mouse = [e.lngLat.lng, e.lngLat.lat];
        drawData();
    });
    map.on("mouseup", function (e) {
        if (!drawing || drawing.type !== "rectangle" || !rectStart) return;
        var a = map.project(rectStart);
        if (Math.hypot(a.x - e.point.x, a.y - e.point.y) < 4) {  // un click sin arrastrar: no es un rectángulo
            rectStart = null; map.dragPan.enable(); dragPanWas = true; drawData();
            setTip("Hacé click y arrastrá para marcar el recorte");
            return;
        }
        emit(rectRing(rectStart, [e.lngLat.lng, e.lngLat.lat]));
    });
    document.addEventListener("keydown", function (e) {
        if (!drawing) return;
        if (e.key === "Escape") stopDraw();
        else if (e.key === "Backspace" && drawing.type === "polygon") { pts.pop(); drawData(); polyTip(); }
        else if (e.key === "Enter" && drawing.type === "polygon") finishPolygon();
    });

    // ---------- flecha de la pasada: click en A, click en B (hacia donde avanza la máquina). Esc cancela ----------
    window.malezaCancelPass = function () { if (window._passPick) window._passPick(); };
    window.malezaPickPass = function () {
        window.malezaCancelPass();
        stopDraw();
        var a = null;
        var tip = hint();
        tip.innerHTML = "Dirección de la pasada: hacé click en el punto <b>A</b> (Esc cancela)";
        map.addSource("pick", {type: "geojson", data: EMPTY});
        map.addLayer({id: "pick-line", type: "line", source: "pick", filter: ["==", ["geometry-type"], "LineString"],
                      paint: {"line-color": CFG.pass_color, "line-width": 3, "line-dasharray": [2, 2]}});
        map.addLayer({id: "pick-pt", type: "circle", source: "pick", filter: ["==", ["geometry-type"], "Point"],
                      paint: {"circle-radius": 5, "circle-color": CFG.pass_color, "circle-stroke-color": "#000",
                              "circle-stroke-width": 1}});
        function show(to) {
            var f = [{type: "Feature", properties: {}, geometry: {type: "Point", coordinates: a}}];
            if (to) f.push({type: "Feature", properties: {}, geometry: {type: "LineString", coordinates: [a, to]}});
            map.getSource("pick").setData({type: "FeatureCollection", features: f});
        }
        function stop() {
            map.off("click", click); map.off("mousemove", move);
            document.removeEventListener("keydown", key);
            tip.remove();
            map.removeLayer("pick-line"); map.removeLayer("pick-pt"); map.removeSource("pick");
            window._passPick = null; cursor();
        }
        function click(e) {
            if (!a) {
                a = [e.lngLat.lng, e.lngLat.lat];
                show(null);
                tip.innerHTML = "Ahora hacé click en el punto <b>B</b>, hacia donde avanza la máquina";
                return;
            }
            var b = e.lngLat;
            stop();
            console.log(CFG.pass_prefix + JSON.stringify([[a[1], a[0]], [b.lat, b.lng]]));
        }
        function move(e) { if (a) show([e.lngLat.lng, e.lngLat.lat]); }
        function key(e) { if (e.key === "Escape") { stop(); console.log(CFG.pass_prefix + "null"); } }
        map.on("click", click); map.on("mousemove", move);
        document.addEventListener("keydown", key);
        window._passPick = stop;
        cursor();
    };

    // ---------- edición de celdas: cada click avisa a la app, que decide si la celda se agrega o se saca ----------
    var etip = null;
    function setEdit(on) {
        editing = on;
        if (on && !etip) {
            etip = hint("bottom");
            etip.innerHTML = "Edición de celdas: click en una celda para agregarla o sacarla de la prescripción";
        } else if (!on && etip) {
            etip.remove(); etip = null;
        }
        cursor();
    }
    map.on("click", function (e) {
        // esos clicks son de otra herramienta
        if (!editing || drawing || window._passPick || Date.now() - lastDrawEnd < 400) return;
        console.log(CFG.cell_prefix + JSON.stringify([e.lngLat.lat, e.lngLat.lng]));
    });

    window.maleza = {
        set: whenReady(setLayer),
        setOrtho: whenReady(setOrtho),
        showBoxes: whenReady(function (on) { visible.boxes = on; applyVisibility("boxes"); refreshControl(); }),
        setEdit: whenReady(setEdit),
        startDraw: whenReady(function (type) { startDraw(type || "polygon"); })
    };

    map.on("load", function () {
        addVectorLayers();
        Object.keys(NAMES).forEach(applyVisibility);
        refreshControl();
        ready = true;
        queue.splice(0).forEach(function (fn) { fn(); });
    });
})();
