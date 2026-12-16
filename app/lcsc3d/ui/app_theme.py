"""Qt Material themes, accessible application tokens and live appearance updates."""
import hashlib
import json
import platform
import re
import sys
import tempfile
import time
from pathlib import Path
from PySide6.QtCore import QObject, Qt, Signal, QEvent
from PySide6.QtGui import QColor, QPalette, QFont, QFontDatabase, QFontInfo
from PySide6.QtWidgets import QApplication, QWidget

from lcsc3d.core.app_settings import Preferences, DEFAULT_FONT_FAMILY, DEFAULT_FONT_SIZE, DEFAULT_ACCENT
from lcsc3d.core.app_paths import data_directory
from lcsc3d.core.assets import RESOURCE_ROOT
from lcsc3d.core.app_logging import log_event


_MATERIAL_TEMPLATE = None
_MATERIAL_SOURCES = {}


def material_stylesheet(c):
    """Build upstream Qt Material QSS with reusable template and minimal assets.

    Each palette gets immutable assets so two running copies cannot remove one
    another's icons. Only icon files referenced by the template are generated,
    and the Jinja template is compiled once per process.
    """
    global _MATERIAL_TEMPLATE, _MATERIAL_SOURCES
    theme = dict(primaryColor=c['accent'], primaryLightColor=c['accent_hover'],
                 secondaryColor=c['field'], secondaryLightColor=c['border'],
                 secondaryDarkColor=c['surface'], primaryTextColor=c['text'],
                 secondaryTextColor=c['text'])
    extra = dict(font_family=c['font_family'], font_size=c['font_size'],
                 density_scale='0', danger=c['error'], warning=c['warning'], success=c['success'])
    key = hashlib.sha256(json.dumps([theme, extra, 'system-font'], sort_keys=True).encode()).hexdigest()[:20]
    root = data_directory() / 'cache' / 'qt-material-2.17'
    root.mkdir(parents=True, exist_ok=True)
    cache = root / key
    qss = cache / 'material.qss'
    if qss.is_file():
        return qss.read_text(encoding='utf-8')
    import jinja2
    from qt_material import density, opacity, TEMPLATE_FILE
    from qt_material.resources import ResourseGenerator
    template_path = Path(TEMPLATE_FILE)
    if _MATERIAL_TEMPLATE is None:
        environment = jinja2.Environment(autoescape=False,
                                         loader=jinja2.FileSystemLoader(str(template_path.parent)))
        environment.filters['opacity'] = opacity
        environment.filters['density'] = density
        _MATERIAL_TEMPLATE = environment.get_template(template_path.name)
        source = template_path.parent / 'resources' / 'source'
        _MATERIAL_SOURCES = {path.name: path.read_text(encoding='utf-8') for path in source.glob('*.svg')}
    context = {**theme}
    context.setdefault('icon', None)
    context.setdefault('font_family', 'Roboto')
    context.setdefault('danger', '#dc3545')
    context.setdefault('warning', '#ffc107')
    context.setdefault('success', '#17a2b8')
    context.setdefault('density_scale', '0')
    context.setdefault('button_shape', 'default')
    context.update(extra)
    context.update(linux=platform.system() == 'Linux', windows=platform.system() == 'Windows',
                   darwin=platform.system() == 'Darwin', pyqt6='PyQt6' in sys.modules,
                   pyside6='PySide6' in sys.modules,
                   pyqt5='PyQt5' in sys.modules, pyside2='PySide2' in sys.modules)
    result = _MATERIAL_TEMPLATE.render(context)
    # The base font is applied through QApplication so individual widgets can
    # still override it (e.g. variable-size table rows); leaving font
    # declarations in a widget-level sheet would pin every descendant.
    result = re.sub(r'^\s*(?:font-family|font-size|line-height)\s*:.*;\s*$', '', result, flags=re.M)
    needed = set(re.findall(r'icon:/(\w+)/([\w.\-]+)', result))
    palette = {'active': '#707070', 'primary': theme['primaryColor'], 'disabled': theme['secondaryLightColor']}
    with tempfile.TemporaryDirectory(prefix='build-', dir=root) as directory:
        stage = Path(directory) / key
        stage.mkdir()
        for folder, name in sorted(needed):
            content = _MATERIAL_SOURCES.get(name)
            if content is None:
                continue
            target = stage / 'icons' / folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            content = ResourseGenerator.replace_color(None, content, palette[folder])
            content = ResourseGenerator.replace_color(None, content, theme['secondaryColor'], '#ff0000')
            target.write_text(content, encoding='utf-8')
        result = result.replace('icon:/', (cache / 'icons').as_posix() + '/')
        (stage / 'material.qss').write_text(result, encoding='utf-8')
        for attempt in range(5):
            try:
                stage.rename(cache)
                break
            except FileExistsError:
                # Another process completed the same immutable palette first.
                return qss.read_text(encoding='utf-8')
            except PermissionError:
                # Windows can briefly deny directory moves while a scanner or
                # another process holds the freshly written files open.
                if qss.is_file():
                    return qss.read_text(encoding='utf-8')
                if attempt == 4:
                    raise
                time.sleep(0.05)
    return result


def luminance(color):
    rgb = QColor(color).getRgbF()[:3]
    values = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    return sum(v * weight for v, weight in zip(values, (.2126, .7152, .0722)))


def contrast(first, second):
    a, b = sorted((luminance(first), luminance(second)))
    return (b + .05) / (a + .05)


def foreground(background):
    return '#ffffff' if contrast(background, '#ffffff') >= contrast(background, '#000000') else '#000000'


def colors(dark=False, accent=DEFAULT_ACCENT, accent_text='auto'):
    result = (dict(bg='#222b38', surface='#34435a', field='#293749', text='#e8eff7',
                   muted='#b0c0d2', border='#51657d', control_border='#a3b6ca', hover='#3f5069', disabled='#8b9db0',
                   window_border='#7187a1',
                   selection_bg='#433a59', selection_text='#f5f0fc', selection_muted='#cbbfe1',
                   success='#6cddbc', warning='#f2c47a', error='#ff9c9c') if dark else
              dict(bg='#e9eff7', surface='#f5f8fc', field='#ebf1f9', text='#192638',
                   muted='#586b80', border='#c5d2e3', control_border='#5c7086', hover='#dfeaf8', disabled='#718196',
                   window_border='#8aa1bb',
                   selection_bg='#e7e0f2', selection_text='#2f2444', selection_muted='#5e5274',
                   success='#117767', warning='#9a620b', error='#b13d45'))
    ink = QColor(accent)
    # Small accent text remains legible even for custom near-white/black colors.
    for _ in range(100):
        if contrast(ink, result['surface']) >= 4.5:
            break
        ink = ink.lighter(110) if dark else ink.darker(110)
        if dark and ink.lightness() < 8:
            ink = QColor('#222222')
    result.update(accent=accent, on_accent=foreground(accent) if accent_text == 'auto' else accent_text, accent_ink=ink.name(),
                  accent_hover=QColor(accent).lighter(115).name() if dark else QColor(accent).darker(112).name())
    result['on_accent_hover'] = foreground(result['accent_hover']) if accent_text == 'auto' else accent_text
    for key in ('accent', 'success', 'warning', 'error'):
        strong, soft = QColor(result[key]), QColor(result['surface'])
        mixed = QColor(round(strong.red() * 0.42 + soft.red() * 0.58),
                       round(strong.green() * 0.42 + soft.green() * 0.58),
                       round(strong.blue() * 0.42 + soft.blue() * 0.58))
        result[key + '_soft'] = mixed.name()
    return result


def effective_font_family(requested):
    """Resolve the portable system choice, or fall back for a missing font."""
    system_family = QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
    if requested == DEFAULT_FONT_FAMILY:
        return system_family
    families = {family.casefold(): family for family in QFontDatabase.families()}
    return families.get(requested.casefold()) or system_family


def ui_font(family=DEFAULT_FONT_FAMILY, size=DEFAULT_FONT_SIZE):
    """Use smooth outline glyphs at every display scale, including 100%.

    DirectWrite's default small-font hinting uses GDI-compatible rendering at
    100%. Request symmetric antialiasing without grid fitting instead, so CJK
    curves and diagonals do not snap to hard pixel steps. Keep subpixel AA
    available for opaque widget surfaces; Qt handles transparent targets.
    """
    font = (QFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))
            if family == DEFAULT_FONT_FAMILY else QFont(family))
    font.setPixelSize(size)
    font.setStyleStrategy(QFont.PreferAntialias | QFont.ForceOutline)
    font.setHintingPreference(QFont.PreferNoHinting)
    return font


def typography(size=DEFAULT_FONT_SIZE):
    return dict(font_size=size, small_font_size=round(size * 12 / 13),
                section_font_size=round(size * 16 / 13), page_title_font_size=round(size * 20 / 13),
                title_font_size=round(size * 25 / 13),
                indicator_size=max(20, round(size * 20 / 13)))


def indicator_images(c):
    """One antialiased SVG per state; never stack a Qt border around the tick."""
    palette = {key: c[key] for key in ('accent', 'accent_ink', 'control_border', 'disabled', 'field', 'bg')}
    key = hashlib.sha256(json.dumps(palette, sort_keys=True).encode()).hexdigest()[:20]
    folder = data_directory() / 'cache' / 'indicators-v2' / key
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for enabled in ('enabled', 'disabled'):
        for state in ('unchecked', 'checked', 'indeterminate'):
            fill = c['accent'] if enabled == 'enabled' else c['disabled']
            stroke = c['accent_ink'] if enabled == 'enabled' else c['disabled']
            mark = foreground(fill)
            if state == 'unchecked':
                fill = c['field'] if enabled == 'enabled' else c['bg']
                stroke = c['control_border'] if enabled == 'enabled' else c['disabled']
            path = 'M6 12l4 4 8-9' if state == 'checked' else 'M7 12h10'
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
                   f'<rect x="2" y="2" width="20" height="20" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
            if state != 'unchecked':
                svg += f'<path d="{path}" fill="none" stroke="{mark}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
            svg += '</svg>'
            name = enabled + '-' + state
            target = folder / (name + '.svg')
            if not target.is_file():
                with tempfile.NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False) as stream:
                    stream.write(svg.encode())
                    pending = Path(stream.name)
                pending.replace(target)
            result[name] = target.as_posix()
    return result


def stylesheet(c):
    if QApplication.instance() is None:
        return ''  # Importing application modules does not generate user files.
    c = dict(typography(), **c)
    assets = RESOURCE_ROOT / 'assets'
    c['control_height'] = max(20, round(c['font_size'] * 1.5))
    result = (assets / 'material-overrides.qss').read_text(encoding='utf-8') % c
    # Upstream supplies selected/focused table indicators with more specific
    # selectors. Cover those combinations so high contrast ticks also survive
    # a selected row, keyboard focus and disabled download controls.
    images = indicator_images(c)
    for state in ('unchecked', 'checked', 'indeterminate'):
        for enabled in ('enabled', 'disabled'):
            image = 'url("' + images[enabled + '-' + state] + '")'
            selectors = [f'{widget}::indicator:{state}:{enabled}{selected}{focus}{active}'
                         for widget in ('QCheckBox', 'QTableView', 'QTableWidget', 'QListView')
                         for selected in ('', ':selected') for focus in ('', ':focus') for active in ('', ':active')]
            result += '\n' + ', '.join(selectors) + (' { border:0; background:transparent; padding:0; '
                      f'width:{c["indicator_size"]}px; height:{c["indicator_size"]}px; image:{image}; }}')
    return result


class _WindowStyler(QObject):
    """Apply the active sheet to newly shown top-level windows only."""
    def __init__(self, manager):
        super().__init__(manager.app)
        self.manager = manager

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show and isinstance(watched, QWidget) and watched.isWindow():
            self.manager.style_window(watched)
        return False


class ThemeManager(QObject):
    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.preferences = Preferences()
        self.dark = False
        self.tokens = colors()
        self.applied = False
        self._version = 0
        self._stylesheet = ''
        self._styler = _WindowStyler(self)
        app.installEventFilter(self._styler)
        app.styleHints().colorSchemeChanged.connect(self.system_changed)
        app.fontChanged.connect(self.system_font_changed)

    def style_window(self, widget):
        if not isinstance(widget, QWidget) or not widget.isWindow() or not self._stylesheet:
            return
        if getattr(widget, '_lcsc3d_theme_version', None) == self._version:
            return
        root = widget
        while root.parentWidget() is not None:
            root = root.parentWidget()
        if root is not widget and getattr(root, '_lcsc3d_theme_version', None) == self._version:
            return
        widget.setStyleSheet(self._stylesheet)
        widget._lcsc3d_theme_version = self._version

    def _restyle_windows(self):
        if self.app.styleSheet():
            self.app.setStyleSheet('')
        for widget in self.app.topLevelWidgets():
            if widget.parentWidget() is None:
                self.style_window(widget)

    def _apply_app_font(self, font):
        self.app.setFont(font)
        # Item views copy QApplication's class font during construction. Set
        # the default for future views; existing windows refresh their
        # descendants' inherited fonts when their stylesheet is reapplied.
        self.app.setFont(font, 'QAbstractItemView')
        for widget in self.app.topLevelWidgets():
            if widget.parentWidget() is not None:
                continue
            marker = getattr(widget, '_lcsc3d_root_font', None)
            current = widget.font()
            if widget.testAttribute(Qt.WA_SetFont):
                same_family = current.family() == marker.family() if marker is not None else False
                same_size = (current.pixelSize() == marker.pixelSize()
                             and current.pointSize() == marker.pointSize()) if same_family else False
                if not (same_family and same_size):
                    continue
            widget.setFont(QFont(font))
            widget._lcsc3d_root_font = QFont(font)
            widget.setAttribute(Qt.WA_SetFont, False)

    @property
    def stylesheet(self):
        return self._stylesheet

    def system_font_changed(self, _font):
        if (self.applied and self.preferences.font_family == DEFAULT_FONT_FAMILY
                and effective_font_family(DEFAULT_FONT_FAMILY) != self.tokens['font_family']):
            self.apply(self.preferences)

    def system_changed(self, scheme):
        if self.preferences.theme_mode == 'system':
            self.apply(self.preferences, scheme)

    def apply(self, preferences, system_scheme=None):
        self.preferences = preferences
        scheme = self.app.styleHints().colorScheme() if system_scheme is None else system_scheme
        self.dark = preferences.theme_mode == 'dark' or (preferences.theme_mode == 'system' and scheme == Qt.ColorScheme.Dark)
        c = colors(self.dark, preferences.accent_color, preferences.accent_text_color)
        c['font_family'] = effective_font_family(preferences.font_family)
        c.update(typography(preferences.font_size))
        if self.applied and c == self.tokens:
            self.changed.emit()
            return
        first = not self.applied
        previous_font = (self.tokens.get('font_family'), self.tokens.get('font_size'))
        self.tokens = c
        self.applied = True
        font = ui_font(c['font_family'], preferences.font_size)
        if first or previous_font != (c['font_family'], c['font_size']):
            self._apply_app_font(font)
        palette = QPalette()
        roles = {'Window': 'bg', 'WindowText': 'text', 'Base': 'field', 'AlternateBase': 'surface',
                 'ToolTipBase': 'surface', 'ToolTipText': 'text', 'Text': 'text', 'Button': 'surface',
                 'ButtonText': 'text', 'BrightText': 'on_accent', 'Highlight': 'accent',
                 'HighlightedText': 'on_accent', 'Link': 'accent_ink', 'PlaceholderText': 'muted'}
        for role, token in roles.items():
            palette.setColor(getattr(QPalette.ColorRole, role), QColor(c[token]))
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            palette.setColor(QPalette.Disabled, role, QColor(c['disabled']))
        self._stylesheet = material_stylesheet(c) + '\n' + stylesheet(c)
        self._version += 1
        self.app.setPalette(palette)
        # Restyle top-level windows individually: a global application sheet
        # also re-polishes hidden combo popups and costs roughly ten times more.
        self._restyle_windows()
        log_event('INFO', 'appearance.font_applied', font_family=c['font_family'],
                  font_source='system' if preferences.font_family == DEFAULT_FONT_FAMILY else 'custom',
                  resolved_family=QFontInfo(self.app.font()).family(), font_pixel_size=font.pixelSize(),
                  style_strategy=font.styleStrategy().value, hinting=font.hintingPreference().name,
                  platform=self.app.platformName(), screens=[
                      dict(device_pixel_ratio=screen.devicePixelRatio(),
                           logical_dpi=round(screen.logicalDotsPerInch(), 2))
                      for screen in self.app.screens()])
        self.changed.emit()


def theme_manager():
    app = QApplication.instance()
    if not hasattr(app, '_theme_manager'):
        app._theme_manager = ThemeManager(app)
    return app._theme_manager
