"""App de escritorio: cargar un ortomosaico, detectar malezas (modelo + complemento por índice de verde),
ver los polígonos, exportarlos y reentrenar.

Lanzar con:  uv run maleza app   (o doble click en abrir_app.bat)
"""
import base64
import json
import math
import numbers
import os
import re
import sys
import tempfile
import threading
import traceback
from collections import OrderedDict
from pathlib import Path

# torch antes que Qt: en Windows, si Qt carga primero sus DLLs, torch puede fallar al inicializarse
import torch  # noqa: F401
import geopandas as gpd
import rasterio
from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QFontDatabase, QIcon, QPalette
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from shapely.geometry import Point
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication, QButtonGroup,
                               QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QScrollBar,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSlider,
                               QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

from maleza import iconos
from maleza import review as rv
from maleza.lote import (DRAWN_LABEL, PERIMETER_FILTER, best_lot, clip_ortho, clip_to_perimeter, clipped_path,
                         drawn_lot, is_fresh, lot_perimeter, perimeter_in, read_lots, reproject_to_utm, utm_path)
from maleza.mapa import (BOXES_PREFIX, CELL_PREFIX, DRAWN_PREFIX, NO_WEBGL, PASS_PREFIX, available_weights, boxes_layer,
                         build_leaflet_map, build_map_page, edits_layer, grid_layer, layer_js, lots_layer, ortho_info,
                         ortho_js, ortho_preview, pass_layer, polys_layer, rx_layer)
from maleza.multiespectral import ndvi_components, polygonize_ndvi
from maleza.polygonize import clip_border, green_components, ortho_footprint, polygonize_green
from maleza.predict import detect_ortho, load_model
from maleza.prescripcion import (DEFAULT_MONITOR, PROFILES, UNITS, adapt_to_monitor, build_prescription, cell_at,
                                 export_for_monitor, grid_cell, grid_frame, grid_lines, min_patch_m2, n_polygons,
                                 over_limit, pass_heading, safe_name, summary)
from maleza.tiles import TileServer
from maleza.train import launch_training, run_status

RUNS_REFRESH_MS = 30_000     # refresco del estado de los entrenamientos
LOGO_PATH = Path(__file__).parent / "assets" / "logo.svg"  # ícono de la ventana y de la barra superior
# Inter (SIL OFL 1.1, licencia al lado): la misma letra en Windows, Mac y Linux (etapa 3 del rediseño, 2026-11-29)
FONT_PATH = Path(__file__).parent / "assets" / "fonts" / "Inter.ttf"
FONT_FAMILY = "Inter"
# colores de las capas del mapa (mapa.js), repetidos en las muestras de la interfaz: si cambian allá, cambiar acá
LAYER_COLORS = {"modelo": "#ff2d2d", "exg": "#ff8c00", "rx": "#b000ff", "fondo": "#2e7d32"}
RECENT_MAX = 5  # ortomosaicos recientes en la pantalla de inicio

# ---------- tema (REDISENO_UI.md, paso 1: tokens + QSS + QPalette) ----------
#
# Un solo lugar para los colores; nada de hex sueltos en los widgets. "grafito" (gris muy oscuro,
# acento azul) es el tema elegido por el usuario (2026-11-16) y el predeterminado. "gris" (gris medio,
# acento verde) y "claro" quedan como alternativas para cuando se implemente el selector de tema
# (REDISENO_UI.md, paso 8; todavía no hecho: por ahora se lee una sola vez de config.yaml, ui.tema).
#
# Contraste (WCAG, recalculado 2026-11-16 con la fórmula de luminancia relativa):
# - grafito: text 15.0/13.4/11.5:1, text2 7.4/6.6/5.7:1, accent 7.4/6.6/5.7:1, control 4.7/4.2/3.6:1
#   (bg/panel/elevated). El acento #7AA2F7 (H=221°) se eligió bien separado en matiz del azul que usa
#   el mapa para "verde sin detección" (#56B4E9, H=202°) para no confundirlos.
# - claro: el control de REDISENO_UI.md (#8A8F86) da 2.88:1 sobre "elevated" (no llega a 3:1); se
#   oscureció a #7E8379 (3.38:1) para cumplir WCAG 1.4.11. Resto de valores sin cambios.
# - progress (relleno de las barras de progreso, 2026-11-17): el acento mezclado hacia "elevated" lo justo para
#   que el texto de la barra ("Reproyectando… 23 %") se lea encima: 4.59 / 4.57 / 4.66:1 (grafito/gris/claro).
THEMES = {
    "grafito": {
        "bg": "#121212", "panel": "#1E1E1E", "elevated": "#2A2A2A",
        "text": "#E6E6E6", "text2": "#A3A3A3", "control": "#808080",
        "accent": "#7AA2F7", "on_accent": "#121212", "progress": "#526690",
        "warn": "#FFB74D", "error": "#F28B82",
    },
    "gris": {
        "bg": "#262626", "panel": "#303030", "elevated": "#3B3B3B",
        "text": "#EDEDED", "text2": "#B3B3B3", "control": "#8A8A8A",
        "accent": "#8FD694", "on_accent": "#1A1A1A", "progress": "#58715A",
        "warn": "#FFB74D", "error": "#F28B82",
    },
    "claro": {
        "bg": "#F4F5F2", "panel": "#FFFFFF", "elevated": "#EEF0EC",
        "text": "#1A1D1A", "text2": "#5B635B", "control": "#7E8379",
        "accent": "#2E7D32", "on_accent": "#FFFFFF", "progress": "#549457",
        "warn": "#8A5300", "error": "#B71C1C",
    },
}
DEFAULT_THEME = "grafito"


def _rgb(hexcolor):
    return tuple(int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))


def _mix(hexcolor, other, amount):
    """hexcolor mezclado hacia other (0 = hexcolor, 1 = other). Para estados hover/pressed: no depende
    de si el tema es claro u oscuro, porque mezcla con negro sobre un color ya elegido por contraste."""
    a, b = _rgb(hexcolor), _rgb(other)
    return "#" + "".join(f"{round(x + (y - x) * amount):02x}" for x, y in zip(a, b))


def _rgba(hexcolor, alpha):
    r, g, b = _rgb(hexcolor)
    return f"rgba({r}, {g}, {b}, {alpha})"


def _check_svg_path(color):
    """Tilde del checkbox marcado. Una vez que el QSS define QCheckBox::indicator, Qt deja de dibujar la
    tilde nativa: hay que darle una (si no, un checkbox marcado y uno sin marcar solo se distinguen por
    el relleno). Qt no renderiza bien una data URI en `url()` (probado); se escribe un .svg en el temp
    del sistema, uno por color, y se referencia por ruta."""
    path = os.path.join(tempfile.gettempdir(), f"maleza_check_{color.lstrip('#')}.svg")
    if not os.path.exists(path):
        svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
              f"<path d='M3.5 8.5l3 3 5.5-6.5' fill='none' stroke='{color}' stroke-width='2' "
              f"stroke-linecap='round' stroke-linejoin='round'/></svg>")
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
    return path.replace("\\", "/")


def _switch_svg_path(on, track, knob):
    """Interruptor (QCheckBox#switch): como la tilde, Qt solo lo dibuja desde un archivo (ver _check_svg_path)."""
    name = f"maleza_switch_{'on' if on else 'off'}_{track.lstrip('#')}_{knob.lstrip('#')}.svg"
    path = os.path.join(tempfile.gettempdir(), name)
    if not os.path.exists(path):
        cx = 25 if on else 9
        svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 34 18'>"
               f"<rect x='0.5' y='0.5' width='33' height='17' rx='8.5' fill='{track}'/>"
               f"<circle cx='{cx}' cy='9' r='6.5' fill='{knob}'/></svg>")
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)
    return path.replace("\\", "/")


def build_palette(t):
    """QPalette para los widgets que el QSS no cubre del todo (popups, QMessageBox, scrollbars nativos)."""
    p = QPalette()
    roles = {
        QPalette.Window: t["bg"], QPalette.WindowText: t["text"], QPalette.Base: t["panel"],
        QPalette.AlternateBase: t["elevated"], QPalette.Text: t["text"], QPalette.Button: t["elevated"],
        QPalette.ButtonText: t["text"], QPalette.Highlight: t["accent"], QPalette.HighlightedText: t["on_accent"],
        QPalette.ToolTipBase: t["elevated"], QPalette.ToolTipText: t["text"], QPalette.PlaceholderText: t["text2"],
        QPalette.BrightText: t["error"], QPalette.Link: t["accent"],
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(t["text2"]))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(t["text2"]))
    p.setColor(QPalette.Disabled, QPalette.WindowText, QColor(t["text2"]))
    return p


def build_qss(t):
    """QSS generado desde los tokens: nada de hex sueltos abajo de esta función."""
    hover, pressed = _mix(t["accent"], "#000000", 0.12), _mix(t["accent"], "#000000", 0.22)
    return f"""
QWidget {{color: {t['text']}; font-size: 10pt; font-family: "{FONT_FAMILY}";
         selection-background-color: {t['accent']}; selection-color: {t['on_accent']};}}
/* Sin "background" acá: con una regla general QWidget{{background:...}}, cada QLabel/QWidget sin
   fondo propio pinta su color opaco dentro de su propio rectángulo, tapando el fondo del contenedor
   (se veía como un recuadro fantasma alrededor de cada texto dentro de sectionHeader/appHeader/etc.,
   hallado el 2026-11-17). El fondo general lo da QMainWindow más abajo; cada contenedor con un tono
   propio (panel/elevated) ya tiene su propia regla por nombre.*/
QToolTip {{background: {t['elevated']}; color: {t['text']}; border: 1px solid {t['control']}; padding: 4px 6px;}}
QMainWindow, QDialog {{background: {t['bg']};}}

QScrollArea, QScrollArea > QWidget > QWidget {{background: {t['bg']}; border: none;}}
QSplitter::handle {{background: {t['elevated']};}}

QTabWidget::pane {{border: none; background: {t['bg']};}}
QTabBar::tab {{background: transparent; color: {t['text2']}; padding: 8px 14px; border: none;}}
QTabBar::tab:selected {{color: {t['text']}; font-weight: 600; border-bottom: 2px solid {t['accent']};}}
QTabBar::tab:hover {{color: {t['text']};}}

QGroupBox {{background: {t['panel']}; border: 1px solid {t['elevated']}; border-radius: 8px;
           margin-top: 12px; padding-top: 8px;}}
QGroupBox::title {{subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {t['text2']};}}

QPushButton {{background: {t['elevated']}; color: {t['text']}; border: 1px solid {t['control']};
             border-radius: 6px; padding: 5px 12px; min-height: 22px;}}
QPushButton:hover {{background: {_rgba(t['accent'], 30)}; border-color: {t['accent']};}}
QPushButton:pressed {{background: {_rgba(t['accent'], 55)};}}
QPushButton:disabled {{color: {t['text2']}; border-color: {t['elevated']}; background: {t['panel']};}}
QPushButton:flat {{border: none; background: transparent; padding: 2px 4px;}}
QPushButton:flat:hover {{background: {_rgba(t['accent'], 20)};}}
QPushButton:checked {{background: {_rgba(t['accent'], 60)}; border: 2px solid {t['accent']}; font-weight: 600;}}
QPushButton#primary {{background: {t['accent']}; color: {t['on_accent']}; border: none; font-weight: 600;}}
QPushButton#primary:hover {{background: {hover};}}
QPushButton#primary:pressed {{background: {pressed};}}
QPushButton#primary:disabled {{background: {t['elevated']}; color: {t['text2']};}}

QComboBox, QDoubleSpinBox, QSpinBox, QLineEdit {{background: {t['panel']}; color: {t['text']};
                                                 border: 1px solid {t['control']}; border-radius: 6px;
                                                 padding: 3px 6px; min-height: 22px;}}
QComboBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{color: {t['text2']}; border-color: {t['elevated']};}}
QComboBox::drop-down {{border: none; width: 20px;}}
QComboBox QAbstractItemView {{background: {t['panel']}; color: {t['text']}; border: 1px solid {t['control']};
                              selection-background-color: {t['accent']}; selection-color: {t['on_accent']};
                              outline: none;}}

QSlider::groove:horizontal {{height: 4px; background: {t['control']}; border-radius: 2px;}}
QSlider::sub-page:horizontal {{height: 4px; background: {t['accent']}; border-radius: 2px;}}
QSlider::add-page:horizontal {{height: 4px; background: {t['control']}; border-radius: 2px;}}
QSlider::handle:horizontal {{width: 14px; height: 14px; margin: -6px 0; border-radius: 7px;
                            background: {t['accent']}; border: none;}}
QSlider::handle:horizontal:disabled {{background: {t['control']}; border: none;}}

QCheckBox {{spacing: 8px;}}
QCheckBox::indicator, QRadioButton::indicator {{width: 16px; height: 16px; border: 1px solid {t['control']};
                                                border-radius: 4px; background: {t['panel']};}}
QRadioButton::indicator {{border-radius: 8px;}}
QCheckBox::indicator:checked {{background: {t['accent']}; border-color: {t['accent']};
                               image: url({_check_svg_path(t['on_accent'])});}}
QRadioButton::indicator:checked {{background: {t['accent']}; border-color: {t['accent']};}}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{border-color: {t['elevated']};}}

QProgressBar {{background: {t['elevated']}; border: none; border-radius: 4px; min-height: 20px; text-align: center;
              color: {t['text']}; font-size: 9pt;}}
QProgressBar::chunk {{background: {t['progress']}; border-radius: 4px;}}

QTableWidget {{background: {t['panel']}; color: {t['text']}; border: 1px solid {t['elevated']};
              gridline-color: {t['elevated']}; selection-background-color: {_rgba(t['accent'], 45)};
              selection-color: {t['text']};}}
QHeaderView::section {{background: {t['elevated']}; color: {t['text2']}; border: none; padding: 4px 6px;}}

QScrollBar:vertical, QScrollBar:horizontal {{background: {t['bg']}; border: none;}}
QScrollBar::handle {{background: {t['control']}; border-radius: 4px; min-height: 24px; min-width: 24px;}}
QScrollBar::handle:hover {{background: {t['text2']};}}
QScrollBar::add-line, QScrollBar::sub-line {{height: 0; width: 0; border: none; background: none;}}

QFrame#card {{border: 1px solid {t['elevated']}; border-radius: 8px; background: {t['panel']};}}
QFrame#card[accent="true"] {{background: {_rgba(t['accent'], 35)}; border-color: {t['accent']};}}
QLabel#cardLbl {{color: {t['text2']}; font-size: 9pt;}}
QLabel#cardVal {{font-size: 17pt; font-weight: 600;}}
QLabel#cardUnit {{color: {t['text2']}; font-size: 10.5pt; font-weight: 500;}}
QFrame#card[accent="true"] QLabel#cardLbl, QFrame#card[accent="true"] QLabel#cardUnit {{color: {t['accent']};}}
QFrame#card[accent="true"] QLabel#cardVal {{color: {t['text']};}}
QProgressBar#kpiBar {{min-height: 4px; max-height: 4px; background: {_rgba(t['accent'], 45)}; border-radius: 2px;}}
QProgressBar#kpiBar::chunk {{background: {t['accent']}; border-radius: 2px;}}
QLabel#warn {{color: {t['warn']};}}
QLabel#error {{color: {t['error']};}}
QLabel#hint {{color: {t['text2']};}}
QFrame#section {{margin: 3px 0;}}
QWidget#appHeader {{background: {t['panel']}; border-bottom: 1px solid {t['elevated']};}}
QLabel#appTitle {{font-weight: 600; font-size: 11pt;}}
QLabel#appLogo {{background: {t['accent']}; border-radius: 7px;}}
QFrame#fileChip {{background: {t['elevated']}; border: 1px solid {_mix(t['elevated'], t['control'], 0.35)};
                  border-radius: 8px;}}
QLabel#chipName {{font-weight: 600;}}
QFrame#headerSep {{background: {t['elevated']};}}
QToolButton#iconBtn {{background: transparent; border: 1px solid {_mix(t['elevated'], t['control'], 0.35)};
                      border-radius: 8px; padding: 6px;}}
QToolButton#iconBtn:hover {{background: {_rgba(t['accent'], 30)}; border-color: {t['accent']};}}
QToolButton#iconBtn::menu-indicator {{image: none; width: 0;}}
QMenu {{background: {t['panel']}; border: 1px solid {_mix(t['elevated'], t['control'], 0.35)}; padding: 4px;}}
QMenu::item {{padding: 6px 24px 6px 12px; border-radius: 4px;}}
QMenu::item:selected {{background: {_rgba(t['accent'], 45)};}}
QMenu::separator {{height: 1px; background: {t['elevated']}; margin: 4px 6px;}}
QWidget#statusLine {{background: {t['panel']}; border-top: 1px solid {t['elevated']};}}
QLabel#statusText {{color: {t['text2']}; font-size: 9pt;}}
QWidget#emptyState {{background: {t['bg']};}}
QFrame#emptyCard {{background: {t['panel']}; border: 2px dashed {_mix(t['elevated'], t['control'], 0.5)};
                   border-radius: 14px;}}
QLabel#emptyIcon {{background: {_rgba(t['accent'], 40)}; border-radius: 14px;}}
QLabel#emptyTitle {{font-size: 15pt; font-weight: 600;}}
QLabel#groupTitle {{color: {t['text2']}; font-size: 8.5pt; font-weight: 600;}}
QPushButton#recentItem {{text-align: left; background: transparent; border: 1px solid {t['elevated']};
                         border-radius: 9px; padding: 10px 12px; min-height: 40px;}}
QPushButton#recentItem:hover {{background: {_rgba(t['accent'], 22)}; border-color: {t['accent']};}}
QLabel#valueChip {{background: {t['elevated']}; border-radius: 6px; padding: 1px 8px; font-weight: 500;}}
QLabel#valueChip:disabled {{color: {t['text2']};}}
QFrame#infoBox {{background: {t['bg']}; border-radius: 8px;}}
QFrame#switchRow {{background: {t['bg']}; border: 1px solid {t['elevated']}; border-radius: 8px;}}
QFrame#rule {{background: {t['elevated']}; max-height: 1px; min-height: 1px;}}
QCheckBox#switch {{spacing: 0;}}
QCheckBox#switch::indicator {{width: 34px; height: 18px; border: none; background: transparent; border-radius: 9px;
                             image: url({_switch_svg_path(False, t['control'], t['panel'])});}}
QCheckBox#switch::indicator:checked {{image: url({_switch_svg_path(True, t['accent'], t['on_accent'])});}}
QCheckBox#switch::indicator:disabled {{image: url({_switch_svg_path(False, t['elevated'], t['control'])});}}
QWidget#panelFooter {{background: {t['panel']}; border-top: 1px solid {t['elevated']};}}
QWidget#resultsBar {{background: {t['panel']}; border-bottom: 1px solid {t['elevated']};}}

QWidget#sectionCard {{background: {t['panel']}; border: 1px solid {t['elevated']}; border-radius: 10px;
                     margin-bottom: 8px;}}
QWidget#sectionCard[open="true"] {{border-color: {_mix(t['accent'], t['panel'], 0.45)};}}
QLabel#sectionSummary {{color: {t['text2']}; font-size: 9pt;}}
QWidget#sectionHeader {{background: transparent; border: none; border-bottom: none; border-radius: 8px;}}
QWidget#sectionHeader:hover {{background: {_rgba(t['accent'], 18)};}}
QWidget#sectionHeader:focus {{border: 2px solid {t['accent']};}}
QLabel#sectionDot {{border: 2px solid {t['accent']}; border-radius: 12px; color: {t['accent']};
                   font-weight: 700; font-size: 9pt;}}
QLabel#sectionDot[done="true"] {{background: {t['accent']}; color: {t['on_accent']}; border: none;}}
QLabel#sectionBadge {{color: {t['text2']}; font-size: 9pt;}}
QLabel#sectionBadge[warn="true"] {{color: {t['warn']}; background: {_rgba(t['warn'], 40)};
                                   padding: 2px 8px; border-radius: 10px;}}

QWidget#segGroup {{background: {t['elevated']}; border-radius: 8px;}}
QPushButton#segBtn {{background: transparent; color: {t['text2']}; border: none; border-radius: 6px;
                     padding: 6px 10px;}}
QPushButton#segBtn:checked {{background: {t['panel']}; color: {t['text']}; font-weight: 600;}}
QPushButton#segBtn:hover:!checked {{color: {t['text']};}}
"""


class Task(QObject):
    """Corre fn(emit_progress) en un hilo aparte y avisa por señales (que llegan al hilo de la UI)."""
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.done.emit(self.fn(self.progress.emit))
        except Exception:
            self.failed.emit(traceback.format_exc())


class MapPage(QWebEnginePage):
    """Recibe del mapa el polígono dibujado (ver mapa._DrawBridge)."""
    drawn = Signal(str)
    pass_drawn = Signal(str)  # flecha A -> B de la dirección de la pasada
    cell_clicked = Signal(str)  # [lat, lon] de un click con la edición de celdas activa
    no_webgl = Signal()  # la página de MapLibre no tiene WebGL2: hay que cargar la de Leaflet
    boxes_toggled = Signal(bool)  # casilla "Mostrar cajas del modelo" de la leyenda del mapa

    def javaScriptConsoleMessage(self, level, message, line, source):
        if message.startswith(DRAWN_PREFIX):
            self.drawn.emit(message[len(DRAWN_PREFIX):])
        elif message.startswith(PASS_PREFIX):
            self.pass_drawn.emit(message[len(PASS_PREFIX):])
        elif message.startswith(CELL_PREFIX):
            self.cell_clicked.emit(message[len(CELL_PREFIX):])
        elif message == NO_WEBGL:
            self.no_webgl.emit()
        elif message.startswith(BOXES_PREFIX):
            self.boxes_toggled.emit(message[len(BOXES_PREFIX):] == "1")


class NoWheelOnValues(QObject):
    """Filtro de eventos de toda la app: la rueda del mouse no cambia el valor de ningún control (sliders,
    desplegables, cuadros numéricos), a pedido del usuario (2026-11-17). Antes solo los sliders lo
    hacían; los desplegables y la tabla de dosis cambiaban de valor al pasar la rueda por encima mientras
    se scrolleaba el panel. La rueda se reenvía al área con scroll más cercana, que sigue scrolleando.
    Las barras de scroll y el mapa (QWebEngineView) no se tocan."""

    VALUE_WIDGETS = (QComboBox, QAbstractSpinBox, QAbstractSlider)

    def eventFilter(self, obj, event):
        if (event.type() != QEvent.Wheel or not isinstance(obj, self.VALUE_WIDGETS)
                or isinstance(obj, QScrollBar)):
            return False
        area = obj.parentWidget()
        # la más cercana que realmente scrollee: la tabla de dosis es un área de scroll sin scroll
        while area is not None and not (isinstance(area, QAbstractScrollArea)
                                        and area.verticalScrollBar().maximum() > 0):
            area = area.parentWidget()
        if area is not None:
            QApplication.sendEvent(area.viewport(), event)
        return True


class FloatSlider(QWidget):
    valueChanged = Signal(float)

    def __init__(self, label, lo, hi, step, value, tip="", unit=""):
        super().__init__()
        self.lo, self.step, self.unit = lo, step, unit
        self.decimals = max(0, -math.floor(math.log10(step)))
        self.slider = QSlider(Qt.Horizontal)  # la rueda la bloquea NoWheelOnValues
        self.slider.setRange(0, round((hi - lo) / step))
        self.slider.setValue(round((min(max(value, lo), hi) - lo) / step))
        self.val = QLabel()
        self.val.setObjectName("valueChip")
        title = QLabel(label)
        title.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(title, 1)
        head.addWidget(self.val)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.addLayout(head)
        lay.addWidget(self.slider)
        self.setToolTip(tip)
        self.slider.valueChanged.connect(self._changed)
        self._changed()

    def value(self):
        return round(self.lo + self.slider.value() * self.step, 6)

    def _changed(self, *_):
        self.val.setText(f"{self.value():.{self.decimals}f}" + (f" {self.unit}" if self.unit else ""))
        self.valueChanged.emit(self.value())


class Card(QFrame):
    """Tarjeta de la barra de resultados. accent=True: la de "A aplicar", con fondo y texto en el color del tema y una
    barra con la proporción (set_fraction). swatch: muestra del color de la capa en el mapa. El valor se separa en
    número y unidad ("24.84 ha" -> "24.84" grande + "ha" chica), como en la maqueta de la etapa 3 (2026-11-29)."""

    def __init__(self, label, tip="", accent=False, swatch=None):
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setProperty("accent", accent)
        self.setToolTip(tip)
        self.lbl = QLabel(label)
        self.lbl.setObjectName("cardLbl")
        head = QHBoxLayout()
        head.setSpacing(6)
        if swatch:
            sw = QLabel()
            sw.setFixedSize(8, 8)
            sw.setStyleSheet(f"background: {swatch}; border-radius: 2px;")
            head.addWidget(sw)
        head.addWidget(self.lbl, 1)
        self.val, self.unit = QLabel("—"), QLabel("")
        self.val.setObjectName("cardVal")
        self.unit.setObjectName("cardUnit")
        self.val.setTextInteractionFlags(Qt.TextSelectableByMouse)
        f = self.val.font()
        f.setFeature(QFont.Tag("tnum"), 1)  # dígitos de ancho fijo: con Inter el punto decimal se ve bien (probado)
        self.val.setFont(f)
        row = QHBoxLayout()
        row.setSpacing(5)
        row.addWidget(self.val, 0, Qt.AlignBaseline)
        row.addWidget(self.unit, 1, Qt.AlignBaseline)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(3)
        lay.addLayout(head)
        lay.addLayout(row)
        self.bar = None
        if accent:
            self.bar = QProgressBar()
            self.bar.setObjectName("kpiBar")
            self.bar.setTextVisible(False)
            self.bar.setRange(0, 1000)
            self.bar.setValue(0)
            lay.addWidget(self.bar)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def set(self, value):
        text = str(value)
        num, _, unit = text.rpartition(" ")
        if num and unit and not unit[0].isdigit():
            self.val.setText(num)
            self.unit.setText(unit)
        else:
            self.val.setText(text)
            self.unit.setText("")
        if self.bar is not None and text == "—":
            self.bar.setValue(0)

    def set_label(self, text):
        self.lbl.setText(text)

    def set_fraction(self, frac):
        if self.bar is not None:
            self.bar.setValue(round(max(0.0, min(1.0, frac)) * 1000))


class _DoseTable:
    """Las hectáreas de cada fila de dosis. Antes era una QTableWidget (los campos quedaban cortados dentro de las
    celdas); el resto de la app sigue usando rx_table.item(fila, 2).setText(...)."""

    def __init__(self, ha_labels):
        self._ha = ha_labels

    def item(self, row, col):
        assert col == 2, "solo la columna de hectáreas"
        return self._ha[row]


def label(text, kind=None):
    w = QLabel(text)
    w.setWordWrap(True)
    if kind:
        w.setObjectName(kind)
    return w


def section(title, color=None, header=None, trailing=None):
    """Grupo de ajustes relacionados: título en mayúsculas chicas con una muestra del color con que se pinta en el mapa
    (rojo = detectado por el modelo, naranja = sin detección). Antes era una franja de color a la izquierda; la
    maqueta de la etapa 3 (2026-11-29) la cambió por la muestra.

    header reemplaza el título (compatibilidad); trailing va a la derecha del título (por ejemplo el interruptor que
    activa el grupo). Devuelve (frame, layout) para seguir agregando widgets."""
    frame = QFrame()
    frame.setObjectName("section")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(0, 4, 0, 2)
    lay.setSpacing(10)
    if header is not None and trailing is None:
        lay.addWidget(header)
        return frame, lay
    row = QHBoxLayout()
    row.setSpacing(8)
    if color:
        sw = QLabel()
        sw.setFixedSize(10, 10)
        sw.setStyleSheet(f"background: {color}; border-radius: 3px;")
        row.addWidget(sw)
    row.addWidget(label(title.upper(), "groupTitle"), 1)
    if trailing is not None:
        row.addWidget(trailing)
    lay.addLayout(row)
    return frame, lay


def rule():
    """Línea divisoria entre grupos de un mismo paso."""
    line = QFrame()
    line.setObjectName("rule")
    return line


class _ClickableWidget(QWidget):
    """Encabezado de Section: responde a click y, para que Tab/Enter/Espacio funcionen igual que en un
    botón (REDISENO_UI.md, criterios de aceptación), a teclado."""
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_StyledBackground, True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


class Section(QWidget):
    """Sección plegable del panel izquierdo (REDISENO_UI.md 3.2), reemplaza los QGroupBox numerados.

    Varias Section pueden estar abiertas a la vez: el estado de cada una es independiente (no es un
    acordeón exclusivo). addWidget/addLayout agregan al cuerpo, así que migrar un QGroupBox alcanza con
    cambiar cómo se crea la sección: el resto del código que le agrega widgets no cambia.
    """
    toggled = Signal(bool)

    def __init__(self, number, title, open=False):
        super().__init__()
        self.setObjectName("sectionCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.number = number
        self._open = open

        self.header = _ClickableWidget()
        self.header.setObjectName("sectionHeader")
        self.header.setCursor(Qt.PointingHandCursor)
        self.header.setMinimumHeight(52)
        self.header.setAccessibleName(title)
        self.dot = QLabel()
        self.dot.setObjectName("sectionDot")
        self.dot.setFixedSize(24, 24)
        self.dot.setAlignment(Qt.AlignCenter)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("font-weight: 600;")
        self.summary = QLabel("")
        self.summary.setObjectName("sectionSummary")
        self.summary.hide()
        titles = QVBoxLayout()
        titles.setSpacing(1)
        titles.setContentsMargins(0, 8, 0, 8)
        titles.addWidget(title_lbl)
        titles.addWidget(self.summary)
        self.badge = QLabel()
        self.badge.setObjectName("sectionBadge")
        self.chevron = label("▸", "hint")
        self.chevron.setFixedWidth(14)

        head_lay = QHBoxLayout(self.header)
        head_lay.setContentsMargins(14, 0, 12, 0)
        head_lay.setSpacing(12)
        head_lay.addWidget(self.dot)
        head_lay.addLayout(titles, 1)
        head_lay.addWidget(self.badge)
        head_lay.addWidget(self.chevron)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(14, 2, 14, 16)
        self.body_layout.setSpacing(12)
        self.body.setVisible(open)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(self.body)

        self.header.clicked.connect(self.toggle)
        self.set_done(False)
        self.set_badge("")
        self._update_chevron()
        self._polish_open()

    def addWidget(self, w):  # para migrar un QGroupBox: bl = box.body_layout y el resto no cambia
        self.body_layout.addWidget(w)

    def addLayout(self, lo):
        self.body_layout.addLayout(lo)

    def toggle(self):
        self.set_open(not self._open)

    def set_open(self, open_):
        if open_ == self._open:
            return
        self._open = open_
        self.body.setVisible(open_)
        self._update_chevron()
        self._polish_open()
        self.toggled.emit(open_)

    def is_open(self):
        return self._open

    def _polish_open(self):
        self.setProperty("open", self._open)  # borde del color del tema en el paso abierto (QSS sectionCard[open])
        self.style().unpolish(self)
        self.style().polish(self)

    def set_summary(self, text):
        """Línea de resumen debajo del título: qué se hizo en el paso o qué hay que hacer."""
        self.summary.setText(text)
        self.summary.setVisible(bool(text))

    def _update_chevron(self):
        self.chevron.setText("▾" if self._open else "▸")

    def set_done(self, done):
        """El círculo pasa a tilde cuando ya pasó algo en la sección (ver MainWindow._refresh_sections)."""
        self.dot.setText("✓" if done else str(self.number))
        self.dot.setProperty("done", done)
        self.dot.style().unpolish(self.dot)
        self.dot.style().polish(self.dot)

    def set_badge(self, text, warn=False):
        """El texto del badge cambia con el estado, no solo el color (criterio de accesibilidad del doc)."""
        self.badge.setText(text)
        self.badge.setProperty("warn", warn)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)


class TrainingTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win, self.cfg = win, win.cfg
        lay = QVBoxLayout(self)
        lay.addWidget(label("Tiles etiquetados en el pool (sin contar sintéticos):"))
        self.pool = QTableWidget(0, 2)
        self.pool.setHorizontalHeaderLabels(["Ortomosaico", "Tiles"])
        self.pool.verticalHeader().hide()
        self.pool.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.pool.setEditTriggers(QTableWidget.NoEditTriggers)
        self.pool.setMaximumHeight(160)
        lay.addWidget(self.pool)

        lay.addWidget(label("<b>Corridas</b>"))
        self.runs_lbl = label("")
        self.runs_lbl.setTextFormat(Qt.RichText)
        lay.addWidget(self.runs_lbl)

        box = QGroupBox("Reentrenar con todo el pool")
        form = QVBoxLayout(box)
        self.name = QLineEdit()
        form.addWidget(QLabel("Nombre de la corrida"))
        form.addWidget(self.name)
        self.base_model = QRadioButton("Modelo seleccionado (fine-tuning, más rápido)")
        self.base_coco = QRadioButton("Pesos COCO (desde cero)")
        self.base_model.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.base_model)
        group.addButton(self.base_coco)
        form.addWidget(QLabel("Partir de"))
        form.addWidget(self.base_model)
        form.addWidget(self.base_coco)
        self.epochs = QSpinBox()
        self.epochs.setRange(10, 500)
        self.epochs.setSingleStep(10)
        self.epochs.setValue(60)
        row = QHBoxLayout()
        row.addWidget(QLabel("Épocas"))
        row.addWidget(self.epochs, 1)
        form.addLayout(row)
        form.addWidget(label("Arma un dataset nuevo en data/datasets/<nombre> (split espacial + sintéticos) y "
                             "entrena en segundo plano: sigue aunque cierres la app. En CPU ~3 min por época.",
                             "hint"))
        self.running_warn = label("", "warn")
        self.force = QCheckBox("Lanzar igual")
        form.addWidget(self.running_warn)
        form.addWidget(self.force)
        self.launch_btn = QPushButton("Lanzar entrenamiento")
        form.addWidget(self.launch_btn)
        lay.addWidget(box)
        lay.addStretch(1)

        self.base_model.toggled.connect(lambda on: self.epochs.setValue(60 if on else 150))
        self.name.textChanged.connect(self._update_button)
        self.force.toggled.connect(self._update_button)
        self.launch_btn.clicked.connect(self.launch)
        self.existing, self.running = set(), []
        self.refresh()
        timer = QTimer(self)
        timer.timeout.connect(self.refresh)
        timer.start(RUNS_REFRESH_MS)

    def refresh(self):
        pool = rv.training_pool_summary(self.cfg)
        self.pool.setRowCount(len(pool))
        for i, (orto, n) in enumerate(pool.items()):
            self.pool.setItem(i, 0, QTableWidgetItem(str(orto)))
            self.pool.setItem(i, 1, QTableWidgetItem(str(n)))

        runs = run_status(self.cfg["paths"]["runs_dir"])
        self.running = [r for r in runs if r["running"]]
        lines = []
        for r in runs[-6:]:
            estado = "🟢 entrenando" if r["running"] else "✔ terminado"
            map50 = f" · mAP50 {r['map50_best']:.3f}" if r["map50_best"] is not None else ""
            lines.append(f"<b>{r['name']}</b> — {estado} · época {r['epoch']}/{r['epochs']}{map50}")
        self.runs_lbl.setText("<br>".join(lines) or "Sin corridas.")

        old_existing, self.existing = self.existing, {r["name"] for r in runs}
        if not self.name.text() or self.name.text() in self.existing - old_existing:
            n = 1
            while f"app_v{n}" in self.existing:
                n += 1
            self.name.setText(f"app_v{n}")
        if self.running:
            self.running_warn.setText(f"Ya hay un entrenamiento en curso ({', '.join(r['name'] for r in self.running)}). "
                                      "Dos a la vez compiten por la CPU y tardan el doble.")
        self.running_warn.setVisible(bool(self.running))
        self.force.setVisible(bool(self.running))
        self._update_button()

    def _update_button(self, *_):
        name = self.name.text().strip()
        self.launch_btn.setEnabled(bool(name) and name not in self.existing
                                   and (not self.running or self.force.isChecked()))

    def launch(self):
        weights = self.win.weights() if self.base_model.isChecked() else None
        log = launch_training(self.win.config_path, self.name.text().strip(), weights=weights,
                              epochs=self.epochs.value())
        QMessageBox.information(self, "Entrenamiento", f"Entrenamiento lanzado.\nLog: {log}")
        self.force.setChecked(False)
        self.refresh()


class MainWindow(QMainWindow):
    def __init__(self, cfg, config_path):
        super().__init__()
        self.cfg, self.config_path = cfg, str(config_path)
        self._wheel_filter = NoWheelOnValues(self)  # la rueda nunca cambia valores (ver la clase)
        QApplication.instance().installEventFilter(self._wheel_filter)
        self.setWindowIcon(QIcon(str(LOGO_PATH)))
        self.theme_key = cfg.get("ui", {}).get("tema") if cfg.get("ui", {}).get("tema") in THEMES else DEFAULT_THEME
        self.theme = THEMES[self.theme_key]
        self.tmp = tempfile.TemporaryDirectory(prefix="maleza_", ignore_cleanup_errors=True)
        self._tasks = set()
        self._session = 0                  # sube con "Empezar de cero": descarta lo que termine de antes (run)
        self.models = {}
        # orto a resolución completa en el mapa al acercarse; overviews (vista rápida de lejos) en outputs/_vista_mapa
        self.tiles = TileServer(os.path.join(self.cfg["paths"]["outputs_dir"], "_vista_mapa"))
        self.footprints = {}               # orto -> polígono del área con datos (para excluir el borde)
        self.green_cache = OrderedDict()   # (orto, umbral, res, cierre, motas, ventana pico) -> green_components, máx. 2
        # (orto elegido, recorte o None) -> (data URI de la vista previa, bounds). Se arma del archivo que eligió el
        # usuario (en cualquier CRS) y, con recorte, recortada al lote: se ve enseguida, sin esperar la copia en UTM
        # ni el recorte a resolución completa, que siguen en segundo plano (_preview_key, _request_preview).
        self.previews = {}
        self._previews_pending = set()
        self._map_key = None               # vista previa que muestra el mapa (al cambiar, se vuelve a encuadrar)
        self.detect_queued = None          # _preview_key con "Detectar" pedido antes de que el orto esté listo
        self._sections_opened_for = None   # orto para el que ya se abrieron las secciones 1 y 2
        self._bands = {}                   # orto elegido -> ortho_info (bandas, multiespectral) del archivo original
        self.ndvi_cache = OrderedDict()    # (orto, umbral NDVI, ...) -> ndvi_components, máx. 1 (en o2 pesa ~3 GB)
        # celdas editadas a mano sobre la prescripción: (grilla, columna, fila) -> (polígono, agregada). En orden: la
        # última manda. Sobreviven a cambios de buffer, monitor o ajustes; se borran al detectar de nuevo.
        self.cell_edits = OrderedDict()
        # Las ediciones se aplican a la prescripción al exportar (o al generarla de nuevo), no en cada click (pedido
        # del usuario, 2026-11-19). rx_edits: las que usó la prescripción que está generada.
        self.rx_edits = ()
        self._edit_note = ""  # aviso pasajero: ediciones descartadas porque cambió la grilla
        self._grid_redraw = QTimer(self)  # con la edición activa, la grilla del mapa sigue al tamaño de celda
        self._grid_redraw.setSingleShot(True)
        self._grid_redraw.setInterval(400)
        self._grid_redraw.timeout.connect(self._redraw_edit_grid)
        self.info = None
        self.utm = {}                      # orto elegido -> con cuál se trabaja: él mismo, o su copia en UTM si venía
        #                                    en grados (None mientras se reproyecta)
        self.perim = None                  # {"path", "gdf", "recorte", "i"} lote al que ya se recortó
        self.lots = None                   # {"path", "gdf"} capa cargada
        self.lot_auto = None               # (orto, capa) para los que ya se buscó el lote
        self.lot_auto_job = 0              # la última búsqueda vale solo si nadie cambió la elección después
        self.clips = {}                    # (orto, recorte) -> orto recortado al lote
        self.clipping = None               # (orto, perímetro) que se está recortando
        self.det = None                    # {"ortho", "weights", "raw", "n_raw"}
        self.final = self.polys = None
        self.rx = self.rx_boundary = None  # prescripción generada y límite del lote que usó
        self.rx_job = 0  # la última prescripción pedida: las anteriores se descartan al terminar
        self.rx_base = None  # (polígonos, ajustes, zonas sin adaptar a un monitor)
        self.rx_base_lock = threading.Lock()
        self.poly_busy = self.poly_pending = False
        # La página del mapa se carga una vez (_load_map_page) y las capas se le mandan por JS (render_map).
        # _map_state: None (muestra un aviso), "loading" o "ready". _map_sent: capa -> lo que ya se le mandó.
        self._map_state, self._map_sent, self._map_url = None, {}, None
        self._leaflet = False  # True si no hay WebGL2: mapa de Leaflet de respaldo (_map_without_webgl)
        # GeoJSON de las capas grandes, armado en el hilo de fondo del cálculo que las produce (_layer_text)
        self._layer_cache = {}
        self.pass_line = None     # ((latA, lonA), (latB, lonB)) dirección de la pasada marcada en el mapa
        self.pass_picking = False  # se está marcando la flecha

        self.setWindowTitle("Detección de malezas en ortomosaicos")
        self.resize(1500, 920)

        # Antes que _build_detection_panel: su _set_result_enabled(False) ya necesita self.results_bar.
        self.results_bar = self._build_results_bar()

        tabs = QTabWidget()
        detection_tab = QWidget()
        dt_lay = QVBoxLayout(detection_tab)
        dt_lay.setContentsMargins(0, 0, 0, 0)
        dt_lay.setSpacing(0)
        # El scroll y el pie van por fuera de _build_detection_panel (REDISENO_UI.md 3.5): así
        # "Aplicar ajustes" queda siempre a la vista, no se pierde al scrollear el panel.
        dt_lay.addWidget(self._scroll(self._build_detection_panel()), 1)
        dt_lay.addWidget(self._build_footer())
        tabs.addTab(detection_tab, "Detección")
        # Ocultas a pedido del usuario (2026-11-16): no hacen falta por ahora. El código sigue acá
        # (TrainingTab arriba, ReviewTab en revision_rapida.py) para volver a mostrarlas más adelante.
        # tabs.addTab(self._scroll(TrainingTab(self)), "Entrenamiento")
        # from maleza.revision_rapida import ReviewTab  # TEMPORAL: revision_rapida
        # tabs.addTab(self._scroll(ReviewTab(self)), "Revisión (temporal)")
        tabs.setMinimumWidth(400)  # el contenido pide ~380 px; con la barra de scroll vertical, 400 entra sin cortes
        # Con una sola pestaña, la tira de QTabWidget no aporta nada (REDISENO_UI.md paso 2): se oculta.
        # Si Entrenamiento/Revisión vuelven, pasan a la barra superior (botones propios, no esta tira).
        tabs.tabBar().setVisible(False)

        header = QWidget()
        header.setObjectName("appHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        header.setFixedHeight(52)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 12, 0)
        hl.setSpacing(12)
        self.logo_lbl = QLabel()
        self.logo_lbl.setObjectName("appLogo")
        self.logo_lbl.setFixedSize(28, 28)
        self.logo_lbl.setAlignment(Qt.AlignCenter)
        hl.addWidget(self.logo_lbl)
        title = QLabel("Detección de malezas")
        title.setObjectName("appTitle")
        hl.addWidget(title)
        self.header_sep = QFrame()
        self.header_sep.setObjectName("headerSep")
        self.header_sep.setFixedSize(1, 24)
        self.header_sep.hide()
        hl.addWidget(self.header_sep)
        self.file_chip = self._build_file_chip()
        hl.addWidget(self.file_chip)
        hl.addStretch(1)
        hl.addWidget(self.open_btn)  # se crea en _build_detection_panel (lo habilitan/deshabilitan los procesos)
        # Configuración: tema y "Empezar de cero" (antes, combo de tema en la barra y botón ancho en el pie)
        self.settings_btn = QToolButton()
        self.settings_btn.setObjectName("iconBtn")
        self.settings_btn.setToolTip("Configuración")
        self.settings_btn.setAccessibleName("Configuración")
        self.settings_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.settings_btn)
        menu.setToolTipsVisible(True)
        tema_menu = menu.addMenu("Tema")
        self.theme_actions = QActionGroup(self)
        self.theme_actions.setExclusive(True)
        for key, nombre in (("grafito", "Grafito"), ("gris", "Gris"), ("claro", "Claro")):
            act = QAction(nombre, self, checkable=True)
            act.setData(key)
            act.setChecked(key == self.theme_key)
            act.triggered.connect(lambda _=False, k=key: self._set_theme(k))
            self.theme_actions.addAction(act)
            tema_menu.addAction(act)
        menu.addSeparator()
        # a pedido del usuario (2026-11-18): empezar de cero con otro ortomosaico sin cerrar la app
        reset_act = menu.addAction("Empezar de cero (otro ortomosaico)")
        reset_act.setToolTip("Descarga el ortomosaico, el perímetro, la detección y la prescripción. "
                             "Los ajustes y el modelo quedan como están. Los archivos en disco no se borran.")
        reset_act.triggered.connect(self.reset_session)
        self.settings_btn.setMenu(menu)
        hl.addWidget(self.settings_btn)

        self.view = QWebEngineView()
        page = MapPage(self.view)
        page.drawn.connect(self.on_drawn)
        page.pass_drawn.connect(self.on_pass_drawn)
        page.cell_clicked.connect(self.on_cell_clicked)
        page.no_webgl.connect(self._map_without_webgl)
        page.boxes_toggled.connect(self.c_boxes.setChecked)
        self.view.setPage(page)
        # soltar un archivo sobre el mapa lo abriría como página: que lo reciba la ventana (dropEvent)
        self.view.setAcceptDrops(False)
        # el mapa es un .html local; el satélite viene de internet
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        self.view.loadFinished.connect(self._map_loaded)
        self._show_placeholder("Elegí un ortomosaico para ver el mapa.")

        # La barra de resultados va arriba del mapa, hermana de self.view (REDISENO_UI.md 3.6: no superpuesta). Sin
        # orto, en lugar del mapa se ve la pantalla de inicio (abrir, arrastrar, recientes): right_stack.
        map_pane = QWidget()
        right_lay = QVBoxLayout(map_pane)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        right_lay.addWidget(self.results_bar)
        right_lay.addWidget(self.view, 1)
        right_lay.addWidget(self.status_line)
        self.empty_state = self._build_empty_state()
        self.right_stack = QStackedWidget()
        self.right_stack.addWidget(self.empty_state)
        self.right_stack.addWidget(map_pane)

        split = QSplitter()
        split.addWidget(tabs)
        split.addWidget(self.right_stack)
        split.setStretchFactor(1, 1)
        split.setSizes([420, 1080])

        central = QWidget()
        central_lay = QVBoxLayout(central)
        central_lay.setContentsMargins(0, 0, 0, 0)
        central_lay.setSpacing(0)
        central_lay.addWidget(header)
        central_lay.addWidget(split, 1)
        self.setCentralWidget(central)
        self.setAcceptDrops(True)  # soltar un .tif en la ventana lo abre

        self._load_lists()
        self._apply_icons()

    # ---------- armado de la UI ----------

    def _map_placeholder(self, text):
        """HTML del mapa mientras no hay nada que mostrar (sin orto, reproyectando, preparando la vista).
        Con los colores del tema: antes era gris sobre blanco, no se notaba al cambiar de tema."""
        t = self.theme
        return (f"<body style='margin:0;height:100vh;display:flex;align-items:center;justify-content:center;"
                f"font:14px {FONT_FAMILY},\"Segoe UI\",sans-serif;color:{t['text2']};background:{t['bg']}'>"
                f"{text}</body>")

    def _show_placeholder(self, text):
        """Reemplaza el mapa por un aviso. El mapa se vuelve a cargar entero cuando haya algo que mostrar."""
        self._map_state, self._map_sent = None, {}
        self.view.setHtml(self._map_placeholder(text))

    def _set_theme(self, key):
        """Selector de tema (REDISENO_UI.md paso 8): cambia en caliente, sin reabrir la app. Los colores
        de las capas del mapa y las franjas rojo/naranja de Ajustes no dependen del tema (son hex fijos,
        a propósito: ver REDISENO_UI.md paso 7), así que no hace falta tocarlos."""
        if key not in THEMES or key == self.theme_key:
            return
        self.theme_key, self.theme = key, THEMES[key]
        app = QApplication.instance()
        app.setPalette(build_palette(self.theme))
        app.setStyleSheet(build_qss(self.theme))
        for act in self.theme_actions.actions():
            act.setChecked(act.data() == key)
        self._apply_icons()
        if self._map_state is None and not self.ortho_combo.currentData():  # muestra el aviso: refrescarlo
            self._show_placeholder("Elegí un ortomosaico para ver el mapa.")
        self._save_tema(key)

    def _save_tema(self, key):
        """Guarda ui.tema en config.yaml. No usa pyyaml para escribir: pisaría todos los comentarios del
        archivo. Solo reemplaza el valor de esa clave con una regex; si falla, sigue andando en esta
        sesión nomás (es una preferencia de interfaz, no algo que rompa la app)."""
        path = Path(self.config_path)
        try:
            text = path.read_text(encoding="utf-8")
            new_text = re.sub(r"(?m)^(\s*tema:\s*)\S+", lambda m: m.group(1) + key, text, count=1)
            if new_text != text:
                path.write_text(new_text, encoding="utf-8")
        except OSError:
            pass

    def _build_file_chip(self):
        """Orto abierto en la barra superior: nombre y resolución · tamaño · CRS (antes, una fila en el paso 1)."""
        chip = QFrame()
        chip.setObjectName("fileChip")
        chip.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(10, 5, 12, 5)
        lay.setSpacing(8)
        self.chip_icon = QLabel()
        self.chip_icon.setFixedSize(15, 15)
        self.chip_name = QLabel()
        self.chip_name.setObjectName("chipName")
        self.chip_meta = QLabel()
        self.chip_meta.setObjectName("hint")
        for w in (self.chip_icon, self.chip_name, self.chip_meta):
            lay.addWidget(w)
        chip.hide()
        return chip

    def _build_empty_state(self):
        """Pantalla de inicio en lugar del mapa vacío (etapa 3): abrir, arrastrar a la ventana y recientes."""
        w = QWidget()
        w.setObjectName("emptyState")
        w.setAttribute(Qt.WA_StyledBackground, True)
        col = QWidget()
        col.setFixedWidth(520)
        cl = QVBoxLayout(col)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(22)
        card = QFrame()
        card.setObjectName("emptyCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        v = QVBoxLayout(card)
        v.setContentsMargins(32, 34, 32, 30)
        v.setSpacing(12)
        self.empty_icon = QLabel()
        self.empty_icon.setObjectName("emptyIcon")
        self.empty_icon.setFixedSize(56, 56)
        self.empty_icon.setAlignment(Qt.AlignCenter)
        title = QLabel("Abrí un ortomosaico para empezar")
        title.setObjectName("emptyTitle")
        train_res = self.cfg["predict"].get("train_resolution_m")
        text = label("GeoTIFF RGB o multiespectral, en cualquier sistema de coordenadas."
                     + (f" El modelo está entrenado con {train_res * 100:.0f} cm/px." if train_res else ""), "hint")
        text.setFixedWidth(400)  # con ancho libre, un QLabel con salto de línea centrado se achica y corta el texto
        self.empty_open_btn = QPushButton("Abrir ortomosaico…")
        self.empty_open_btn.setObjectName("primary")
        self.empty_open_btn.setMinimumHeight(40)
        self.empty_open_btn.clicked.connect(self.open_ortho)
        drop = QLabel("o arrastralo a esta ventana")
        drop.setObjectName("hint")
        for lbl_w in (title, text, drop):
            lbl_w.setAlignment(Qt.AlignCenter)
        for wd in (self.empty_icon, title, text, self.empty_open_btn, drop):
            v.addWidget(wd, 0, Qt.AlignHCenter)
        cl.addWidget(card)
        self.recent_box = QWidget()
        rl = QVBoxLayout(self.recent_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        rl.addWidget(label("RECIENTES", "groupTitle"))
        self.recent_list = QVBoxLayout()
        self.recent_list.setSpacing(6)
        rl.addLayout(self.recent_list)
        cl.addWidget(self.recent_box)
        outer = QVBoxLayout(w)
        outer.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(col)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)
        self._refresh_recent()
        return w

    def _recent(self):
        try:
            items = json.loads(QSettings().value("recientes", "[]"))
            return [r for r in items if isinstance(r, dict) and r.get("path")]
        except (TypeError, ValueError):
            return []

    def _add_recent(self, path, meta):
        import datetime
        items = [r for r in self._recent() if os.path.normcase(r["path"]) != os.path.normcase(path)]
        items.insert(0, {"path": path, "meta": meta, "fecha": datetime.date.today().isoformat()})
        QSettings().setValue("recientes", json.dumps(items[:RECENT_MAX]))
        self._refresh_recent()

    def _refresh_recent(self):
        """Botones de la lista de recientes (solo los archivos que siguen existiendo)."""
        import datetime
        while self.recent_list.count():
            item = self.recent_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        today = datetime.date.today()
        meses = "ene feb mar abr may jun jul ago sep oct nov dic".split()
        shown = 0
        for r in self._recent():
            if not os.path.exists(r["path"]):
                continue
            try:
                d = datetime.date.fromisoformat(r.get("fecha", ""))
                when = "Hoy" if d == today else f"{d.day} {meses[d.month - 1]}"
            except ValueError:
                when = ""
            btn = QPushButton()
            btn.setObjectName("recentItem")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(r["path"])
            btn.setAccessibleName(f"Abrir {os.path.basename(r['path'])}")
            bl = QHBoxLayout(btn)
            bl.setContentsMargins(12, 6, 12, 6)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            name = QLabel(os.path.basename(r["path"]))
            name.setStyleSheet("font-weight: 500;")
            meta = label(r.get("meta", ""), "hint")
            texts.addWidget(name)
            texts.addWidget(meta)
            bl.addLayout(texts, 1)
            bl.addWidget(label(when, "hint"))
            for lbl_w in (name, meta):
                lbl_w.setAttribute(Qt.WA_TransparentForMouseEvents)
            btn.setMinimumHeight(62)
            btn.clicked.connect(lambda _=False, pth=r["path"]: self.open_ortho_path(pth))
            self.recent_list.addWidget(btn)
            shown += 1
        self.recent_box.setVisible(shown > 0)

    def _switch_row(self, title, sub, switch):
        """Fila con título, una ayuda corta y el interruptor a la derecha (grilla, agrandar manchones)."""
        row = QFrame()
        row.setObjectName("switchRow")
        row.setAttribute(Qt.WA_StyledBackground, True)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(QLabel(title))
        texts.addWidget(label(sub, "hint"))
        lay.addLayout(texts, 1)
        lay.addWidget(switch)
        return row

    def _apply_icons(self):
        """Íconos con los colores del tema actual (se repinta al cambiar de tema)."""
        t = self.theme
        self.logo_lbl.setPixmap(iconos.pixmap("logo", t["on_accent"], 16, stroke=2.2))
        self.empty_icon.setPixmap(iconos.pixmap("layers", t["accent"], 28, stroke=1.8))
        self.chip_icon.setPixmap(iconos.pixmap("layers", t["text2"], 15))
        self.monitor_info_icon.setPixmap(iconos.pixmap("info", t["text2"], 15))
        self.settings_btn.setIcon(iconos.icon("settings", t["text2"], 16))
        for btn, name in ((self.open_btn, "folder"), (self.draw_btn, "polygon"), (self.perim_btn, "upload"),
                          (self.heading_btn, "arrow"), (self.rx_export_btn, "download"), (self.edit_btn, "edit")):
            btn.setIcon(iconos.icon(name, t["text"], 16, disabled=t["text2"]))
        for btn, name in ((self.empty_open_btn, "folder"), (self.detect_btn, "scan")):
            btn.setIcon(iconos.icon(name, t["on_accent"], 16, disabled=t["text2"]))

    def dragEnterEvent(self, event):
        if any(u.toLocalFile().lower().endswith((".tif", ".tiff")) for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile().lower().endswith((".tif", ".tiff"))]
        if paths:
            event.acceptProposedAction()
            self.open_ortho_path(paths[0])

    @staticmethod
    def _scroll(widget):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # el panel se acomoda al ancho, solo scroll vertical
        area.setWidget(widget)
        return area

    def _build_footer(self):
        """Pie fijo del panel (REDISENO_UI.md 3.5): fuera del QScrollArea, para que "Aplicar ajustes" no
        se pierda al scrollear. apply_btn/apply_warn ya existen (se crean en _build_detection_panel,
        sección "3. Ajustes"); acá solo se ubican, su setEnabled/visibilidad no cambia."""
        footer = QWidget()
        footer.setObjectName("panelFooter")
        footer.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(footer)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)
        fl = QHBoxLayout()
        fl.setSpacing(12)
        fl.addWidget(self.apply_warn)
        fl.addStretch(1)
        self.apply_btn.setMinimumWidth(150)
        self.apply_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        fl.addWidget(self.apply_btn)
        outer.addLayout(fl)
        return footer

    def reset_session(self):
        """Vuelve al estado de recién abierta, sin reiniciar: saca el orto, el perímetro, la detección, la
        prescripción, las celdas editadas, la flecha de la pasada y las cachés de esos archivos. Conserva los ajustes
        (umbrales, dosis, monitor, tema) y los modelos ya cargados. No borra nada del disco. Lo que termine después
        en segundo plano se descarta (self._session, ver run)."""
        if self.progress.isVisible() or self.clip_progress.isVisible():
            QMessageBox.information(self, "Empezar de cero", "Esperá a que termine el proceso en curso "
                                                             "(detección, reproyección o recorte).")
            return
        if self.ortho_combo.currentData() and QMessageBox.question(
                self, "Empezar de cero",
                "Se descargan el ortomosaico, el perímetro, la detección y la prescripción.\n"
                "Lo que no se exportó se pierde. Los ajustes quedan como están.\n\n¿Empezar de cero?"
        ) != QMessageBox.Yes:
            return
        self._session += 1
        self._grid_redraw.stop()
        self.info = self.perim = self.lots = self.lot_auto = self.clipping = None
        self.det = self.final = self.polys = None
        self.rx_base = None
        self.lot_auto_job += 1
        self.rx_job += 1
        self.poly_busy = self.poly_pending = False
        self.utm, self.clips, self._bands, self.previews, self.footprints = {}, {}, {}, {}, {}
        self._previews_pending = set()
        self.green_cache.clear()
        self.ndvi_cache.clear()
        self.cell_edits.clear()
        self._edit_note = ""
        self._map_key = None
        self.rx_edits = ()
        self.pass_line, self.pass_picking = None, False
        self.detect_queued = self._sections_opened_for = None

        self.ortho_combo.blockSignals(True)
        self.ortho_combo.clear()
        self.ortho_combo.setCurrentIndex(-1)
        self.ortho_combo.blockSignals(False)
        for w in (self.ortho_combo, self.open_btn, self.perim_btn, self.weights_combo):
            w.setEnabled(True)
        for w in (self.info_row, self.ortho_msg, self.clip_progress, self.progress):
            w.hide()
        self.perim_lbl.setText("Sin perímetro: se usa todo el ortomosaico.")
        self.perim_clear.setEnabled(False)
        self.lots_combo.blockSignals(True)
        self.lots_combo.clear()
        self.lots_combo.blockSignals(False)
        self.lots_combo.setEnabled(True)
        self.lots_combo.hide()
        self.clip_btn.hide()
        self.clear_prescription()
        self._update_edit_label()
        self._update_heading_label()
        self.status.setText("")
        self.file_chip.hide()
        self.header_sep.hide()
        self._set_result_enabled(False)
        self.area_section.set_open(True)
        for s in (self.detect_section, self.settings_box, self.rx_box):
            s.set_open(False)
        self._show_placeholder("Elegí un ortomosaico para ver el mapa.")
        self.on_selection_changed()

    def _build_results_bar(self):
        """Barra de resultados (REDISENO_UI.md 3.6): hermana de self.view, no superpuesta al mapa. Cuatro tarjetas del
        mismo ancho (etapa 3, 2026-11-29). La leyenda y "Cajas del modelo" pasaron a la leyenda del mapa (mapa.js);
        self.status, a la línea de estado debajo del mapa (self.status_line)."""
        bar = QWidget()
        bar.setObjectName("resultsBar")
        bar.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)
        self.cards = {"total": Card("Superficie del lote"), "weed": Card("Con malezas", swatch=LAYER_COLORS["modelo"]),
                      "clean": Card("Sin malezas"), "pct": Card("A aplicar", accent=True)}
        for c in self.cards.values():
            row.addWidget(c, 1)

        self.status_line = QWidget()
        self.status_line.setObjectName("statusLine")
        self.status_line.setAttribute(Qt.WA_StyledBackground, True)
        self.status_line.setFixedHeight(30)
        sl = QHBoxLayout(self.status_line)
        sl.setContentsMargins(16, 0, 16, 0)
        sl.setSpacing(16)
        self.status = QLabel("")
        self.status.setObjectName("statusText")
        self.status_origin = QLabel("")
        self.status_origin.setObjectName("statusText")
        # la casilla vive en la leyenda del mapa (mapa.js, PageMap.boxes_toggled); esta se ve solo con el mapa de
        # respaldo (Leaflet), que no tiene esa leyenda
        self.c_boxes = QCheckBox("Cajas del modelo")
        self.c_boxes.toggled.connect(lambda *_: self.render_map())
        self.c_boxes.hide()
        sl.addWidget(self.status)
        sl.addStretch(1)
        sl.addWidget(self.c_boxes)
        sl.addWidget(self.status_origin)
        return bar

    def _build_detection_panel(self):
        panel = QWidget()
        lay = QVBoxLayout(panel)

        # Selector de modelo oculto a pedido del usuario (2026-11-16): por ahora se usa siempre el
        # predeterminado de config.yaml (predict.weights). self.weights_combo sigue existiendo (lo
        # sigue usando el resto de la app, p. ej. self.weights()) pero no se muestra; _load_lists()
        # lo deja en ese default. Si se vuelve a mostrar la pestaña Entrenamiento, mostrar esto también.
        box = QGroupBox("Modelo")
        bl = QVBoxLayout(box)
        self.weights_combo = QComboBox()
        bl.addWidget(self.weights_combo)
        self.weights_msg = label("", "error")
        self.weights_msg.hide()
        bl.addWidget(self.weights_msg)
        lay.addWidget(box)
        box.hide()

        self.area_section = box = Section(1, "Área de trabajo", open=True)
        bl = box.body_layout
        # El orto abierto se ve en la barra superior (file_chip) y se abre desde ahí o desde la pantalla de inicio
        # (etapa 3). ortho_combo sigue siendo la fuente de verdad del orto elegido, pero no se muestra.
        self.ortho_combo = QComboBox(panel)
        self.ortho_combo.hide()
        self.open_btn = QPushButton("Abrir ortomosaico")
        self.open_btn.setToolTip("Elegir un GeoTIFF de cualquier carpeta (no se copia)")
        # Una sola línea (REDISENO_UI.md 3.1): los valores ya incluyen su unidad/etiqueta
        # ("14151 x 9494 px", "5.0 cm/px"...), así que no hace falta repetir "Tamaño:", "Resolución:".
        # Oculta hasta que hay un orto listo (show_ortho): vacía era una fila de "— · — · — · —" (pedido 2026-11-17).
        self.info_row = QWidget()
        self.info_form = QHBoxLayout(self.info_row)
        self.info_form.setContentsMargins(0, 0, 0, 0)
        self.info_lbls = {k: QLabel("—") for k in ("Tamaño", "Resolución", "Bandas", "CRS")}
        for i, (k, w) in enumerate(self.info_lbls.items()):
            w.setObjectName("hint")
            w.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if i:
                self.info_form.addWidget(label("·", "hint"))
            self.info_form.addWidget(w)
        self.info_form.addStretch(1)
        self.info_row.hide()  # ya no se muestra: los datos del orto van en la barra superior (file_chip)
        self.ortho_msg = label("", "warn")
        self.ortho_msg.hide()
        bl.addWidget(self.ortho_msg)
        bl.addWidget(label("PERÍMETRO O RECORTE (OPCIONAL)", "groupTitle"))
        self.draw_btn = QPushButton("Dibujar recorte en el mapa")
        self.draw_btn.setToolTip("Marcá el borde con clicks y cerrá en el primer punto. También podés elegir el rectángulo "
                                 "en la barra del mapa. Un dibujo nuevo reemplaza al perímetro cargado.")
        self.draw_btn.setEnabled(False)
        bl.addWidget(self.draw_btn)
        row = QHBoxLayout()
        self.perim_btn = QPushButton("Cargar perímetro…")
        self.perim_btn.setToolTip("ZIP, SHP, GPKG, GeoJSON o KML con el contorno del lote. Con Recortar, el ortomosaico "
                                  "y los polígonos finales se ajustan a ese contorno.")
        self.perim_clear = QPushButton("Quitar")
        self.perim_clear.setEnabled(False)
        row.addWidget(self.perim_btn, 1)
        row.addWidget(self.perim_clear)
        bl.addLayout(row)
        self.perim_lbl = label("Sin perímetro: se usa todo el ortomosaico.", "hint")
        bl.addWidget(self.perim_lbl)
        self.lots_combo = QComboBox()  # visible solo si la capa tiene más de un lote
        self.lots_combo.hide()
        bl.addWidget(self.lots_combo)
        self.clip_btn = QPushButton("Recortar")
        self.clip_btn.hide()
        bl.addWidget(self.clip_btn)
        self.clip_progress = QProgressBar()
        self.clip_progress.hide()
        bl.addWidget(self.clip_progress)
        lay.addWidget(box)

        self.detect_section = box = Section(2, "Detección")
        bl = box.body_layout
        self.detect_btn = QPushButton("Detectar malezas")
        self.detect_btn.setObjectName("primary")
        self.detect_btn.setDefault(True)
        self.progress = QProgressBar()
        self.progress.hide()
        bl.addWidget(self.detect_btn)
        bl.addWidget(self.progress)
        lay.addWidget(box)

        pc = self.cfg["polygonize"]
        self.settings_box = box = Section(3, "Ajustes de polígonos")
        bl = box.body_layout

        mode_row = QWidget()
        mode_row.setObjectName("segGroup")
        mode_row.setAttribute(Qt.WA_StyledBackground, True)
        mode_lay = QHBoxLayout(mode_row)
        mode_lay.setContentsMargins(3, 3, 3, 3)
        mode_lay.setSpacing(0)
        self.btn_basico = QPushButton("Básico")
        self.btn_avanzado = QPushButton("Avanzado")
        self.btn_avanzado.setToolTip("Umbral de verde (ExG) y el recorte del borde: casi no se tocan.")
        for b in (self.btn_basico, self.btn_avanzado):
            b.setCheckable(True)
            b.setObjectName("segBtn")
            mode_lay.addWidget(b, 1)
        self.ajustes_modo_group = QButtonGroup(self)
        self.ajustes_modo_group.setExclusive(True)
        for b in (self.btn_basico, self.btn_avanzado):
            self.ajustes_modo_group.addButton(b)
        bl.addWidget(mode_row)
        self.adv_note = label("", "hint")
        self.adv_note.hide()
        bl.addWidget(self.adv_note)

        self.s_area = FloatSlider("Área mínima de mancha", 0.02, 1.0, 0.02, pc.get("green_min_area_m2", 0.1),
                                  "Piso general: manchas más chicas se ignoran, tengan o no detección.", unit="m²")
        bl.addWidget(self.s_area)

        self.s_conf = FloatSlider("Confianza mínima", 0.05, 0.95, 0.05, self.cfg["predict"]["conf"],
                                  "Filtra las detecciones en vivo sin volver a detectar.")
        self.s_peak = FloatSlider("Intensidad de verde mínima", 0, 100, 1, pc.get("green_min_peak", 25),
                                  "Verde del píxel más verde de la mancha (pico de 2G−R−B, escala 0–255). Descarta "
                                  "manchas tocadas por el modelo que no llegan a este valor. Puede ser bajo: el modelo "
                                  "ya confirma que hay una planta.")
        self.c_keep = QCheckBox("Conservar detecciones sin verde")
        self.c_keep.setToolTip("Detecciones sin ninguna mancha verde válida. En barbecho suelen ser falsos "
                               "positivos; activado, se poligonizan con GrabCut.")
        self.model_sec, slay = section("Detectadas por el modelo", LAYER_COLORS["modelo"])
        for w in (self.s_conf, self.s_peak, self.c_keep):
            slay.addWidget(w)
        bl.addWidget(self.model_sec)
        self.orphan_rule = rule()
        bl.addWidget(self.orphan_rule)

        self.c_orphans = QCheckBox()  # interruptor a la derecha del título del grupo
        self.c_orphans.setObjectName("switch")
        self.c_orphans.setAccessibleName("Incluir verde sin detección")
        self.c_orphans.setChecked(True)
        self.c_orphans.setToolTip("Manchas que el modelo no marcó: salen en naranja con origen 'exg' y confianza 0. "
                                  "Incluye cualquier verde (también bordes del lote). Desmarcado, no se agregan y "
                                  "los dos ajustes de abajo no hacen nada.")
        self.s_orphan_area = FloatSlider("Área mínima", 0.05, 5.0, 0.05, pc["green_orphan_min_m2"],
                                         "Más bajo = suma plantas chicas sueltas (y más ruido).", unit="m²")
        self.s_orphan_peak = FloatSlider("Intensidad de verde mínima", 0, 100, 1,
                                         pc.get("green_orphan_min_peak", 40),
                                         "Pico de 2G−R−B (escala 0–255). Sin el modelo que las confirme, las manchas de "
                                         "verde tenue suelen ser rastrojo. Más alto = menos manchas naranjas falsas (y se "
                                         "pierden plantas pálidas).")
        self.orphan_sec, slay = section("Verde sin detección", LAYER_COLORS["exg"], trailing=self.c_orphans)
        for w in (self.s_orphan_area, self.s_orphan_peak):
            slay.addWidget(w)
        bl.addWidget(self.orphan_sec)

        # orto multiespectral (multiespectral.py): manchas de NDVI, sin modelo. Reemplaza a las dos secciones de
        # arriba y al umbral ExG (_apply_kind); el área mínima y el borde se comparten.
        mc = self.cfg.get("multiespectral", {})
        self.s_ndvi = FloatSlider("Umbral de vegetación (NDVI)", 0.10, 0.80, 0.01, mc.get("ndvi_threshold", 0.30),
                                  "Píxeles con NDVI mayor cuentan como planta. Más bajo = toma plantas chicas o "
                                  "pálidas (y más suelo o rastrojo). Si el suelo del orto da NDVI alto, subirlo.")
        self.s_ndvi_peak = FloatSlider("NDVI mínimo de la mancha (pico)", 0.10, 0.90, 0.01,
                                       mc.get("ndvi_min_peak", 0.30),
                                       "Descarta manchas cuyo píxel más verde no llega a este valor. Subirlo saca "
                                       "manchas tenues, pero también pierde plantas chicas.")
        self.ndvi_sec, slay = section("Vegetación por NDVI", LAYER_COLORS["modelo"])
        for w in (self.s_ndvi, self.s_ndvi_peak):
            slay.addWidget(w)
        bl.addWidget(self.ndvi_sec)
        self.ndvi_sec.hide()

        self.s_exg = FloatSlider("Umbral de verde (ExG)", 0.0, 0.2, 0.01, pc["exg_threshold"],
                                 "Más bajo = toma verdes más pálidos (y más rastrojo). Más alto = solo verde intenso.")
        self.s_border = FloatSlider("Excluir franja del borde del orto", 0.0, 20.0, 0.5,
                                    pc.get("border_exclude_m", 0.0),
                                    "Recorta los polígonos a esta distancia del borde del orto: alambrado, banquina y "
                                    "cultivo vecino son verde real pero no maleza del lote. 0 = sin recorte.", unit="m")
        self._adv_defaults = {self.s_exg: pc["exg_threshold"], self.s_border: pc.get("border_exclude_m", 0.0)}
        self.adv_block = QWidget()
        adv_lay = QVBoxLayout(self.adv_block)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        adv_lay.setSpacing(10)
        adv_lay.addWidget(self.s_exg)
        adv_lay.addWidget(self.s_border)
        bl.addWidget(self.adv_block)

        modo_guardado = QSettings().value("ajustes_modo", "basico")
        (self.btn_avanzado if modo_guardado == "avanzado" else self.btn_basico).setChecked(True)
        self.adv_block.setVisible(modo_guardado == "avanzado")
        self.btn_avanzado.toggled.connect(self._set_ajustes_modo)
        for s in (self.s_exg, self.s_border):
            s.valueChanged.connect(self._update_advanced_note)
        self._update_advanced_note()

        # Los sliders no recalculan solos: se ajustan todos y se aplica con el botón. apply_btn/apply_warn
        # se crean acá pero viven en el pie fijo del panel (REDISENO_UI.md 3.5, _build_footer), no en esta
        # sección: así no se pierden de vista al scrollear. (Se crean ahora, no en _build_footer, porque
        # _set_result_enabled(False) más abajo ya los necesita.)
        self.apply_btn = QPushButton("Aplicar ajustes")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.setMinimumHeight(34)
        self.apply_btn.setEnabled(False)
        self.apply_warn = label("● Cambios sin aplicar", "warn")
        self.apply_warn.hide()
        lay.addWidget(box)

        rc = self.cfg.get("prescripcion", {})
        self.rx_box = box = Section(4, "Prescripción")
        bl = box.body_layout
        bl.addWidget(label("ZONAS DE APLICACIÓN", "groupTitle"))
        self.s_buffer = FloatSlider("Margen alrededor de la maleza", 0.0, 20.0, 0.5, rc.get("buffer_m", 1.0),
                                    "Buffer: agranda cada polígono el doble de este valor, une los que se tocan y reduce "
                                    "este valor. Queda un margen de esta medida alrededor de la maleza.", unit="m")
        bl.addWidget(self.s_buffer)
        self.c_grid = QCheckBox()
        self.c_grid.setObjectName("switch")
        self.c_grid.setAccessibleName("Usar grilla cuadrada")
        self.c_grid.setToolTip("La maleza se pasa a bloques cuadrados alineados al norte (o a la pasada): toda celda que "
                               "toca maleza se aplica entera, así que aumenta la superficie aplicada.")
        bl.addWidget(self._switch_row("Grilla de celdas", "Toda celda que toca maleza se aplica entera", self.c_grid))
        self.s_grid = FloatSlider("Tamaño de celda", 1.0, 20.0, 1.0, rc.get("grilla_m", 5.0),
                                  "Lado de cada bloque de la grilla. Se aplica después del buffer.", unit="m")
        bl.addWidget(self.s_grid)
        self.heading_btn = QPushButton("Marcar dirección de la pasada (A → B)")
        self.heading_btn.setToolTip("Click en el punto A y después en el B, hacia donde avanza la máquina. Las columnas de "
                                    "la grilla quedan paralelas a la flecha. Esc cancela.")
        bl.addWidget(self.heading_btn)
        self.heading_lbl = label("", "hint")
        bl.addWidget(self.heading_lbl)
        bl.addWidget(rule())

        dose_head = QHBoxLayout()
        dose_head.addWidget(label("DOSIS", "groupTitle"), 1)
        self.rx_unit = QComboBox()
        self.rx_unit.addItems(list(UNITS))
        self.rx_unit.setCurrentText(rc.get("unidad", "L/ha"))
        self.rx_unit.setToolTip("Unidad de la dosis")
        dose_head.addWidget(self.rx_unit)
        bl.addLayout(dose_head)
        doses = QGridLayout()
        doses.setHorizontalSpacing(10)
        doses.setVerticalSpacing(8)
        doses.setColumnStretch(0, 1)
        self.c_bg = QCheckBox("Fondo (resto del lote)")
        self.c_bg.setToolTip("Marcado: el resto del lote (perímetro cargado o, si no hay, el área del orto) lleva su "
                             "propia dosis. Sin marcar: el archivo lleva solo la zona de maleza. Los perfiles que se "
                             "cargan como límite nunca llevan fondo.")
        weed_name = QWidget()
        wl = QHBoxLayout(weed_name)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(8)
        sw = QLabel()
        sw.setFixedSize(10, 10)
        sw.setStyleSheet(f"background: {LAYER_COLORS['rx']}; border-radius: 3px;")
        wl.addWidget(sw)
        wl.addWidget(QLabel("Con maleza"), 1)
        self.rx_spins, ha_lbls = {}, []
        for i, (zona, name_w, val) in enumerate([("maleza", weed_name, rc.get("rx_maleza", 100.0)),
                                                  ("fondo", self.c_bg, rc.get("rx_fondo", 0.0))]):
            spin = QDoubleSpinBox()
            spin.setRange(0, 100000)
            spin.setDecimals(2)
            spin.setValue(val)
            spin.setFixedWidth(104)
            spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            spin.setAccessibleName(f"Dosis {'con maleza' if zona == 'maleza' else 'de fondo'}")
            ha = label("—", "hint")
            ha.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            ha.setMinimumWidth(64)
            doses.addWidget(name_w, i, 0)
            doses.addWidget(spin, i, 1)
            doses.addWidget(ha, i, 2)
            self.rx_spins[zona] = spin
            ha_lbls.append(ha)
        self.rx_table = _DoseTable(ha_lbls)
        bl.addLayout(doses)
        bl.addWidget(rule())

        bl.addWidget(label("MONITOR DE LA PULVERIZADORA", "groupTitle"))
        self.rx_monitor = QComboBox()
        self.rx_monitor.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for key, monitor in PROFILES.items():
            self.rx_monitor.addItem(monitor.label, key)
            if monitor.format is None:  # se ve en la lista, pero la app no puede generar su archivo
                item = self.rx_monitor.model().item(self.rx_monitor.count() - 1)
                item.setEnabled(False)
                item.setToolTip(monitor.note)
        self.rx_monitor.setCurrentIndex(self.rx_monitor.findData(rc.get("monitor", DEFAULT_MONITOR)))
        bl.addWidget(self.rx_monitor)
        info_box = QFrame()
        info_box.setObjectName("infoBox")
        info_box.setAttribute(Qt.WA_StyledBackground, True)
        il = QHBoxLayout(info_box)
        il.setContentsMargins(10, 8, 10, 8)
        il.setSpacing(8)
        self.monitor_info_icon = QLabel()
        self.monitor_info_icon.setFixedSize(16, 16)
        il.addWidget(self.monitor_info_icon, 0, Qt.AlignTop)
        self.rx_monitor_note = label("", "hint")
        il.addWidget(self.rx_monitor_note, 1)
        bl.addWidget(info_box)
        self.c_machine = QCheckBox()
        self.c_machine.setObjectName("switch")
        self.c_machine.setAccessibleName("Agrandar manchones chicos según la máquina")
        self.c_machine.setToolTip("Sin marcar, los manchones quedan como están.")
        bl.addWidget(self._switch_row("Agrandar manchones chicos", "Según el ancho de sección, la velocidad y el retardo",
                                      self.c_machine))
        self.s_section = FloatSlider("Ancho de sección", 0.0, 40.0, 0.5, rc.get("ancho_seccion_m", 0.0),
                                     "Junto con la velocidad y el retardo define el manchón mínimo que la máquina "
                                     "alcanza a cortar. En 0 no se agranda nada.", unit="m")
        self.s_speed = FloatSlider("Velocidad de trabajo", 5.0, 40.0, 1.0, rc.get("velocidad_kmh", 20.0), unit="km/h")
        self.s_delay = FloatSlider("Retardo de válvulas", 0.0, 5.0, 0.1, rc.get("retardo_s", 2.0),
                                   "Tiempo entre la orden de la sección y el cambio real de la aplicación.", unit="s")
        # se ven solo con el interruptor prendido (antes se veían siempre, deshabilitados); ocultos conservan el valor
        self.machine_box = QWidget()
        ml = QVBoxLayout(self.machine_box)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(10)
        for w in (self.s_section, self.s_speed, self.s_delay):
            ml.addWidget(w)
        self.rx_patch_note = label("", "hint")
        ml.addWidget(self.rx_patch_note)
        self.machine_box.setVisible(False)
        self.c_machine.toggled.connect(self.machine_box.setVisible)
        bl.addWidget(self.machine_box)
        bl.addWidget(rule())

        row = QHBoxLayout()
        row.setSpacing(10)
        self.rx_btn = QPushButton("Generar prescripción")
        self.rx_btn.setObjectName("primary")
        self.rx_btn.setMinimumHeight(36)
        self.rx_export_btn = QPushButton("Exportar…")
        self.rx_export_btn.setMinimumHeight(36)
        self.rx_export_btn.setEnabled(False)
        self.rx_export_btn.setToolTip("Aplica las celdas editadas en el mapa (si hay) y guarda la prescripción "
                                      "para el monitor elegido.")
        row.addWidget(self.rx_btn, 3)
        row.addWidget(self.rx_export_btn, 2)
        bl.addLayout(row)
        self.rx_status = label("", "hint")
        bl.addWidget(self.rx_status)
        # edición a mano de celdas de la grilla sobre la prescripción generada (pedido del usuario, 2026-11-17)
        row = QHBoxLayout()
        self.edit_btn = QPushButton("Editar celdas en el mapa")
        self.edit_btn.setCheckable(True)
        self.edit_btn.setEnabled(False)
        self.edit_btn.setToolTip("Muestra la grilla en el mapa: cada click en una celda la agrega a la zona de maleza o "
                                 "la saca. La grilla es la de la prescripción (tamaño de celda y dirección de la "
                                 "pasada), aunque no esté marcada \"Usar grilla cuadrada\".")
        self.edit_clear_btn = QPushButton("Borrar ediciones")
        self.edit_clear_btn.setEnabled(False)
        row.addWidget(self.edit_btn, 1)
        row.addWidget(self.edit_clear_btn)
        bl.addLayout(row)
        self.edit_lbl = label("", "hint")
        self.edit_lbl.hide()
        bl.addWidget(self.edit_lbl)
        self.edit_btn.toggled.connect(self._edit_mode_toggled)
        self.edit_clear_btn.clicked.connect(self.clear_cell_edits)
        lay.addWidget(box)
        lay.addStretch(1)
        # self.cards/self.status/self.c_boxes ya no viven acá: "5. Resultado" lo reemplaza la barra de
        # resultados sobre el mapa (REDISENO_UI.md 3.6, _build_results_bar, armada en __init__).

        self.weights_combo.currentIndexChanged.connect(self.on_selection_changed)
        self.ortho_combo.currentIndexChanged.connect(self.on_selection_changed)
        self.open_btn.clicked.connect(self.open_ortho)
        self.perim_btn.clicked.connect(self.load_perimeter)
        self.draw_btn.clicked.connect(self.start_drawing)
        self.perim_clear.clicked.connect(self.clear_perimeter)
        self.lots_combo.currentIndexChanged.connect(self.on_lot_changed)
        self.clip_btn.clicked.connect(self.apply_clip)
        self.detect_btn.clicked.connect(self.detect)
        for s in (self.s_conf, self.s_exg, self.s_orphan_area, self.s_orphan_peak, self.s_peak, self.s_area,
                  self.s_border, self.s_ndvi, self.s_ndvi_peak):
            s.valueChanged.connect(self._settings_changed)
        for c in (self.c_orphans, self.c_keep):
            c.toggled.connect(self._settings_changed)
        self.apply_btn.clicked.connect(self.apply_settings)
        self.c_orphans.toggled.connect(self.s_orphan_area.setEnabled)
        self.c_orphans.toggled.connect(self.s_orphan_peak.setEnabled)
        for s in (self.s_buffer, self.s_section, self.s_speed, self.s_delay):
            s.valueChanged.connect(self._rx_changed)
        for s in (self.s_section, self.s_speed, self.s_delay):
            s.valueChanged.connect(self._update_patch_note)
            s.setEnabled(False)
            self.c_machine.toggled.connect(s.setEnabled)
        for w in (self.s_grid, self.heading_btn, self.heading_lbl):
            w.setEnabled(False)
            self.c_grid.toggled.connect(w.setEnabled)
        self.s_grid.valueChanged.connect(self._rx_changed)
        self.s_grid.valueChanged.connect(lambda *_: self.edit_btn.isChecked() and self._grid_redraw.start())
        self.heading_btn.clicked.connect(self.start_pass)
        self.c_grid.toggled.connect(self._grid_toggled)
        self._update_heading_label()
        self.c_grid.toggled.connect(self._rx_changed)
        self.c_machine.toggled.connect(self._update_patch_note)
        self.c_machine.toggled.connect(self._rx_changed)
        self.rx_monitor.currentIndexChanged.connect(self._monitor_changed)
        self._update_monitor_note()
        self._update_patch_note()
        for spin in self.rx_spins.values():
            spin.valueChanged.connect(self._rx_changed)
        self.c_bg.toggled.connect(self._rx_changed)
        self.c_bg.toggled.connect(self.rx_spins["fondo"].setEnabled)
        self.rx_spins["fondo"].setEnabled(self.c_bg.isChecked())
        self.rx_unit.currentIndexChanged.connect(self._rx_changed)
        self.rx_btn.clicked.connect(self.make_prescription)
        self.rx_export_btn.clicked.connect(self.export_prescription)
        self._set_result_enabled(False)
        return panel

    def _load_lists(self):
        runs_dir = self.cfg["paths"]["runs_dir"]
        weights = available_weights(self.cfg)
        for w in weights:
            self.weights_combo.addItem(os.path.relpath(w, runs_dir), w)
        if not weights:
            self.weights_msg.setText(f"No encontré modelos en {runs_dir}. Copiá tu best.pt a "
                                     "runs/<nombre>/weights/best.pt o esperá a que el entrenamiento guarde el primero.")
            self.weights_msg.show()
        self.on_selection_changed()

    def _set_result_enabled(self, on):
        self.settings_box.setEnabled(on)
        self.rx_box.setEnabled(on)
        self.results_bar.setEnabled(on)
        if not on:
            for c in self.cards.values():
                c.set("—")
            self.cards["weed"].set_label("Con malezas")
            self.status.setText("")
            self.status_origin.setText("")
        self._refresh_sections()

    def _refresh_sections(self):
        """Estado de los 4 pasos: tilde, una línea de resumen (etapa 3, 2026-11-29) y el badge solo para lo que pide
        atención ("Sin aplicar") o confirma un resultado ("Generada"). Salen de las mismas condiciones que dibujan
        perim_lbl, detect_btn, apply_btn y rx_status. El texto cambia, no solo el color."""
        if not self.lots:
            area = "Perímetro o recorte (opcional)"  # sin perímetro no hay badge (pedido del usuario, 2026-11-17)
        elif self.lots["manual"]:
            area = "Recorte dibujado"
        else:
            n = len(self.lots["gdf"])
            area = f"Perímetro: {n} lote{'s' if n != 1 else ''}"
        self.area_section.set_summary(area)
        self.area_section.set_badge("")
        self.area_section.set_done(bool(self.ortho()))

        detecting = self.progress.isVisible()
        if detecting:
            det = "Detectando…"
        elif self.detect_queued:
            det = "En espera: el orto se está preparando"  # se tocó Detectar y el orto todavía se prepara
        elif self.det and self.det.get("ms"):
            det = "NDVI, sin modelo"
        elif self.det:
            # runs/<modelo>/weights/best.pt -> "<modelo>"
            model = Path(self.det["weights"]).parent.parent.name if self.det["weights"] else ""
            det = f"{len(self.det['raw'])} detecciones" + (f" · modelo {model}" if model else "")
        else:
            det = "Modelo y verde (ExG)"
        self.detect_section.set_summary(det)
        self.detect_section.set_badge("")
        self.detect_section.set_done(bool(self.det) and not detecting)

        if self.det is None:  # nada que aplicar todavía: ni "sin aplicar" ni "aplicado" es correcto
            self.settings_box.set_summary("Confianza, verde y áreas mínimas")
            self.settings_box.set_badge("")
            self.settings_box.set_done(False)
            self.apply_warn.setVisible(False)
        else:
            sin_aplicar = self.apply_btn.isEnabled()
            self.settings_box.set_summary(f"{len(self.polys)} polígonos" if self.polys is not None
                                          else "Calculando polígonos…")
            self.settings_box.set_badge("Sin aplicar" if sin_aplicar else "", warn=sin_aplicar)
            self.settings_box.set_done(not sin_aplicar)
            self.apply_warn.setVisible(sin_aplicar)  # pie fijo (REDISENO_UI.md 3.5)

        if self.rx is not None:
            self.rx_box.set_summary(f"{len(self.rx)} zonas")
        else:
            self.rx_box.set_summary("Zonas, dosis y archivo para el monitor")
        self.rx_box.set_badge("Generada" if self.rx is not None else "")
        self.rx_box.set_done(self.rx is not None)

    # ---------- utilidades ----------

    def weights(self):
        return self.weights_combo.currentData()

    def base_ortho(self):
        """Orto elegido, ya en metros: su copia en UTM si venía en grados (None mientras se reproyecta)."""
        selected = self.ortho_combo.currentData()
        return self.utm.get(selected, selected)

    def ortho(self):
        """Orto con el que se trabaja: el recortado al lote si hay perímetro (None mientras se recorta)."""
        base = self.base_ortho()
        if not base or not self.perim:
            return base
        return self.clips.get((base, self.perim["recorte"]))

    def perimeter_geom(self, path):
        """Perímetro en el CRS del orto, o None sin perímetro."""
        if not self.perim:
            return None
        with rasterio.open(path) as src:
            return perimeter_in(self.perim["gdf"], src.crs)

    def run(self, fn, on_done, on_progress=None, on_fail=None):
        task = Task(fn)
        self._tasks.add(task)  # sin referencia, Python lo libera antes de que emita
        session = self._session  # si se tocó "Empezar de cero" mientras corría, el resultado se descarta

        def finish(*_):
            self._tasks.discard(task)

        def done(res):
            if session == self._session:
                on_done(res)

        def fail(tb):
            print(tb, file=sys.stderr)
            if session != self._session:
                return
            if on_fail:
                on_fail()
            QMessageBox.critical(self, "Error", tb.strip().splitlines()[-1] + "\n\n" + tb)

        task.done.connect(done)
        task.failed.connect(fail)
        task.done.connect(finish)
        task.failed.connect(finish)
        if on_progress:
            task.progress.connect(lambda *a: on_progress(*a) if session == self._session else None)
        task.start()

    # ---------- 1. ortomosaico ----------

    def open_ortho(self):
        start = os.path.join(self.cfg["root"], "data", "orthos")
        path, _ = QFileDialog.getOpenFileName(self, "Abrir ortomosaico", start, "GeoTIFF (*.tif *.tiff)")
        if path:
            self.open_ortho_path(path)

    def open_ortho_path(self, path):
        """Abre un orto (diálogo, recientes o arrastrado a la ventana). Mientras se reproyecta otro no se puede."""
        if not self.open_btn.isEnabled():
            QMessageBox.information(self, "Abrir ortomosaico", "Esperá a que termine de prepararse el ortomosaico actual.")
            return
        path = os.path.normpath(path)
        if not os.path.exists(path):
            QMessageBox.warning(self, "Abrir ortomosaico", f"No encuentro el archivo:\n{path}")
            self._refresh_recent()
            return
        idx = self.ortho_combo.findData(path)
        if idx < 0:
            self.ortho_combo.addItem(os.path.basename(path), path)
            idx = self.ortho_combo.count() - 1
        self.ortho_combo.setCurrentIndex(idx)

    def prepare_ortho(self, selected):
        """Primera vez que se elige un orto: si está en grados (las áreas en m² no servirían), lo reproyecta a UTM."""
        info = ortho_info(selected)
        if not info["geografico"] or info["bandas"] < 3:
            self.utm[selected] = selected
            return
        self.utm[selected] = None
        out = utm_path(selected, self.cfg["paths"]["outputs_dir"])
        for w in (self.ortho_combo, self.open_btn):
            w.setEnabled(False)
        self.info_row.hide()
        self.ortho_msg.hide()
        self.clip_progress.setValue(0)
        self.clip_progress.setFormat("Reproyectando el ortomosaico a UTM… %p%")
        self.clip_progress.show()
        # el mapa no espera: la vista previa sale del original en grados (_request_preview)

        def job(emit):
            if not is_fresh(out, selected):
                reproject_to_utm(selected, out, progress=emit)
            return out

        def progress(d, t):
            self.clip_progress.setMaximum(t)
            self.clip_progress.setValue(d)

        def end(path):  # si falla se sigue con el original y queda el aviso de que está en grados
            self.utm[selected] = path
            self.clip_progress.hide()
            for w in (self.ortho_combo, self.open_btn):
                w.setEnabled(True)
            self.on_selection_changed()

        self.run(job, end, on_progress=progress, on_fail=lambda: end(selected))

    # ---------- perímetro del lote ----------

    def load_perimeter(self):
        current = self.lots
        start = os.path.dirname(current["path"]) if current and not current["manual"] else os.path.join(self.cfg["root"],
                                                                                                         "data")
        path, _ = QFileDialog.getOpenFileName(self, "Cargar perímetro del lote", start, PERIMETER_FILTER)
        if not path:
            return
        path = os.path.normpath(path)
        try:
            lots = read_lots(path)
        except Exception as e:  # archivo sin polígonos, sin CRS, formato no soportado
            QMessageBox.warning(self, "Perímetro del lote", f"No pude leer el perímetro:\n{e}")
            return
        self._set_lots(path, lots)

    def start_drawing(self):
        """Activa la herramienta de polígono de la barra del mapa, que trae Terminar, Cancelar y Borrar último punto."""
        self.view.page().runJavaScript("window.maleza && window.maleza.startDraw('polygon');")

    def on_drawn(self, geometry):
        """Polígono terminado en el mapa: pasa a ser la capa de lotes y se aplica con Recortar, como un perímetro."""
        if not self.ortho_combo.currentData() or not self.lots_combo.isEnabled():  # recorte o detección en curso
            self.perim_lbl.setText("Esperá a que termine el proceso en curso y volvé a dibujar el recorte.")
            self.render_map()
            return
        try:
            path, lots = drawn_lot(json.loads(geometry))
        except ValueError as e:
            QMessageBox.warning(self, "Recorte manual", str(e))
            self.render_map()
            return
        self._set_lots(path, lots, manual=True)

    def _set_lots(self, path, lots, manual=False):
        self.perim, self.lots, self.lot_auto = None, {"path": path, "gdf": lots, "manual": manual}, None
        self.lot_auto_job += 1
        self.perim_clear.setEnabled(True)
        self.lots_combo.blockSignals(True)
        self.lots_combo.clear()
        self.lots_combo.addItem("Todo el ortomosaico (sin recortar)")
        for nombre, ha in zip(lots["nombre"], lots["ha"]):
            self.lots_combo.addItem(f"{nombre} · {ha:,.1f} ha")
        if manual:  # el dibujado es el lote: no hace falta buscarlo en el orto (on_selection_changed no lo busca)
            self.lots_combo.setCurrentIndex(1)
        self.lots_combo.blockSignals(False)
        self.lots_combo.setVisible(len(lots) > 1)
        self.clip_btn.show()
        self.perim_lbl.setText(self._lots_status("Tocá Recortar para aplicarlo." if manual else ""))
        self.on_selection_changed()
        self.render_map()

    def clear_perimeter(self):
        self.perim = self.lots = self.lot_auto = None
        self.lot_auto_job += 1
        self.perim_lbl.setText("Sin perímetro: se usa todo el ortomosaico.")
        self.perim_clear.setEnabled(False)
        self.lots_combo.hide()
        self.clip_btn.hide()
        self.on_selection_changed()
        self.render_map()

    def _lots_status(self, detail=""):
        manual = self.lots["manual"]
        lots, name = self.lots["gdf"], DRAWN_LABEL if manual else os.path.basename(self.lots["path"])
        head = f"{name} · {lots['ha'].iloc[0]:,.1f} ha" if len(lots) == 1 else f"{name}: {len(lots)} lotes"
        if self.perim:
            detail = "Aplicado." if manual else f"Recortado a {self.perim['gdf']['nombre'].iloc[0]}."
        return f"{head}. {detail}".strip()

    def _set_lot_index(self, index):
        self.lots_combo.blockSignals(True)
        self.lots_combo.setCurrentIndex(index)
        self.lots_combo.blockSignals(False)

    def _detect_lot(self, base):
        """Preselecciona el lote que cubre el orto, sin recortar: eso queda para el botón."""
        self.lot_auto = (base, self.lots["path"])
        self.perim = None
        self._set_lot_index(0)
        self.lot_auto_job += 1
        job_id = self.lot_auto_job
        lots = self.lots["gdf"]
        self.perim_lbl.setText(self._lots_status("Buscando el lote del ortomosaico…"))

        def job(_):
            if base not in self.footprints:
                self.footprints[base] = ortho_footprint(base)
            with rasterio.open(base) as src:
                return best_lot(lots, self.footprints[base], src.crs)

        def done(found):
            if job_id != self.lot_auto_job:  # el usuario eligió otro o cambió la capa mientras se buscaba
                return
            if found is None:
                self.perim_lbl.setText(self._lots_status("Ningún lote cae dentro del ortomosaico."))
            else:
                i, share = found
                self._set_lot_index(i + 1)
                which = f"Detectado: {lots['nombre'].iloc[i]}, cubierto" if len(lots) > 1 else "Cubierto"
                self.perim_lbl.setText(self._lots_status(f"{which} en un {share:.0%}. Tocá Recortar para aplicarlo."))
            self._update_clip_btn()
            self.render_map()

        self.run(job, done, on_fail=lambda: self.perim_lbl.setText(self._lots_status()))

    def _use_lot(self, path, lots, i):
        gdf = lot_perimeter(path, lots, i)
        if self.lots["manual"]:  # el nombre también titula la exportación; el id queda solo en "recorte"
            gdf["nombre"] = DRAWN_LABEL
        # "for": orto elegido al aplicarlo (si se aplicó durante la reproyección, al terminar no se vuelve a buscar el lote)
        self.perim = {"path": path, "gdf": gdf, "recorte": gdf["recorte"].iloc[0], "i": i,
                      "for": self.ortho_combo.currentData()}

    def selected_lot(self):
        """Posición en la capa del lote elegido; -1 con 'Todo el ortomosaico'."""
        return self.lots_combo.currentIndex() - 1

    def on_lot_changed(self, *_):
        self.lot_auto_job += 1
        self.perim_lbl.setText(self._lots_status())
        self._update_clip_btn()
        self.render_map()

    def _update_clip_btn(self):
        """Recortar se habilita solo si lo elegido difiere de lo que ya está aplicado."""
        selected, applied = self.selected_lot(), self.perim["i"] if self.perim else -1
        # alcanza con el orto elegido, aunque se esté reproyectando: el recorte se ve enseguida en la vista previa y
        # el de resolución completa arranca solo cuando termina la copia en UTM
        chosen = bool(self.ortho_combo.currentData())
        self.draw_btn.setEnabled(chosen and self.lots_combo.isEnabled())
        self.clip_btn.setText("Volver al ortomosaico completo" if selected < 0 and self.perim else "Recortar")
        self.clip_btn.setEnabled(bool(self.lots) and chosen and self.lots_combo.isEnabled() and selected != applied)

    def apply_clip(self):
        self.perim = None
        if self.selected_lot() >= 0:
            self._use_lot(self.lots["path"], self.lots["gdf"], self.selected_lot())
        self.perim_lbl.setText(self._lots_status())
        self.on_selection_changed()
        self.render_map()

    def _drop_clip(self):
        """El recorte no se pudo hacer: vuelve al orto completo y se puede elegir otro lote."""
        self.perim = None
        self.perim_lbl.setText(self._lots_status())
        self.on_selection_changed()
        self.render_map()

    def start_clip(self, base):
        key = (base, self.perim["recorte"])
        if self.clipping == key:
            return
        self.clipping = key
        out = clipped_path(base, key[1], self.cfg["paths"]["outputs_dir"])
        gdf, perim_path = self.perim["gdf"], self.perim["path"]
        self.perim_btn.setEnabled(False)
        self.lots_combo.setEnabled(False)
        self.clip_btn.setEnabled(False)
        self.clip_progress.setValue(0)
        self.clip_progress.setFormat("Recortando el ortomosaico al lote… %p%")
        self.clip_progress.show()

        def job(emit):
            try:
                if not is_fresh(out, base, perim_path):
                    clip_ortho(base, gdf, out, progress=emit)
            except ValueError as e:  # lote fuera del orto o sin datos: no es una falla, se avisa
                return None, str(e)
            return out, None

        def progress(d, t):
            self.clip_progress.setMaximum(t)
            self.clip_progress.setValue(d)

        def end():
            self.clipping = None
            self.clip_progress.hide()
            self.perim_btn.setEnabled(True)
            self.lots_combo.setEnabled(True)

        def done(res):
            out, problem = res
            end()
            if problem:
                self._drop_clip()
                QMessageBox.warning(self, "Perímetro del lote", f"{gdf['nombre'].iloc[0]} {problem}")
                return
            self.clips[key] = out
            self.on_selection_changed()
            self.render_map()  # el zoom cercano (teselas) pasa del orto entero al recortado

        def fail():
            end()
            self._drop_clip()

        self.run(job, done, on_progress=progress, on_fail=fail)

    def on_selection_changed(self, *_):
        selected = self.ortho_combo.currentData()
        self.right_stack.setCurrentIndex(1 if selected else 0)  # sin orto: pantalla de inicio
        if selected and selected != self._sections_opened_for:  # orto nuevo: abrir 1 y 2 (REDISENO_UI.md 3.2)
            self._sections_opened_for = selected
            self.area_section.set_open(True)
            self.detect_section.set_open(True)
        if selected and selected not in self.utm:
            self.prepare_ortho(selected)
        self._request_preview()  # el mapa no espera a la copia en UTM ni al recorte a resolución completa
        base = self.base_ortho()
        if base and self.lots and self.lot_auto != (base, self.lots["path"]):
            if self.lots["manual"] or (self.perim and self.perim["for"] == selected):
                # dibujado, o recorte ya aplicado mientras se reproyectaba: buscar el lote lo pisaría
                self.lot_auto = (base, self.lots["path"])
            else:
                self._detect_lot(base)
        if base and self.perim and (base, self.perim["recorte"]) not in self.clips:
            self.start_clip(base)
        self._update_clip_btn()
        if selected:
            self._apply_kind()
        path = self.ortho()
        if self.det and (self.det["ortho"] != path or self.det["weights"] != self.weights()):
            self.det = self.final = self.polys = None
            self.cell_edits.clear()  # eran de esos resultados
            self._edit_note = ""
            self._update_edit_label()
            self.clear_prescription()  # era de los resultados anteriores: no debe quedar dibujada en el mapa
            self._set_result_enabled(False)
            self.render_map()
        if self.detect_queued is not None and self.detect_queued != self._preview_key():
            self.detect_queued = None  # se pidió para otro orto u otro recorte
        self.detect_btn.setText("Volver a detectar" if self.det else "Detectar malezas")
        if not path:  # el orto a resolución completa se está preparando (copia en UTM o recorte)
            if self.detect_queued:
                self.detect_btn.setText("Detecta al terminar de prepararse el orto…")
            self.detect_btn.setEnabled(bool(selected) and not self.detect_queued and self._can_detect(selected))
            self._refresh_sections()
            return
        if self.info is None or self.info["path"] != path:
            self.show_ortho(path)
        self.detect_btn.setEnabled(self._can_detect(selected))
        self._refresh_sections()
        if self.detect_queued and self.detect_btn.isEnabled():  # "Detectar" se tocó antes: ahora sí
            self.detect_queued = None
            self.detect()

    def _selected_info(self, selected):
        """ortho_info del archivo elegido (el procesado puede no estar todavía)."""
        if selected not in self._bands:
            self._bands[selected] = ortho_info(selected)
        return self._bands[selected]

    def is_ms(self):
        """El orto elegido es multiespectral: se detecta por NDVI, sin modelo."""
        selected = self.ortho_combo.currentData()
        return bool(selected) and self._selected_info(selected)["multiespectral"]

    def _can_detect(self, selected):
        """Multiespectral (NDVI, no necesita modelo), o RGB (3+ bandas) con modelo."""
        info = self._selected_info(selected)
        return info["multiespectral"] or (bool(self.weights()) and info["bandas"] >= 3)

    def _apply_kind(self):
        """Ajustes que se ven según el orto: multiespectral -> NDVI; RGB -> modelo y verde (ExG), como siempre."""
        ms = self.is_ms()
        for w in (self.model_sec, self.orphan_sec, self.s_exg):
            w.setVisible(not ms)
        self.ndvi_sec.setVisible(ms)

    def show_ortho(self, path):
        """Datos y avisos del orto ya listo para procesar (la copia en UTM o el recorte). Las secciones 1 y 2 las
        abre on_selection_changed al elegir el orto, sin esperar a esto."""
        info = ortho_info(path)
        self.info = dict(info, path=path)
        res = f"{info['res'][0] * 100:.1f} cm/px" if not info["geografico"] else f"{info['res'][0]:.2e}°"
        for k, v in {"Tamaño": f"{info['ancho']} x {info['alto']} px", "Resolución": res,
                     "Bandas": f"{info['bandas']} ({info['dtype']})", "CRS": info["crs"]}.items():
            self.info_lbls[k].setText(v)
        selected = self.ortho_combo.currentData()
        name = os.path.basename(selected or path)
        meta = f"{res} · {info['ancho']} × {info['alto']} px · {info['crs']}"
        self.chip_name.setText(name if len(name) <= 48 else name[:45] + "…")
        self.chip_meta.setText(meta)
        self.file_chip.setToolTip(f"{selected or path}\nBandas: {info['bandas']} ({info['dtype']})")
        self.file_chip.show()
        self.header_sep.show()
        if selected:
            self._add_recent(selected, f"{res} · {info['ancho']} × {info['alto']} px")

        train_res = self.cfg["predict"].get("train_resolution_m")
        msg, kind = "", "warn"
        if info["multiespectral"]:
            msg, kind = (f"Multiespectral ({', '.join(info['nombres'])}): se detecta por NDVI, sin modelo. Toda "
                         "vegetación cuenta como maleza (barbecho). En el mapa se ve en falso color: la vegetación "
                         "sale roja."), "hint"
        elif info["bandas"] < 3:
            msg, kind = "Se necesita un ortomosaico RGB (3+ bandas).", "error"
        elif info["geografico"]:
            msg = ("El CRS es geográfico (grados): las áreas en m² no van a ser correctas. "
                   "Reproyectá a UTM (ej. EPSG:32720) antes.")
        elif not info["multiespectral"] and train_res and abs(info["res"][0] - train_res) / train_res > 0.3:
            msg = (f"La resolución ({info['res'][0] * 100:.1f} cm/px) difiere bastante de la de entrenamiento "
                   f"({train_res * 100:.1f} cm/px): las plantas se ven de otro tamaño y la detección puede empeorar. "
                   "Ideal: volar a la misma altura o remuestrear.")
        if self.base_ortho() != self.ortho_combo.currentData():  # siempre en metros: la copia o su recorte
            note = f"Estaba en grados: se reproyectó solo a {info['crs']} (el archivo original no se toca)."
            msg, kind = f"{note} {msg}" if msg else note, kind if msg else "hint"
        self.ortho_msg.setObjectName(kind)
        self.ortho_msg.style().polish(self.ortho_msg)  # reaplica el estilo según el objectName
        self.ortho_msg.setText(msg)
        self.ortho_msg.setVisible(bool(msg))
        # la vista previa no sale de acá: ya la pidió on_selection_changed (_request_preview), del archivo
        # elegido, antes de que estuviera listo este (la copia en UTM o el recorte)

    def _preview_key(self):
        """Qué vista previa corresponde mostrar: (orto elegido, recorte o None)."""
        selected = self.ortho_combo.currentData()
        if not selected:
            return None
        return selected, self.perim["recorte"] if self.perim else None

    def _request_preview(self):
        """Arma (en segundo plano, unos segundos) la vista previa que corresponde, si no está hecha. Sale del archivo
        elegido, aunque esté en grados, y recortada al lote si hay recorte: así el mapa muestra el orto y el recorte
        enseguida, mientras la copia en UTM y el recorte a resolución completa siguen en segundo plano."""
        key = self._preview_key()
        if key is None:
            return
        if key in self.previews:
            if key != self._map_key:  # se volvió a un orto o recorte ya visto: mostrarlo
                self.render_map()
            return
        if self._map_key is None or self._map_key[0] != key[0]:  # otro orto: el mapa anterior ya no sirve
            self._show_placeholder("Preparando la vista del ortomosaico…")
        if key in self._previews_pending:
            return
        self._previews_pending.add(key)
        clip = self.perim["gdf"] if self.perim else None

        def job(_):
            # embebida como data URI: el visor no carga imágenes file:// desde la página del mapa
            img, bounds = ortho_preview(key[0], clip=clip)
            return "data:image/webp;base64," + base64.b64encode(img).decode(), bounds

        def done(res):
            self._previews_pending.discard(key)
            self.previews[key] = res
            if key == self._preview_key():
                self.render_map()

        self.run(job, done, on_fail=lambda: self._previews_pending.discard(key))

    # ---------- 2. detección ----------

    def detect(self):
        if not self.ortho():
            # el orto a resolución completa (copia en UTM o recorte) todavía se está preparando: queda en espera y
            # on_selection_changed la lanza cuando esté (pedido 2026-11-17: no esperar para tocar Detectar)
            self.detect_queued = self._preview_key()
            self.on_selection_changed()
            return
        path, weights, cfg = self.ortho(), self.weights(), self.cfg
        perim = self.perimeter_geom(path)
        ms, p = self.is_ms(), self.params()
        for w in (self.detect_btn, self.weights_combo, self.ortho_combo, self.lots_combo, self.clip_btn):
            w.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setFormat("Leyendo bandas y calculando NDVI…" if ms else "Cargando modelo…")
        self.progress.show()
        self._refresh_sections()

        def job(emit):
            if ms:  # sin modelo: las manchas de NDVI se calculan acá (con progreso) y quedan en la caché
                self.ndvi(path, p["mc"], p["pc"], emit)
                with rasterio.open(path) as src:
                    crs = src.crs
                raw = gpd.GeoDataFrame({"confidence": [], "source": []}, geometry=[], crs=crs)
                return {"ortho": path, "weights": weights, "raw": raw, "n_raw": 0, "perimeter": perim, "ms": True}
            if weights not in self.models:
                self.models[weights] = load_model(weights)
            gdf, n_raw = detect_ortho(self.models[weights], path, cfg, conf=cfg["predict"]["review_conf_min"],
                                      progress=emit)
            return {"ortho": path, "weights": weights, "raw": gdf, "n_raw": n_raw, "perimeter": perim}

        def progress(d, t):
            self.progress.setMaximum(t)
            self.progress.setValue(d)
            self.progress.setFormat(f"Calculando NDVI… fila {d}/{t}" if ms else f"Detectando… tile {d}/{t}")

        def end():
            self.progress.hide()
            for w in (self.weights_combo, self.ortho_combo, self.lots_combo):
                w.setEnabled(True)
            self.on_selection_changed()

        def done(det):
            self.det = det
            self.cell_edits.clear()  # las celdas editadas eran de la detección anterior
            self._edit_note = ""
            self._update_edit_label()
            self.area_section.set_open(False)  # al terminar la detección: plegar 1 y 2, abrir 3
            self.detect_section.set_open(False)
            self.settings_box.set_open(True)
            self._set_result_enabled(True)
            end()
            self.recompute_polys()

        self.run(job, done, on_progress=progress, on_fail=end)

    # ---------- 3. polígonos ----------

    def _set_ajustes_modo(self, avanzado):
        """Básico/Avanzado (REDISENO_UI.md 3.3): solo decide si se ven el umbral ExG y el recorte del
        borde. El agrupamiento por color (modelo/sin detección) queda igual en los dos modos, a pedido
        del usuario (2026-11-16): no es lo que este control esconde."""
        self.adv_block.setVisible(avanzado)
        self._update_advanced_note()
        QSettings().setValue("ajustes_modo", "avanzado" if avanzado else "basico")

    def _update_advanced_note(self, *_):
        mods = sum(1 for s, default in self._adv_defaults.items() if abs(s.value() - default) > 1e-9)
        if mods and not self.btn_avanzado.isChecked():
            plural = "s" if mods != 1 else ""
            self.adv_note.setText(f"{mods} ajuste{plural} avanzado{plural} modificado{plural}")
            self.adv_note.show()
        else:
            self.adv_note.hide()

    def _settings_changed(self, *_):
        # El texto del botón ya no cambia a "(hay cambios)": lo avisa "Hay cambios sin aplicar" en el
        # pie fijo (_refresh_sections), sin duplicarlo.
        if self.det:
            self.apply_btn.setEnabled(True)
            self.apply_btn.setDefault(True)
            self._refresh_sections()

    def apply_settings(self):
        self.recompute_polys()

    def params(self):
        pc = dict(self.cfg["polygonize"], exg_threshold=self.s_exg.value(),
                  green_orphan_min_m2=self.s_orphan_area.value(), green_min_peak=self.s_peak.value(),
                  green_orphan_min_peak=self.s_orphan_peak.value(), border_exclude_m=self.s_border.value(),
                  green_min_area_m2=self.s_area.value())
        mc = dict(self.cfg.get("multiespectral", {}), ndvi_threshold=self.s_ndvi.value(),
                  ndvi_min_peak=self.s_ndvi_peak.value(), ndvi_min_area_m2=self.s_area.value())
        return {"conf": self.s_conf.value(), "pc": pc, "mc": mc, "orphans": self.c_orphans.isChecked(),
                "keep": self.c_keep.isChecked()}

    def ndvi(self, path, mc, pc, progress=None):
        """Manchas de NDVI (multiespectral.ndvi_components), en caché: el pico y el área mínima no la invalidan."""
        key = (path, mc["ndvi_threshold"], pc["green_close_m"], pc.get("green_speck_m2"), pc.get("green_peak_window_m"))
        if key not in self.ndvi_cache:
            self.ndvi_cache.clear()  # una sola entrada: en ortos grandes ocupa varios GB
            self.ndvi_cache[key] = ndvi_components(path, mc, pc, progress)
        return self.ndvi_cache[key]

    def green(self, path, pc):
        key = (path, pc["exg_threshold"], pc["green_resolution_m"], pc["green_close_m"], pc.get("green_speck_m2"),
               pc.get("green_peak_window_m"))
        if key not in self.green_cache:
            self.green_cache[key] = green_components(path, dict(self.cfg, polygonize=pc))
            while len(self.green_cache) > 2:
                self.green_cache.popitem(last=False)
        self.green_cache.move_to_end(key)
        return self.green_cache[key]

    def recompute_polys(self):
        if not self.det:
            return
        if self.poly_busy:  # al terminar el cálculo en curso se vuelve a calcular con los ajustes nuevos
            self.poly_pending = True
            return
        self.poly_busy = True
        self.apply_btn.setEnabled(False)  # se reactiva al mover un ajuste (o si el cálculo falla)
        self.apply_btn.setDefault(False)
        self._refresh_sections()
        det, p, cfg = self.det, self.params(), self.cfg
        self.status.setText("Calculando polígonos… (la primera vez se calcula la máscara de verde)")

        def job(_):
            final = det["raw"][det["raw"]["confidence"] >= p["conf"]].reset_index(drop=True)
            if det.get("perimeter") is not None:  # el orto ya está recortado; esto deja el borde exacto del lote
                final = clip_to_perimeter(final, det["perimeter"])
            if det.get("ms"):  # multiespectral: manchas de NDVI, sin modelo
                polys = polygonize_ndvi(self.ndvi(det["ortho"], p["mc"], p["pc"]), p["mc"], det["raw"].crs)
            else:
                comps = self.green(det["ortho"], p["pc"])
                polys = polygonize_green(final, det["ortho"], dict(cfg, polygonize=p["pc"]), components=comps,
                                         include_orphans=p["orphans"], keep_no_green=p["keep"])
            if p["pc"]["border_exclude_m"] > 0:
                if det["ortho"] not in self.footprints:
                    self.footprints[det["ortho"]] = ortho_footprint(det["ortho"])
                polys = clip_border(polys, self.footprints[det["ortho"]], p["pc"]["border_exclude_m"])
            if det.get("perimeter") is not None:
                polys = clip_to_perimeter(polys, det["perimeter"])
            texts = {"polys": (polys, polys_layer(polys)), "boxes": (final, boxes_layer(final))}
            return det, final, polys, p["conf"], self.lot_boundary(det).area, texts

        def done(res):
            self.poly_busy = False
            d, final, polys, conf, lot_m2, texts = res
            if d is self.det:
                self._layer_cache.update(texts)
                self.final, self.polys, self.applied_conf, self.lot_m2 = final, polys, conf, lot_m2
                self.clear_prescription()  # se generó con los polígonos anteriores
                self.show_metrics()
                self.render_map()
            if self.poly_pending or d is not self.det:
                self.poly_pending = False
                self.recompute_polys()

        def fail():
            self.poly_busy = self.poly_pending = False
            self.status.setText("Error al calcular los polígonos.")
            self.apply_btn.setEnabled(True)
            self._refresh_sections()

        self.run(job, done, on_fail=fail)

    def show_metrics(self):
        polys, n = self.polys, len(self.polys)
        # con maleza: las zonas de la prescripción (con buffer) si ya se generó; si no, los polígonos detectados
        if self.rx is not None:
            weed_ha = float(self.rx.loc[self.rx["zona"] == "maleza", "ha"].sum())
            origen = "zonas de la prescripción"
        else:
            weed_ha = polys["area_m2"].sum() / 1e4 if n else 0.0
            origen = "polígonos detectados, sin buffer"
        lot_ha = self.lot_m2 / 1e4
        self.cards["weed"].set_label("Zona de aplicación" if self.rx is not None else "Con malezas")
        self.cards["total"].set(f"{lot_ha:,.2f} ha")
        self.cards["weed"].set(f"{weed_ha:,.2f} ha")
        self.cards["clean"].set(f"{max(lot_ha - weed_ha, 0):,.2f} ha")
        self.cards["pct"].set(f"{100 * weed_ha / lot_ha:.1f} %" if lot_ha else "—")
        self.cards["pct"].set_fraction(weed_ha / lot_ha if lot_ha else 0)
        self.cards["total"].setToolTip("Perímetro del lote cargado o, sin perímetro, el área con datos del orto.")
        for k in ("weed", "clean", "pct"):
            self.cards[k].setToolTip(f"Calculado con: {origen}.")
        self.status_origin.setText(f"Hectáreas según {origen}")
        if self.det.get("ms"):
            self.status.setText(f"{n} manchas de vegetación por NDVI (orto multiespectral, sin modelo)")
        else:
            self.status.setText(f"{n} polígonos de {len(self.final)} detecciones con confianza ≥ "
                                f"{self.applied_conf:.2f} (de {len(self.det['raw'])} crudas)")
        self._refresh_sections()  # resúmenes de los pasos: cantidad de polígonos, zonas de la prescripción

    # ---------- 4. prescripción ----------

    # ---------- dirección de la pasada (orienta la grilla) ----------

    def _grid_toggled(self, on):
        """Al prender la grilla se muestra la flecha y, si todavía no hay, se empieza a marcar en el mapa."""
        if on and not self.pass_line:
            self.start_pass()
        else:
            self.pass_picking = False
            self.render_map()

    def start_pass(self):
        if self._map_state != "ready":
            self.heading_lbl.setText("Abrí un ortomosaico para marcar la dirección en el mapa.")
            return
        self.pass_picking = True  # si el mapa se redibuja mientras se marca, arranca marcando de nuevo
        self.heading_lbl.setText("Marcá en el mapa el punto A y después el B, hacia donde avanza la máquina. "
                                 "Esc cancela.")
        self.view.page().runJavaScript("window.malezaPickPass && window.malezaPickPass();")

    def on_pass_drawn(self, data):
        self.pass_picking = False
        points = json.loads(data)
        if points is None:  # Esc
            self._update_heading_label()
            return
        a, b = points
        if pass_heading(a, b, self.polys.crs if self.polys is not None else None)[1] < 1:
            self.heading_lbl.setText("A y B están casi en el mismo lugar: marcá la flecha de nuevo.")
            self.start_pass()
            return
        self.pass_line = (tuple(a), tuple(b))
        self._update_heading_label()
        self._rx_changed()
        self.render_map()

    def _update_heading_label(self):
        if not self.pass_line:
            self.heading_lbl.setText("Sin dirección marcada: la grilla va alineada al norte.")
            return
        crs = self.polys.crs if self.polys is not None else None
        heading, length = pass_heading(*self.pass_line, crs)
        self.heading_lbl.setText(f"Pasada: {heading:.0f}° desde el norte (A → B, {length:,.0f} m). "
                                 "La grilla sigue esta dirección.")

    def _rx_changed(self, *_):
        if self.rx is not None:
            self.rx_btn.setText("Generar prescripción (hay cambios)")

    def _update_monitor_note(self):
        monitor = PROFILES[self.rx_monitor.currentData()]
        folder = {"shp": monitor.folder + "/" if monitor.folder else "raíz", "isoxml": "TASKDATA/", "dji": "DJI/"}
        details = [f"Carpeta: {folder[monitor.format]}"]
        if monitor.max_polys:
            details.append(f"máximo {monitor.max_polys} polígonos")
        if monitor.as_boundary:
            details.append("se carga como límite (solo maleza, un registro)")
        if not monitor.holes:
            details.append("maleza sin anillos")
        self.rx_monitor_note.setText("\n".join(t for t in (" · ".join(details), monitor.note) if t))

    def _update_patch_note(self, *_):
        area = self._min_patch()
        self.rx_patch_note.setVisible(self.c_machine.isChecked())
        self.rx_patch_note.setText(f"Manchón mínimo: {area:,.0f} m². Los más chicos se agrandan hasta esa superficie."
                                   if area else "Con ancho de sección 0 no se agrandan los manchones chicos.")

    def _min_patch(self):
        if not self.c_machine.isChecked():
            return 0.0
        return min_patch_m2(self.s_section.value(), self.s_speed.value(), self.s_delay.value())

    def _monitor_changed(self, *_):
        self._update_monitor_note()
        if self.rx is not None or not self.rx_btn.isEnabled():  # lo exportable tiene que ser siempre de este monitor
            self.make_prescription()

    def clear_prescription(self):
        self.rx = self.rx_boundary = None
        self.edit_btn.setChecked(False)
        self.edit_btn.setEnabled(False)
        self.rx_btn.setText("Generar prescripción")
        self.rx_status.setText("")
        self.rx_export_btn.setEnabled(False)
        for i in range(2):
            self.rx_table.item(i, 2).setText("—")
        self.rx_box.set_badge("")
        self.rx_box.set_done(False)

    # ---------- edición de celdas sobre la prescripción ----------

    def _edit_frame(self):
        """La misma grilla que usa make_prescription: lote sin simplificar, tamaño de celda y rumbo de la pasada."""
        heading = pass_heading(*self.pass_line, self.polys.crs)[0] if self.pass_line else 0.0
        return grid_frame(self.lot_boundary(self.det), self.s_grid.value(), heading)

    @staticmethod
    def _frame_key(frame):
        return frame.cell, round(frame.heading, 6), round(frame.x0, 3), round(frame.y0, 3)

    def _drop_stale_edits(self, frame=None):
        """Cada edición es una celda de una grilla puntual. Si cambió el tamaño de celda o la dirección de la pasada,
        ya no calza con la grilla nueva: se descarta y se avisa, en vez de mezclar celdas desalineadas."""
        if not self.cell_edits or self.det is None or self.polys is None:
            return
        now = self._frame_key(frame or self._edit_frame())
        stale = [k for k in self.cell_edits if k[:4] != now]
        for k in stale:
            del self.cell_edits[k]
        if stale:
            n = len(stale)
            self._edit_note = (f"Se descart{'aron' if n > 1 else 'ó'} {n} edici{'ones' if n > 1 else 'ón'} "
                               "porque cambió la grilla.")
            self._update_edit_label()

    def _redraw_edit_grid(self):
        if self.edit_btn.isChecked():
            self._update_edit_label()
            self.render_map()

    def _edit_mode_toggled(self, on):
        self._update_edit_label()
        self.render_map()

    def on_cell_clicked(self, data):
        """Click en el mapa con la edición activa: la celda se saca si hoy tiene maleza (más de la mitad) y se agrega
        si no. Un segundo click en la misma celda la vuelve a cambiar. Solo se marca en el mapa (capa "Celdas
        editadas", sin recargar la página): la prescripción las aplica al exportar (_edits_pending)."""
        if not self.edit_btn.isChecked() or self.rx is None or self.det is None:
            return
        lat, lon = json.loads(data)
        crs = self.rx.crs
        pt = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(crs).iloc[0]
        frame = self._edit_frame()
        ij = cell_at(frame, pt.x, pt.y)
        if ij is None:
            return
        cell = grid_cell(frame, *ij)
        if not cell.intersects(self.lot_boundary(self.det)):
            return
        self._drop_stale_edits(frame)
        self._edit_note = ""
        key = self._frame_key(frame) + ij
        if key in self.cell_edits:
            add = not self.cell_edits.pop(key)[1]
        else:
            weed = self.rx.loc[self.rx["zona"] == "maleza"]
            weed = weed.union_all() if len(weed) else None
            add = not (weed is not None and weed.intersection(cell).area > 0.5 * cell.area)
        self.cell_edits[key] = (cell, add)
        self._update_edit_label()
        self.render_map()

    def _edit_state(self):
        return tuple((k, add) for k, (_, add) in self.cell_edits.items())

    def _edits_pending(self):
        """Hay ediciones que la prescripción generada todavía no tiene."""
        return self.rx is not None and self._edit_state() != self.rx_edits

    def clear_cell_edits(self):
        self.cell_edits.clear()
        self._edit_note = ""
        self._update_edit_label()
        self.render_map()

    def _update_edit_label(self):
        added = sum(1 for _, a in self.cell_edits.values() if a)
        removed = len(self.cell_edits) - added
        self.edit_clear_btn.setEnabled(bool(self.cell_edits))
        if not self.edit_btn.isChecked() and not self.cell_edits and not self._edit_note:
            self.edit_lbl.hide()
            return
        parts = [f"Celdas de {self.s_grid.value():g} m."]
        if self.cell_edits:
            parts.append(f"{added} agregada{'s' if added != 1 else ''}, {removed} sacada{'s' if removed != 1 else ''}.")
        elif self.edit_btn.isChecked():
            parts.append("Click en una celda del mapa para agregarla o sacarla.")
        if self._edits_pending():
            parts.append("Se aplican a la prescripción al exportar.")
        if self._edit_note:
            parts.append(self._edit_note)
        self.edit_lbl.setText(" ".join(parts))
        self.edit_lbl.show()

    def lot_boundary(self, det):
        """Límite del lote: el perímetro cargado o, sin perímetro, el área con datos del orto."""
        if det.get("perimeter") is not None:
            return det["perimeter"]
        if det["ortho"] not in self.footprints:
            self.footprints[det["ortho"]] = ortho_footprint(det["ortho"])
        return self.footprints[det["ortho"]]

    def make_prescription(self, then=None):
        """then: se llama con la prescripción ya lista (la usa export_prescription para aplicar las ediciones)."""
        if self.polys is None:
            return
        det, polys = self.det, self.polys
        args = dict(buffer_m=self.s_buffer.value(),
                    rx_weed=self.rx_spins["maleza"].value(), rx_bg=self.rx_spins["fondo"].value(),
                    background=self.c_bg.isChecked(), unit=self.rx_unit.currentText())
        key, min_patch = self.rx_monitor.currentData(), self._min_patch()
        grid_m = self.s_grid.value() if self.c_grid.isChecked() else 0.0
        heading = pass_heading(*self.pass_line, polys.crs)[0] if self.pass_line else 0.0
        self._drop_stale_edits()
        edits, edit_state = list(self.cell_edits.values()), self._edit_state()
        self.rx_btn.setEnabled(False)
        self.rx_export_btn.setEnabled(False)
        self.rx_status.setText("Generando prescripción…")
        self.rx_job += 1
        job_id = self.rx_job

        def job(_):
            base = self.lot_boundary(det)
            # unir los polígonos tarda minutos y no depende del monitor: se reutiliza al cambiarlo
            with self.rx_base_lock:
                cached = self.rx_base
                if cached is None or cached[0] is not polys or cached[1] != args:
                    cached = self.rx_base = (polys, args, build_prescription(polys, base, **args))
            rx, boundary = adapt_to_monitor(cached[2], base, key, args["unit"], min_patch, grid_m,
                                             heading, edits=edits, weed_rate=args["rx_weed"])
            return polys, boundary, rx, rx_layer(rx)

        def done(res):
            self.rx_btn.setEnabled(True)
            p, boundary, rx, rx_text = res
            if job_id != self.rx_job or p is not self.polys:  # se pidió otra o cambiaron los polígonos mientras se calculaba
                return
            self.rx, self.rx_boundary, self.rx_edits = rx, boundary, edit_state
            self._layer_cache["rx"] = (rx, rx_text)
            self.edit_btn.setEnabled(True)
            self.rx_box.set_badge("Generada")
            self.rx_box.set_done(True)
            self.rx_btn.setText("Generar prescripción")
            s, u = summary(rx, boundary.area), args["unit"]
            self.rx_table.item(0, 2).setText(f"{s['maleza_ha']:.2f} ha")
            self.rx_table.item(1, 2).setText(f"{s['fondo_ha']:.2f} ha" if s["fondo_ha"] else "—")
            prod_u = u.split("/")[0]
            status = f"Producto total: {s['maleza_producto'] + s['fondo_producto']:,.1f} {prod_u}"
            if PROFILES[key].format == "shp":
                status += f" · {n_polygons(rx)} polígonos"
            limit = over_limit(rx, key)
            if limit:
                status += f"\nSupera el máximo de {limit} del monitor: subí el buffer o el ancho de sección."
            self.rx_status.setText(status)
            self.rx_export_btn.setEnabled(len(rx) > 0)
            self.show_metrics()
            self._update_edit_label()
            self.render_map()
            if then and len(rx):
                then()

        self.run(job, done, on_fail=lambda: (self.rx_btn.setEnabled(True), self.rx_status.setText("")))

    def export_prescription(self):
        if self._edits_pending():  # primero se aplican las celdas editadas; después sigue la exportación
            self.make_prescription(then=self.export_prescription)
            return
        key = self.rx_monitor.currentData()
        monitor = PROFILES[key]
        limit = over_limit(self.rx, key)
        if limit and QMessageBox.question(
                self, "Exportar prescripción",
                f"La prescripción tiene {n_polygons(self.rx)} polígonos y {monitor.label} admite {limit}. "
                "Conviene subir el buffer o el ancho de sección. ¿Exportar igual?") != QMessageBox.Yes:
            return
        stem = Path(self.base_ortho()).stem
        name = safe_name(self.perim["gdf"]["nombre"].iloc[0] if self.perim else stem)
        out_dir = os.path.join(self.cfg["paths"]["outputs_dir"], stem, "prescripcion")
        os.makedirs(out_dir, exist_ok=True)
        # el aviso de reemplazo lo da la app: lo que se escribe es <nombre>_<monitor>, no lo que figura en el cuadro
        chosen, _ = QFileDialog.getSaveFileName(self, "Nombre y carpeta de la prescripción", os.path.join(out_dir, name),
                                                "Prescripción (*.zip)", options=QFileDialog.DontConfirmOverwrite)
        if not chosen:
            return
        out_dir, typed = os.path.split(os.path.normpath(chosen))
        if typed.lower().endswith(".zip"):
            typed = typed[:-4]
        name = safe_name(typed.removesuffix(f"_{key}"))  # sin sufijo: se puede elegir un .zip ya exportado
        target = os.path.join(out_dir, f"{name}_{key}")
        if (os.path.exists(target) or os.path.exists(target + ".zip")) and QMessageBox.question(
                self, "Exportar prescripción", f"Ya existe {name}_{key}. ¿Reemplazarlo?") != QMessageBox.Yes:
            return
        cell =self.cfg.get("prescripcion", {}).get("celda_m", 1.0)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            root, zip_path = export_for_monitor(self.rx, self.rx_boundary, out_dir, name, key, cell,
                                                self.rx_unit.currentText())
        finally:
            QApplication.restoreOverrideCursor()
        files = sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)
        shown = "\n".join(f"• {f}" for f in files[:8]) + ("\n• …" if len(files) > 8 else "")
        box = QMessageBox(QMessageBox.Information, "Exportar prescripción",
                          f"{monitor.label}\n\nCopiá a la raíz del pendrive el contenido de:\n{root}\n\n{shown}\n\n"
                          f"Lo mismo en .zip: {os.path.basename(zip_path)}\n\n"
                          + (monitor.note + "\n\n" if monitor.note else "")
                          + "Este perfil todavía no se probó en un monitor real: probá con agua y un archivo chico.",
                          parent=self)
        open_btn = box.addButton("Abrir carpeta", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            os.startfile(out_dir)

    # ---------- mapa ----------

    def render_map(self):
        """Pone el mapa al día: le manda por JS solo las capas que cambiaron desde la última vez (_push), sin recargar
        la página ni mover el encuadre (salvo con otro orto u otro recorte: ahí lo encuadra). La página se carga una
        sola vez (_load_map_page); mientras carga no se manda nada y al terminar se manda todo (_map_loaded)."""
        key = self._preview_key()
        if key not in self.previews:
            return
        if self._map_state != "ready":
            if self._map_state is None:
                self._load_map_page()
            return
        url, bounds = self.previews[key]
        fit = key != self._map_key
        self._map_key = key
        # teselas a resolución completa al acercarse: el orto recortado si ya está; si no, el entero (o el original
        # en grados mientras se reproyecta)
        path = self.ortho() or self.base_ortho() or key[0]
        if self.pass_line:  # flecha de otro campo: no sirve para este orto
            (lat, lon), (w, s, e, n) = self.pass_line[0], bounds
            if not (s <= lat <= n and w <= lon <= e):
                self.pass_line = None
                self._update_heading_label()
                self._rx_changed()

        self._push("orto", (url, tuple(bounds), path),
                   lambda: ortho_js(url, bounds, self.tiles.register(path), fit))
        lots, chosen = (self.lots["gdf"], self.selected_lot()) if self.lots else (None, None)
        # toda la capa de lotes, con su nombre y resaltado el lote elegido (recortado o no)
        self._push("lots", (lots, chosen), lambda: layer_js("lots", lots_layer(
            lots.assign(elegido=[i == chosen for i in range(len(lots))]) if lots is not None else None)))
        rx, polys, boxes = self.rx, self.polys, self.final
        self._push("rx", (rx,), lambda: layer_js("rx", self._layer_text("rx", rx, rx_layer)))
        self._push("polys", (polys,), lambda: layer_js("polys", self._layer_text("polys", polys, polys_layer)))
        self._push("boxes", (boxes,), lambda: layer_js("boxes", self._layer_text("boxes", boxes, boxes_layer)))
        boxes_on = self.c_boxes.isChecked()
        self._push("boxes_on", (boxes_on,), lambda: f"window.maleza.showBoxes({'true' if boxes_on else 'false'});")
        pass_line = self.pass_line if self.c_grid.isChecked() else None
        self._push("pass", (pass_line,), lambda: layer_js("pass", pass_layer(pass_line)))

        # edición de celdas: grilla de la prescripción y celdas editadas, solo con la edición activa
        edit_on = self.edit_btn.isChecked() and self.det is not None and self.polys is not None
        frame = boundary = None
        if edit_on:
            frame, boundary = self._edit_frame(), self.lot_boundary(self.det)
            self._drop_stale_edits(frame)
        crs = self.polys.crs if self.polys is not None else None
        fk = self._frame_key(frame) if frame else None
        self._push("grid", (fk, boundary), lambda: layer_js("grid", grid_layer(
            gpd.GeoSeries([grid_lines(frame, boundary)], crs=crs) if frame else None)))
        edits = list(self.cell_edits.values()) if edit_on else []
        self._push("edits", (fk, self._edit_state() if edit_on else ()), lambda: layer_js("edits", edits_layer(
            gpd.GeoSeries([c for c, _ in edits], crs=crs) if edits else None, [a for _, a in edits])))
        self._push("edit_on", (edit_on,), lambda: f"window.maleza.setEdit({'true' if edit_on else 'false'});")

    def _layer_text(self, name, obj, build):
        """GeoJSON de la capa `name` para obj: el que armó el hilo de fondo si es de este mismo objeto; si no, se arma
        acá (en el hilo de la interfaz, que mientras tanto congela el mapa: en un orto grande ~2 s)."""
        cached = self._layer_cache.get(name)
        if cached is not None and cached[0] is obj:
            return cached[1]
        return build(obj)

    def _push(self, name, ident, make_js):
        """Manda al mapa el JS de make_js() si `ident` cambió desde la última vez para esa capa. ident: tupla con los
        objetos de los que sale la capa (se comparan por identidad: un GeoDataFrame nuevo es otra capa) y valores
        simples (por igualdad). Se guarda la tupla, así esos objetos no se liberan y su identidad no se reutiliza."""
        def same(a, b):
            if isinstance(a, tuple) and isinstance(b, tuple):
                return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
            if a is b:
                return True
            return isinstance(a, (str, numbers.Number)) and type(a) is type(b) and a == b

        if name in self._map_sent and same(self._map_sent[name], ident):
            return
        self._map_sent[name] = ident
        self.view.page().runJavaScript(make_js())

    def _load_map_page(self):
        self._map_state, self._map_sent = "loading", {}
        out = os.path.join(self.tmp.name, "mapa_leaflet.html" if self._leaflet else "mapa.html")
        if not os.path.exists(out):
            if self._leaflet:
                build_leaflet_map().save(out)
            else:
                with open(out, "w", encoding="utf-8") as f:
                    f.write(build_map_page())
        self._map_url = QUrl.fromLocalFile(out)
        self.view.load(self._map_url)

    def _map_loaded(self, ok):
        """Terminó de cargar algo en el visor: si es la página del mapa, se le mandan todas las capas."""
        if self._map_state != "loading" or self.view.url() != self._map_url:
            return  # un aviso (setHtml) o una carga vieja
        if not ok:
            self._map_state = None  # se reintenta en el próximo render_map
            return
        self._map_state, self._map_sent, self._map_key = "ready", {}, None
        self.render_map()
        if self.pass_picking and self.c_grid.isChecked():  # se estaba marcando la flecha: sigue marcando
            self.view.page().runJavaScript("window.malezaPickPass && window.malezaPickPass();")

    def _map_without_webgl(self):
        """Sin WebGL2 (placa o driver viejo) MapLibre no anda: se usa la página de Leaflet de antes."""
        if self._leaflet:
            return
        print("El mapa no tiene WebGL2: uso el mapa de Leaflet (más lento con muchos polígonos).")
        self._leaflet = True
        self.c_boxes.show()
        self._map_state = None
        self.render_map()

    def closeEvent(self, event):
        self.tiles.close()
        self.tmp.cleanup()
        super().closeEvent(event)


def main(cfg, config_path):
    if sys.platform == "win32":
        # Sin esto, Windows agrupa la ventana bajo python(w).exe y la barra de tareas muestra el ícono de
        # Python en vez del logo de la app.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deteccion-maleza.app")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(LOGO_PATH)))
    if FONT_PATH.exists() and QFontDatabase.addApplicationFont(str(FONT_PATH)) >= 0:
        app.setFont(QFont(FONT_FAMILY, 10))
    app.setOrganizationName("deteccion-maleza")  # para que QSettings (modo Básico/Avanzado) tenga una ruta fija
    app.setApplicationName("Detección de malezas")
    app.setStyle("Fusion")
    tema = THEMES.get(cfg.get("ui", {}).get("tema"), THEMES[DEFAULT_THEME])
    app.setPalette(build_palette(tema))
    app.setStyleSheet(build_qss(tema))

    def excepthook(exc_type, exc, tb):  # errores en la UI: avisar en vez de cerrar en silencio
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        print(text, file=sys.stderr)
        QMessageBox.critical(None, "Error", text)

    sys.excepthook = excepthook
    win = MainWindow(cfg, config_path)
    win.showMaximized()
    return app.exec()
