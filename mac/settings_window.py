"""Photo Browser for Mac ▸ Settings… (⌘,): sizes — text, tiles, the whole interface (`ui_sizes.py`).

Text and tiles change as the sliders move (through `hooks`); the interface size takes a relaunch, offered at once.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

import ui_sizes


@dataclass
class SettingsHooks:
    text_changed: Callable[[], None]          # the app's font made again at the new size
    tiles_changed: Callable[[], None]         # every grid laid out again
    relaunch: Callable[[], None]              # quits and starts the app again
    hdr_changed: Callable[[], None] = lambda: None     # open viewers follow Settings ▸ HDR
    look_changed: Callable[[], None] = lambda: None    # Liquid Glass on or off: the app's look made again


class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None, hooks: SettingsHooks) -> None:
        super().__init__(parent)
        self.hooks = hooks
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)

        self.text = self._slider(*ui_sizes.TEXT[:2], ui_sizes.text_pct())
        self.text_label = QLabel()
        self.text.valueChanged.connect(self._text_moved)
        self.tiles = self._slider(*ui_sizes.TILES[:2], ui_sizes.tiles_pct())
        self.tiles_label = QLabel()
        self.tiles.valueChanged.connect(self._tiles_moved)
        self.interface = QComboBox()
        for pct in ui_sizes.INTERFACE:
            self.interface.addItem(f"{pct} %" + (" (standard)" if pct == 100 else ""), pct)
        self.interface.setCurrentIndex(ui_sizes.INTERFACE.index(ui_sizes.interface_pct()))
        self.relaunch_btn = QPushButton("Relaunch Now")
        self.relaunch_btn.clicked.connect(hooks.relaunch)
        self.started_at = ui_sizes.launched_pct()
        self.relaunch_btn.setVisible(ui_sizes.interface_pct() != self.started_at)
        self.interface.currentIndexChanged.connect(self._interface_chosen)

        form = QFormLayout()
        form.addRow("Text size:", self._row(self.text, self.text_label))
        form.addRow("Tile size:", self._row(self.tiles, self.tiles_label))
        iface = QHBoxLayout()
        iface.addWidget(self.interface)
        iface.addWidget(self.relaunch_btn)
        iface.addStretch(1)
        holder = QWidget()
        holder.setLayout(iface)
        form.addRow("Interface size:", holder)
        self.hdr = QComboBox()
        for label, mode in (("Toned Down (like Photos)", 1), ("Full HDR (like QuickTime Player)", 2),
                            ("Standard Range", 0)):
            self.hdr.addItem(label, mode)
        import viewer_surface
        self.hdr.setCurrentIndex(self.hdr.findData(viewer_surface.hdr_mode()))
        self.hdr.currentIndexChanged.connect(self._hdr_chosen)
        self.hdr.setToolTip("How bright HDR photos and videos are in the viewer: toned down (the default — "
                            "highlights up to twice as bright as white), the full HDR the screen can show, or "
                            "standard range")
        form.addRow("HDR photos and videos:", self.hdr)
        import glass
        self.glass = QCheckBox("Liquid Glass")
        self.glass.setChecked(glass.on())
        self.glass.setToolTip("Apple's 2025 look: the sidebar as a floating glass panel, related buttons grouped in "
                              "glass capsules, rounder buttons and fields, fewer dividing lines. Off: the look before it.")
        self.glass.toggled.connect(self._glass_chosen)
        form.addRow("Look:", self.glass)
        note = QLabel("Text size changes every word in the app. Tile size changes the thumbnails in every grid, on top "
                      "of each window's own size slider. Interface size makes everything larger or smaller — windows, "
                      "buttons and text — and takes a relaunch. HDR sets how bright HDR photos and videos look in the "
                      "viewer.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        reset = QPushButton("Standard Sizes")
        reset.clicked.connect(self._reset)
        done = QPushButton("Done")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(reset)
        buttons.addStretch(1)
        buttons.addWidget(done)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addLayout(buttons)
        self._text_moved(self.text.value(), apply=False)
        self._tiles_moved(self.tiles.value(), apply=False)

    @staticmethod
    def _slider(lo: int, hi: int, value: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setSingleStep(5)
        s.setPageStep(10)
        s.setValue(value)
        s.setMinimumWidth(240)
        return s

    @staticmethod
    def _row(slider: QSlider, label: QLabel) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(slider, 1)
        label.setMinimumWidth(48)
        h.addWidget(label)
        return w

    def _text_moved(self, v: int, apply: bool = True) -> None:
        v = int(round(v / 5.0) * 5)
        self.text_label.setText(f"{v} %")
        if apply and v != ui_sizes.text_pct():
            ui_sizes.set_value("text", v)
            self.hooks.text_changed()

    def _tiles_moved(self, v: int, apply: bool = True) -> None:
        v = int(round(v / 5.0) * 5)
        self.tiles_label.setText(f"{v} %")
        if apply and v != ui_sizes.tiles_pct():
            ui_sizes.set_value("tiles", v)
            self.hooks.tiles_changed()

    def _interface_chosen(self, _i: int) -> None:
        pct = int(self.interface.currentData())
        ui_sizes.set_value("interface", pct)
        self.relaunch_btn.setVisible(pct != self.started_at)

    def _hdr_chosen(self, _i: int) -> None:
        import app_identity
        app_identity.settings().setValue("viewer/hdr", int(self.hdr.currentData()))
        self.hooks.hdr_changed()

    def _glass_chosen(self, on: bool) -> None:
        import glass
        glass.set_on(on)
        self.hooks.look_changed()

    def _reset(self) -> None:
        self.text.setValue(ui_sizes.TEXT[2])
        self.tiles.setValue(ui_sizes.TILES[2])
        self.interface.setCurrentIndex(ui_sizes.INTERFACE.index(100))
