"""滤镜：LUT 解析与写出、滤镜库导入、卡片与下拉选择浮层、缩略图按需渲染与面板行为。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

from src.application.filter_library import MAX_EXCHANGE_BYTES, FilterImportError, FilterLibrary  # noqa: E402
from src.application.lut_assets import LutAssetStore  # noqa: E402
from src.core.filters.lut import MAX_BYTES, LutError, cube_text, lattice, parse_cube  # noqa: E402
from src.core.tools.filter import FILTER_PARAMETERS  # noqa: E402
from src.ui.panels import filter_panel  # noqa: E402
from src.ui.panels.filter_panel import FilterPanel, _safe_filename  # noqa: E402
from src.ui.services import filter_controller  # noqa: E402
from src.ui.services.filter_controller import NONE  # noqa: E402
from src.ui.theme import ThemeManager  # noqa: E402
from src.ui.widgets import preview_card  # noqa: E402
from src.ui.widgets.chip import Chip, ChipGroup  # noqa: E402
from src.ui.widgets.filter_browser import FilterBrowser  # noqa: E402
from src.ui.widgets.preview_card import PreviewCard  # noqa: E402
from src.ui.widgets.parameter_row import ParameterRow, ParameterSpec  # noqa: E402
from tests.support import wait_until  # noqa: E402

STRENGTH_SPEC = ParameterSpec("strength", "", "Strength", 0, 100, 100, "int")


@pytest.fixture
def theme():
    app = QApplication.instance() or QApplication([])
    previous = app.styleSheet(), app.property("ops.theme")
    ThemeManager().apply("dark")
    yield app
    app.setStyleSheet(previous[0])
    app.setProperty("ops.theme", previous[1])


def _sample_cube(title="Sample"):
    return cube_text(lattice(2), title).encode("utf-8")


def _sample_photo(tmp_path: Path, name="photo.png") -> str:
    path = tmp_path / name
    Image.new("RGB", (64, 48), (120, 150, 180)).save(path)
    return str(path)


def test_parse_cube_checks_domain_values_and_sanitizes_title():
    table = lattice(2)
    text = cube_text(table, 'Warm "Film"\nLine 2')
    assert text.splitlines()[0] == "TITLE \"Warm 'Film' Line 2\""
    parsed = parse_cube(text.encode("utf-8"))
    assert parsed.shape == (2, 2, 2, 3) and np.allclose(parsed, table)

    body = "\n".join(text.splitlines()[1:])
    with pytest.raises(LutError, match=r"^filter\.import\.domain$"):
        parse_cube(f"DOMAIN_MIN 0.1 0.0 0.0\n{body}")
    with pytest.raises(LutError, match=r"^filter\.import\.invalid$"):
        parse_cube(f"DOMAIN_MIN bad 0.0 0.0\n{body}")
    with pytest.raises(LutError, match=r"^filter\.import\.invalid$"):
        parse_cube("LUT_3D_SIZE 2\n" + "0.0 0.0 0.0\n" * 7 + "0.0 0.0x 0.0\n")
    with pytest.raises(LutError, match=r"^filter\.import\.values$"):
        parse_cube("LUT_3D_SIZE 2\n" + "0.0 0.0 0.0\n" * 7 + "0.0 -inf 0.0\n")


def test_filter_library_import_handles_bom_long_names_and_write_errors(tmp_path, monkeypatch):
    luts = LutAssetStore(tmp_path / "luts", tmp_path / "builtin_luts")
    library = FilterLibrary(luts, tmp_path / "filters", tmp_path / "builtin_filters")

    long_cube = tmp_path / ("a" * 210 + ".cube")
    long_cube.write_bytes(_sample_cube("Long"))
    imported_cube = library.import_file(long_cube)
    assert len(imported_cube.name) == 200 and imported_cube.settings["lut"]

    bom_filter = tmp_path / "bom.opsfilter"
    payload = {"format": "ops-filter", "version": 1, "name": "Warm BOM", "category": "Retro",
               "settings": {"strength": 80, "grain": 15}, "cube": _sample_cube("Warm").decode("utf-8")}
    bom_filter.write_bytes(json.dumps(payload).encode("utf-8-sig"))
    imported_ops = library.import_file(bom_filter)
    assert imported_ops.name == "Warm BOM" and imported_ops.category == "Retro" and imported_ops.settings["grain"] == 15

    bad_cube_field = tmp_path / "bad_cube.opsfilter"
    bad_cube_field.write_text(json.dumps({**payload, "cube": 123}), encoding="utf-8")
    with pytest.raises(FilterImportError, match=r"^filter\.import\.format$"):
        library.import_file(bad_cube_field)

    monkeypatch.setattr(luts, "put", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(FilterImportError, match=r"^filter\.import\.unreadable$"):
        library.import_file(bom_filter)

    big_cube = tmp_path / "big.cube"
    big_cube.write_bytes(b"")
    real_stat = Path.stat
    monkeypatch.setattr(Path, "stat", lambda self, *a, **kw: type("S", (), {"st_size": MAX_BYTES + 1})()
                        if self == big_cube else real_stat(self, *a, **kw))
    with pytest.raises(FilterImportError, match=r"^filter\.import\.too_large$"):
        library.import_file(big_cube)

    big_ops = tmp_path / "big.opsfilter"
    big_ops.write_bytes(b"")
    monkeypatch.setattr(Path, "stat", lambda self, *a, **kw: type("S", (), {"st_size": MAX_EXCHANGE_BYTES + 1})()
                        if self == big_ops else real_stat(self, *a, **kw))
    with pytest.raises(FilterImportError, match=r"^filter\.import\.file_too_large$"):
        library.import_file(big_ops)


def test_filter_card_does_not_toggle_on_strength_clicks_and_handles_long_category(theme, monkeypatch):
    strength = ParameterRow(STRENGTH_SPEC, "Strength")
    strength.set_inline()
    card = PreviewCard(strength)
    card.resize(256, card.height())
    card.set_content(None, "Portra 400", "Very Long Custom Photography Category Name", True)
    card.show()
    QApplication.processEvents()

    toggles = []
    card.clicked.connect(lambda checked: toggles.append(checked))
    strength.set_value(50)

    label_pos = strength._label.mapTo(card, strength._label.rect().center())
    assert not card.hitButton(label_pos)
    QTest.mouseClick(strength._label, Qt.MouseButton.LeftButton)
    QTest.mouseDClick(strength._label, Qt.MouseButton.LeftButton)
    assert strength.value() == 100 and toggles == []

    header_pos = QPoint(card.width() // 2, 16)
    assert card.hitButton(header_pos)
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=header_pos)
    assert toggles == [True]

    drawn = []
    original_draw_text = preview_card._draw_text

    def record_draw(painter, rect, text, alignment=Qt.AlignmentFlag.AlignLeft):
        drawn.append((text, rect.width()))
        return original_draw_text(painter, rect, text, alignment)

    monkeypatch.setattr(preview_card, "_draw_text", record_draw)
    card.grab()
    assert drawn[0][0] == "Portra 400" and drawn[0][1] > 40
    assert drawn[1][0] == "Very Long Custom Photography Category Name" and drawn[1][1] > 0
    card.close()


def test_filter_browser_scrollbar_wheel_keyboard_and_double_click(theme):
    scroll = QScrollArea()
    scroll.resize(300, 420)
    scroll.setWidgetResizable(True)
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(12, 12, 12, 12)
    strength = ParameterRow(STRENGTH_SPEC, "Strength")
    strength.set_inline()
    card = PreviewCard(strength, host)
    layout.addWidget(card)
    spacer = QWidget(host)
    spacer.setMinimumHeight(460)
    layout.addWidget(spacer)
    scroll.setWidget(host)

    browser = FilterBrowser(host, lambda _entry_id: None)
    browser.set_categories([("all", "All"), ("builtin", "Built-in")], "all")
    browser.set_tiles([(f"f{i}", f"Filter {i}") for i in range(8)])
    scroll.show()
    QApplication.processEvents()

    browser.place(card.geometry(), scroll.viewport().height() - 12)
    browser.show()
    QApplication.processEvents()
    assert browser._bar.isHidden()

    wheel = QWheelEvent(QPointF(20, 120), QPointF(20, 120), QPoint(0, 0), QPoint(0, -120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(browser, wheel)
    assert wheel.isAccepted() and scroll.verticalScrollBar().value() == 0

    picked, dismissed, resized = [], [], []
    browser.picked.connect(picked.append)
    browser.dismissed.connect(lambda: dismissed.append(True))
    browser.viewport_resized.connect(lambda: resized.append(True))

    scroll.resize(300, 320)
    QApplication.processEvents()
    assert resized

    scroll.activateWindow()
    browser.tiles.setFocus()
    browser.tiles.setCurrentRow(2)
    QApplication.processEvents()
    QApplication.sendEvent(browser.tiles, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    assert picked == ["f2"] and dismissed == []

    browser.tiles.itemDoubleClicked.emit(browser.tiles.item(3))
    assert picked == ["f2", "f3"] and dismissed == [True]

    browser.set_tiles([(f"f{i}", f"Filter {i}") for i in range(24)])
    browser.place(card.geometry(), scroll.viewport().height() - 12)
    QApplication.processEvents()
    assert browser._bar.isVisible()

    browser.place(card.geometry(), card.y() - 20)
    assert browser.height() >= card.height()

    browser.hide()
    scroll.close()


def test_chip_escapes_ampersand_in_labels(theme):
    chip = Chip("Black & White", checkable=True)
    assert chip.text() == "Black && White"
    group = ChipGroup()
    group.set_items([("bw", "Black & White")])
    assert group.chip("bw").text() == "Black && White"
    group.set_text("bw", "Film & Grain")
    assert group.chip("bw").text() == "Film && Grain"


def test_filter_panel_preloads_first_thumbnails_import_category_and_balance_card(tmp_path, monkeypatch, theme):
    photo = _sample_photo(tmp_path)
    luts = LutAssetStore(tmp_path / "luts", tmp_path / "builtin_luts")
    library = FilterLibrary(luts, tmp_path / "filters", tmp_path / "builtin_filters")
    cube_a = _sample_cube("A")
    cube_b = _sample_cube("B")
    lut_a = luts.put(cube_a)
    lut_b = luts.put(cube_b)
    entry_a = library.add("Alpha", "", {"strength": 100, "lut": lut_a})
    entry_b = library.add("Beta", "", {"strength": 100, "lut": lut_b})

    panel = FilterPanel(photo, external_preview=True)
    panel.controller.library = library
    panel.controller.luts = luts
    panel.controller._timer.setInterval(10)
    panel.controller._entries = None
    panel._populate()

    base_image = Image.new("RGB", (64, 48), (110, 120, 130))
    panel.controller.base_source = lambda: (("session-1", "hash-1"), lambda _size, _cancelled: base_image.copy())

    # 窗口收着时只提前算最上面的几个：这里只留一个，第二个要等展开
    monkeypatch.setattr(filter_panel, "_PRELOADED", 1)
    panel.resize(300, 480)
    panel.show()
    panel.restore_params({**FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version), "lut": lut_a, "balance": 20})
    QApplication.processEvents()

    assert panel._cards[0][0].is_expanded()
    assert not panel._browser.isVisible()
    wait_until(lambda: panel.controller.thumbnail(entry_a.entry_id) is not None and not panel.controller._busy,
               "卡片缩略图完成")
    assert panel.controller.thumbnail(NONE) is not None
    assert panel.controller.thumbnail(entry_b.entry_id) is None

    panel._set_browser_open(True)
    wait_until(lambda: panel.controller.thumbnail(entry_b.entry_id) is not None, "展开后补算列表缩略图")

    new_cube = tmp_path / "gamma.cube"
    new_cube.write_bytes(_sample_cube("Gamma"))
    # 添加一个其它分类后切到该分类，验证导入会切到新滤镜可见的分类
    library.add("Tagged", "Custom", {"strength": 100, "lut": lut_a})
    panel.controller._changed()
    panel._browser.set_category("user:Custom")
    panel._populate()
    assert panel._browser.category() == "user:Custom"

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_args, **_kwargs: ([str(new_cube)], ""))
    panel._on_import()
    assert panel._browser.category() == "mine"
    assert any(panel._browser.tiles.item(i).text() == "gamma" for i in range(panel._browser.tiles.count()))

    assert _safe_filename('Day/Night: 16*9?') == "Day_Night_ 16_9_"
    assert _safe_filename("...") == "filter"

    panel.cleanup()
    assert panel.controller._pool is None
    panel.close()


def test_filter_controller_skips_render_when_cancelled_in_flight(tmp_path, monkeypatch, theme):
    from threading import Event

    photo = _sample_photo(tmp_path)
    luts = LutAssetStore(tmp_path / "luts", tmp_path / "builtin_luts")
    library = FilterLibrary(luts, tmp_path / "filters", tmp_path / "builtin_filters")
    library.add("Only", "", {"strength": 100, "grain": 10})

    panel = FilterPanel(photo, external_preview=True)
    panel.controller.library = library
    panel.controller.luts = luts
    panel.controller._entries = None
    panel.controller._timer.setInterval(10)
    panel.show()

    entered, release, rendered = Event(), Event(), []
    original_render = filter_controller._render
    monkeypatch.setattr(filter_controller, "_render", lambda *args, **kwargs: (rendered.append(args[1]), original_render(*args, **kwargs))[1])

    def slow_fetch(_size, cancelled):
        entered.set()
        release.wait(5)
        return Image.new("RGB", (32, 32), (80, 90, 100))

    panel.controller.base_source = lambda: (("session-1", "hash-1"), slow_fetch)
    panel.controller._start()
    assert entered.wait(5)
    panel.controller.cancel()
    pool = panel.controller._pool
    release.set()
    pool.shutdown(wait=True)  # 等后台那一张走完，再看它有没有接着渲染
    assert rendered == []
    panel.cleanup()
    panel.close()


def test_filter_controller_recovers_after_unexpected_thumbnail_error(tmp_path, theme):
    luts = LutAssetStore(tmp_path / "luts", tmp_path / "builtin_luts")
    library = FilterLibrary(luts, tmp_path / "filters", tmp_path / "builtin_filters")
    entry = library.add("Only", "", {"strength": 100, "grain": 10})

    panel = FilterPanel(_sample_photo(tmp_path), external_preview=True)
    panel.controller.library = library
    panel.controller.luts = luts
    panel.controller._timer.setInterval(10)
    panel.controller._entries = None
    panel._populate()
    calls = []

    def fetch(_size, _cancelled):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("render failed once")
        return Image.new("RGB", (32, 32), (80, 90, 100))

    panel.controller.base_source = lambda: (("session-1", "hash-1"), fetch)
    panel.show()
    wait_until(lambda: calls and not panel.controller._busy, "出错的一次结束")
    panel.controller.refresh()
    wait_until(lambda: panel.controller.thumbnail(entry.entry_id) is not None, "再次刷新后算出缩略图")
    panel.cleanup()
    panel.close()
