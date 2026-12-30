"""工作台的配色、字型与原生控件图标。"""
from functools import lru_cache
from pathlib import Path

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W


@lru_cache(maxsize=96)
def icon(name, color='#325469'):
    pix = G.QPixmap(64,64)
    pix.fill(C.Qt.GlobalColor.transparent)
    p = G.QPainter(pix)
    p.setRenderHint(G.QPainter.RenderHint.Antialiasing)
    p.scale(64/24,64/24)
    pen = G.QPen(G.QColor(color),1.65,C.Qt.PenStyle.SolidLine,C.Qt.PenCapStyle.RoundCap,C.Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    def line(*points):
        p.drawPolyline(G.QPolygonF([C.QPointF(x,y) for x,y in points]))

    def circle(x,y,r):
        p.drawEllipse(C.QPointF(x,y),r,r)

    if name in ('logo','cloud'):
        p.setBrush(G.QColor(color))
        p.setPen(C.Qt.PenStyle.NoPen)
        for row in range(4):
            for col in range(4):
                x = 3.4 + col*3 + row*2.6
                y = 12 - col*1.85 + row*1.65
                p.drawEllipse(C.QPointF(x,y),1.05,1.05)
        line_color=G.QPen(G.QColor(color),1.35)
        p.setPen(line_color)
        line((3,16),(11.3,21),(21.3,14.8))
    elif name=='browse':
        line((5,3),(19,12),(12.3,13),(9.1,19.5),(5,3))
    elif name=='lasso':
        path=G.QPainterPath(C.QPointF(9,16))
        path.cubicTo(0,15,2,5,11,4)
        path.cubicTo(22,2,23,15,13,16)
        path.cubicTo(9,17,7,13,10,12)
        path.cubicTo(14,11,14,21,8,21)
        p.drawPath(path)
    elif name=='brush':
        line((8,14),(17.6,4.2),(20,6.7),(11,16))
        line((8,14),(5,15),(4,20),(8,19),(11,16),(8,14))
    elif name=='polygon':
        points=[(4,7),(16,4),(20,15),(9,20)]
        line(*points,points[0])
        p.setBrush(G.QColor(color))
        for x,y in points: circle(x,y,1.7)
    elif name=='cube':
        line((12,2.8),(21,8),(21,17),(12,22),(3,17),(3,8),(12,2.8))
        line((3,8),(12,13),(21,8))
        line((12,13),(12,22))
    elif name=='camera':
        line((3,7),(7,7),(9,4),(15,4),(17,7),(21,7),(21,19),(3,19),(3,7))
        circle(12,12.5,3)
    elif name=='folder':
        line((3,18),(3,5),(9,5),(11,8),(20,8),(20,10))
        line((3,19),(6,10),(22,10),(19,19),(3,19))
    elif name in ('undo','redo'):
        if name=='redo':
            p.translate(24,0)
            p.scale(-1,1)
        line((9,5),(4,10),(9,15))
        path=G.QPainterPath(C.QPointF(5,10))
        path.cubicTo(14,9,20,10,20,19)
        p.drawPath(path)
    elif name=='save':
        line((4,4),(17,4),(20,7),(20,20),(4,20),(4,4))
        line((8,4),(8,10),(15,10),(15,4))
        line((8,20),(8,14),(16,14),(16,20))
    elif name=='export':
        line((12,15),(12,3)); line((7,8),(12,3),(17,8))
        line((4,14),(4,20),(20,20),(20,14))
    elif name=='check':
        line((4,12),(9,17),(20,6))
    elif name=='fit':
        for _ in range(4):
            line((4,9),(4,4),(9,4))
            p.translate(24,0); p.rotate(90)
    elif name in ('prev','next'):
        if name=='next':
            p.translate(24,0); p.scale(-1,1)
        line((14.5,6),(8.5,12),(14.5,18))
    elif name=='review':
        line((12,3),(20,6),(20,12),(17,18),(12,21),(7,18),(4,12),(4,6),(12,3))
        line((8,12),(11,15),(16,9))
    elif name=='sliders':
        for y,x in [(6,9),(12,16),(18,7)]:
            line((3,y),(x-2,y)); line((x+2,y),(21,y)); circle(x,y,2)
    p.end()
    return G.QIcon(pix)


STYLE = """
QMainWindow, QWidget#shell { background: #e9eff2; }
QWidget { color: #183342; }
QLabel { background: transparent; }
QFrame#header, QFrame#rail { background: #152e3c; border: none; }
QFrame#empty, QLabel#emptyImage { background: #13232e; color: #c8d8df; }
QLabel#emptyHelp { color: #bbccd5; }
QLabel#emptyTitle { color: #d6e7ed; font-weight: 600; font-size: 18px; }
QLabel#brand { color: #f4fafb; font-size: 21px; font-weight: 700; }
QLabel#brandMark { background: #87e4ce; border-radius: 9px; }
QMenuBar#commands { background: transparent; color: #d3e3eb; spacing: 3px; }
QMenuBar#commands::item { padding: 5px 7px; background: transparent; }
QMenuBar#commands::item:selected { background: #304c5c; border-radius: 4px; }
QMenu { padding: 5px; background: #fff; border: 1px solid #bcccd2; }
QMenu::item { padding: 6px 24px 6px 10px; }
QMenu::item:selected { background: #dcf4ef; color: #124b46; }
QFrame#navigator, QFrame#card { background: #ffffff; border: 1px solid #c9d6db; border-radius: 9px; }
QFrame#navigator { border-radius: 0; border-width: 0 0 1px 0; }
QFrame#rail { border-radius: 9px; }
QFrame#rule { background: #dce6e9; border: none; }
QFrame#railRule { background: #3b5866; border: none; }
QLabel#title { color: #173745; font-size: 17px; font-weight: 700; }
QLabel#section { color: #32505d; font-size: 13px; font-weight: 600; }
QLabel#muted, QLabel#context { color: #526c79; font-size: 12px; }
QLabel#context { color: #567077; }
QLabel#value { color: #184d4b; font-weight: 700; font-size: 18px; }
QLabel#headerSep { background: #3b5361; }
QLabel#canvasHint { background: #132d3b; color: #bed0d8; border-radius: 4px; padding: 4px 9px; }
QAbstractButton:focus, QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border: 1px solid #16867f; }
QPushButton, QToolButton { padding: 5px 10px; min-height: 19px; color: #294552; background: #ffffff;
    border: 1px solid #c3d0d6; border-radius: 5px; }
QPushButton:hover, QToolButton:hover { background: #edf7f5; border-color: #86b7af; }
QPushButton:disabled, QToolButton:disabled { color: #8597a0; background: #f2f5f6; border-color: #e2e8ea; }
QPushButton#primary { color: white; background: #176d68; border-color: #176d68; font-weight: 600; }
QPushButton#primary:hover { background: #115852; }
QPushButton#primary:disabled { background: #e2efed; color: #748d88; border-color: #d7e6e3; }
QPushButton#headAction { color: #e0ecf1; background: #223f4e; border-color: #496270; }
QPushButton#headAction:hover { background: #305466; }
QPushButton#headSave { color: #103c36; background: #87e4ce; border-color: #87e4ce; font-weight: 600; }
QPushButton#headSave:hover { background: #aceddc; }
QPushButton#headSave:disabled, QPushButton#headAction:disabled { color: #9caeb6; background: #2a434f; border-color: #37505c; }
QToolButton#railTool { color: #c8dae2; background: transparent; border: 1px solid transparent; padding: 3px; font-size: 11px; }
QToolButton#railTool:hover { background: #224656; color: white; }
QToolButton#railTool:checked { background: #295453; color: #a9f2df; border-color: #54857e; }
QToolButton#railTool:disabled { color: #78909d; }
QPushButton#classTile { text-align: left; background: #f6f8f9; padding: 6px 10px; }
QPushButton#classTile:checked { background: #e3f6f0; border: 2px solid #278273; color: #114c44; padding: 5px 9px; }
QComboBox, QSpinBox, QLineEdit { background: #f8fafb; padding: 4px 7px; min-height: 19px;
    border: 1px solid #c6d3d9; border-radius: 5px; selection-background-color: #246c64; }
QComboBox::drop-down { width: 17px; border: none; }
QComboBox { padding-right: 18px; }
QComboBox::down-arrow { image: url("@DOWN@"); width: 10px; height: 8px; }
QSpinBox { padding-right: 16px; }
QSpinBox::up-button, QSpinBox::down-button { width: 16px; border: 0; background: transparent; }
QSpinBox::up-arrow { image: url("@UP@"); width: 9px; height: 7px; }
QSpinBox::down-arrow { image: url("@DOWN@"); width: 9px; height: 7px; }
QComboBox QAbstractItemView { background: white; color: #163746; selection-background-color: #dcf4ec; selection-color: #134a42; }
QCheckBox { spacing: 5px; }
QTabWidget::pane { border: none; background: #fff; }
QTabBar::tab { color: #536a77; background: white; min-width: 78px; padding: 7px 10px; border-bottom: 2px solid #dfe8eb; }
QTabBar::tab:selected { color: #11675d; border-bottom: 3px solid #228c78; font-weight: 700; }
QProgressBar { background: #e6edee; border: none; border-radius: 3px; }
QProgressBar::chunk { background: #208978; border-radius: 3px; }
QStatusBar { background: #e9eff2; color: #49636f; }
QStatusBar::item { border: none; }
QSplitter::handle { background: transparent; }
QScrollArea { border: none; background: white; }
QToolTip { color: #eef9fa; background: #183544; padding: 3px 5px; border: 0; }
"""


def apply_style(app):
    app.styleHints().setColorScheme(C.Qt.ColorScheme.Light)
    app.setStyle('Fusion')
    palette = app.style().standardPalette()
    for role, value in {'Window':'#f5f8fa','WindowText':'#203e4c','Text':'#203e4c',
                        'Base':'#ffffff','Button':'#ffffff','ButtonText':'#203e4c',
                        'Highlight':'#226f65','HighlightedText':'#ffffff',
                        'PlaceholderText':'#607581'}.items():
        palette.setColor(getattr(G.QPalette.ColorRole,role),G.QColor(value))
    app.setPalette(palette)
    font = G.QFont()
    font.setFamilies(['Inter','Noto Sans CJK SC','sans-serif'])
    font.setPixelSize(13)
    app.setFont(font)
    assets = Path(__file__).resolve().parent/'packaging'
    app.setStyleSheet(STYLE.replace('@DOWN@',(assets/'chevron-down.png').as_posix())
                      .replace('@UP@',(assets/'chevron-up.png').as_posix()))
