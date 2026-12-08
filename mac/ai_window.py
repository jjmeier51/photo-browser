"""Edit with AI and Create with AI in Photo Browser for Mac — the iPhone app's screens
(`AIEditView`, `AICreateView`, `AIResultsView`, `AstriaBrowserView`) on the Mac; astria.py does the talking.

- **Edit with AI** (right-click a photo) / **Create with AI** (right-click a folder): the prompt (with an
  optional negative prompt, the prompting reminder, the two reusable prompts, and the prompt history with
  hearts), the model and up to ten of your own tunes (only the ones that can run on that model), reference
  photos (up to the model's limit — any photos on the Mac or the drive), resolution (1K/2K/4K; Seedream 5.5 and 5.0
  Pro are 2K), dimensions (Original keeps the photo's shape) and how many. Everything is remembered for next
  time, per flow. Generate closes the form and opens the job's window.
- **A job's window** shows where it's at ("2 of 4 ready…"), then the results: each one kept unless clicked
  (a click marks it to throw away), double-click to see it full size. **Save** puts the kept ones in the
  "AI" folder beside the photo (an edit: with its EXIF, place and date, and its tags) or in the folder's
  "AI" folder (a creation) **and closes the window** (what was saved is said on the main window's status line;
  it stays only when something couldn't be saved). **Run Again** opens the form as it was and closes the results
  too — kept results not yet saved are asked about once ("Do this every time" remembers the answer). Closing
  with results unsaved asks first.
  A job cut short by quitting is finished the next time Photo Browser for Mac's AI is used (its images go straight
  to the folder).
- **The Astria.ai Browser** is its own module now — `astria_browser.py`.

Without an API key every window says so and takes one (kept in the Mac's Keychain); **Astria Settings…**
changes the key, the default model and the models' tune ids.
"""
from __future__ import annotations

import hashlib
import io
import os
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (QBuffer, QByteArray, QIODevice, QObject, QPoint, QRect, QRectF, QSettings, QSize, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QImage, QImageReader,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget)

import astria as A
from duplicates_window import FlowLayout
import app_identity

CLIENT: Callable[[], A.Client] = lambda: A.Client()          # tests hand in a client on a fake Astria
LANES = 4                     # generations sent to Astria at once (a batch of photos takes turns)
BATCH_ASK = 20                # a batch that would be more generations than this is confirmed first
BATCH_SHOWN = 7               # photos of a batch pictured in the form (the rest are counted)


@dataclass
class AIHooks:
    tags_of: Callable[[str], list[str]] | None = None
    carry_tags: Callable[[list[tuple[str, str]]], None] | None = None   # [(original, new)]
    reveal: Callable[[str], None] | None = None
    view: Callable[[list[str], str], None] | None = None
    review: Callable[[list[str], str, object], object] | None = None    # (files, start, media_viewer.Review) → the viewer
    keep_open: Callable[[QWidget], None] | None = None                  # Photo Browser for Mac holds the window
    add_tags: Callable[[list[str], list[str]], None] | None = None      # (files, tags): tag them
    create: Callable[[dict], None] | None = None                        # open Create with AI filled in
    current_folder: Callable[[], str] | None = None                     # the folder Photo Browser for Mac is showing now
    note: Callable[[str], None] | None = None                           # a line on the main window's status line


def _seg(parent: QWidget, options: list[str], current: str) -> tuple[QWidget, QButtonGroup]:
    box = QWidget(parent)
    h = QHBoxLayout(box)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(4)
    group = QButtonGroup(box)
    for i, o in enumerate(options):
        b = QToolButton()
        b.setObjectName("AISeg")
        b.setText(o)
        b.setCheckable(True)
        b.setChecked(o == current)
        group.addButton(b, i)
        h.addWidget(b)
    h.addStretch(1)
    if group.checkedButton() is None and group.buttons():
        group.buttons()[0].setChecked(True)
    return box, group


def _checked(group: QButtonGroup) -> str:
    b = group.checkedButton()
    return b.text() if b else ""


def _small(text: str, wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("SheetSub")
    lab.setWordWrap(wrap)
    return lab


BIG_PICTURES_MB = 4096           # Qt's own ceiling on a decoded picture is 256 MB — under an 8K result's size


def allow_big_pictures() -> None:
    """Lets Qt decode very large pictures. By default it refuses any that would take over 256 MB once decoded —
    which a 4K result enlarged 2× (11008 × 6144) does — and hands back nothing, with no error: a blank tile."""
    try:
        if 0 < QImageReader.allocationLimit() < BIG_PICTURES_MB:
            QImageReader.setAllocationLimit(BIG_PICTURES_MB)
    except (AttributeError, TypeError):
        pass                                   # an older Qt has no such ceiling


def decode_picture(data: bytes, max_side: int = 0) -> tuple[QImage, QSize]:
    """(the picture, its own size in pixels) from a result's bytes — upright, and when `max_side` is given read
    *at about that size* rather than whole (a JPEG is decoded small, in a fraction of the time and memory: what a
    thumbnail of an 8K picture needs). Qt first; Pillow when Qt can't (a kind it has no reader for, or one it still
    refuses). A null image when neither can — safe on any thread."""
    allow_big_pictures()
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buf)
    reader.setAutoTransform(True)
    full = reader.size()
    if max_side and full.isValid() and max(full.width(), full.height()) > max_side:
        reader.setScaledSize(full.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    img = reader.read()
    if not img.isNull():
        try:
            turned = bool(reader.transformation().value & 4)                # a quarter turn: the size as it's shown
        except (AttributeError, TypeError):
            turned = False
        if full.isValid() and turned:
            full = full.transposed()
        return img, full if full.isValid() else img.size()
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            size = QSize(*im.size)
            if max_side and max(im.size) > max_side:
                im.thumbnail((max_side, max_side))
            im = im.convert("RGBA")
            raw = im.tobytes()
            return QImage(raw, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy(), size
    except Exception:  # noqa: BLE001 — not a picture anything here can read
        return QImage(), QSize()


def _thumb_image(data: bytes, side: int) -> QImage:
    img, _size = decode_picture(data, side * 2)
    if img.isNull():
        return img
    return img.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _thumb_of(data: bytes, side: int) -> QPixmap | None:
    img = _thumb_image(data, side)
    return None if img.isNull() else QPixmap.fromImage(img)


_THUMBS_POOL: ThreadPoolExecutor | None = None


def _thumbs_pool() -> ThreadPoolExecutor:
    global _THUMBS_POOL
    if _THUMBS_POOL is None:
        _THUMBS_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ai-thumb")
    return _THUMBS_POOL


def _style(theme) -> str:
    t = theme
    return f"""
        QToolButton#AISeg {{ border: 1px solid {t.button_border}; border-radius: 11px; padding: 3px 11px;
                             background: {t.button}; }}
        QToolButton#AISeg:checked {{ background: {t.accent}; color: white; border-color: {t.accent}; }}
        QToolButton#AISeg:disabled {{ color: {t.tertiary}; }}
        QPlainTextEdit#AIPrompt {{ font-family: -apple-system, "Helvetica Neue", sans-serif; font-size: 13px;
                                   color: {t.text}; background: {t.content}; border: 1px solid {t.button_border};
                                   border-radius: 7px; padding: 4px; }}
        QFrame#AICard {{ background: {t.panel}; border: 1px solid {t.border}; border-radius: 10px; }}
        QScrollArea#AIScroll, QWidget#AIBody {{ background: {t.content}; border: none; }}
        #AIBar {{ background: {t.header}; border-top: 1px solid {t.border}; }}
        QLabel#AIHead {{ font-weight: 600; margin-top: 6px; }}
    """


# ----------------------------------------------------------------------------- the key

class KeyRow(QFrame):
    """The API key, asked for in place when there isn't one."""
    saved = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("AICard")
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.addWidget(QLabel("Astria isn't set up on this Mac yet."))
        v.addWidget(_small("Paste your astria.ai API key (Account ▸ API). It's kept in the Mac's Keychain, and "
                           "nothing goes to Astria until you press Generate or open the browser."))
        row = QHBoxLayout()
        self.field = QLineEdit()
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("API key")
        row.addWidget(self.field, 1)
        go = QPushButton("Save Key")
        go.setObjectName("Primary")
        go.clicked.connect(self._save)
        row.addWidget(go)
        link = QPushButton("Get a Key…")
        link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://www.astria.ai/users/edit#api")))
        row.addWidget(link)
        v.addLayout(row)

    def _save(self) -> None:
        if self.field.text().strip():
            A.set_key(self.field.text())
            self.saved.emit()


class SettingsDialog(QDialog):
    """Astria Settings…: the key, the default model, each model's tune id."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        _door()
        self.setWindowTitle("Astria Settings")
        v = QVBoxLayout(self)
        form = QFormLayout()
        self.key = QLineEdit(A.get_key())
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API key", self.key)
        self.model = QComboBox()
        self.model.addItems(A.PARTNER_MODELS)
        self.model.setCurrentText(A.default_model())
        form.addRow("Default model", self.model)
        self.ids: dict[str, QSpinBox] = {}
        for m in A.MODELS:
            sb = QSpinBox()
            sb.setRange(1, 99_999_999)
            sb.setValue(A.tune_id(m))
            self.ids[m] = sb
            form.addRow(f"{m} tune" if m != "Flux" else "Flux (base) tune", sb)
        v.addLayout(form)
        v.addWidget(_small("Tune ids are Astria's gallery models; change one only if Astria moves a model."))
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMinimumHeight(150)
        self.report.hide()
        v.addWidget(self.report)
        row = QHBoxLayout()
        self.check_btn = QPushButton("Check Connection")
        self.check_btn.setToolTip("Asks Astria one small question both ways the app can reach it, and says what "
                                  "came back — nothing is created")
        self.check_btn.clicked.connect(self._check)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.report.toPlainText()))
        self.copy_btn.hide()
        self.checked.connect(self._checked_now)
        row.addWidget(self.check_btn)
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Save")
        ok.setObjectName("Primary")
        ok.clicked.connect(self._save)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)

    checked = Signal(list)

    def _check(self) -> None:
        """Check Connection: off the window's thread (two requests, up to 30 s each), with the key as typed."""
        self.check_btn.setEnabled(False)
        self.report.show()
        self.report.setPlainText("Asking Astria…")
        key = self.key.text().strip()

        def work() -> None:
            try:
                lines = A.check_connection(key)
            except Exception as e:  # noqa: BLE001 — the check must always say something
                lines = [f"The check itself failed: {type(e).__name__}: {e}"]
            try:
                self.checked.emit(lines)
            except RuntimeError:
                pass                                         # the dialog was closed meanwhile
        threading.Thread(target=work, daemon=True).start()

    def _checked_now(self, lines: list) -> None:
        self.report.setPlainText("\n".join(lines))
        self.check_btn.setEnabled(True)
        self.copy_btn.show()

    def _save(self) -> None:
        if self.key.text().strip() != A.get_key():
            A.set_key(self.key.text())
        A.store().set("default_model", self.model.currentText())
        for m, sb in self.ids.items():
            A.set_tune_id(m, sb.value())
        self.accept()


# ----------------------------------------------------------------------------- jobs

@dataclass
class Job:
    id: str
    mode: str                                      # "edit" | "create"
    prompt: str                                    # as sent (negative included)
    model_label: str
    gen: A.Generation
    count: int
    aspect: str | None
    resolution: str | None
    source: str = ""                               # an edit's photo
    folder: str = ""                               # a creation's folder
    references: list[str] = field(default_factory=list)
    settings: dict = field(default_factory=dict)   # the form, for Run Again
    upscale: bool = False                          # "Upscale results 2×": each result enlarged (Lanczos) as it arrives
    bulk: bool = False                             # one of several photos sent with the same prompt (a batch run)
    images: list[bytes] = field(default_factory=list)
    error: A.AIError | None = None
    note: str = ""
    done: bool = False


def said_prompt(job: "Job") -> str:
    """The prompt as the person typed it — what's written into a saved result's metadata ("AI-generated · Prompt:
    …", as the iPhone app writes it). The text as sent (model prefix, negative prompt) only when the form's isn't
    there."""
    return str(job.settings.get("prompt") or "").strip() or job.prompt


def _picture_ext(data: bytes) -> str:
    """The extension a result's bytes call for — the editor saves an edit in the photo's own format."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1"):
        return ".heic"
    if data[4:12] == b"ftypavif":
        return ".avif"
    return ".jpg"


def _tag_upscaled(hooks, job: "Job", paths: list[str]) -> None:
    """Results enlarged by "Upscale results 2×" get the "upscaled" tag once they're files — as everything the app
    upscales does."""
    if job.upscale and paths and getattr(hooks, "add_tags", None) is not None:
        try:
            hooks.add_tags(list(paths), ["upscaled"])
        except Exception:  # noqa: BLE001 — a tag that couldn't be written never loses a saved picture
            pass


class Jobs(QObject):
    """Every AI job of this run (one thread each), and the jobs a quit cut short."""
    progress = Signal(str, str)                    # job id, what's happening
    finished = Signal(str)                         # job id
    recovered = Signal(str)                        # a sentence: what was finished from last time

    def __init__(self) -> None:
        super().__init__()
        self.jobs: dict[str, Job] = {}
        self.resumed = False
        self._lanes = threading.BoundedSemaphore(LANES)

    def start(self, job: Job) -> None:
        self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        self.resume()

    def _run(self, job: Job) -> None:
        """One job, start to finish — at most LANES at a time (a batch of photos queues behind them)."""
        if not self._lanes.acquire(blocking=False):
            self.progress.emit(job.id, "Waiting its turn…")
            self._lanes.acquire()
        try:
            self._generate(job)
        finally:
            self._lanes.release()
        job.done = True
        self.finished.emit(job.id)

    def _generate(self, job: Job) -> None:
        client = CLIENT()
        try:
            image, w, h = None, None, None
            if job.mode == "edit":
                self.progress.emit(job.id, "Preparing the photo…")
                up = 1024 if job.resolution == "1K" else 2048
                image, w, h = A.upload_jpeg(job.source, up)
            refs = []
            if job.references:
                self.progress.emit(job.id, f"Preparing {len(job.references)} reference photo"
                                   f"{'s' if len(job.references) != 1 else ''} on Astria…")
                for p in job.references:
                    try:
                        refs.append(A.reference(p))
                    except (OSError, A.AIError):
                        pass
            self.progress.emit(job.id, "Sending to Astria…")

            def on_prompt(pid: int) -> None:
                A.note_pending({"job": job.id, "prompt_id": pid, "tune": job.gen.tune_id, "count": job.count,
                                "source": job.source, "folder": job.folder, "model": job.model_label,
                                "prompt": job.prompt, "said": said_prompt(job), "started": time.time(),
                                "upscale": job.upscale})
                if job.bulk:
                    A.note_bulk(pid)                 # (the Astria.ai Browser can leave a batch's prompts out)

            def beat(ready: int, want: int | None) -> None:
                self.progress.emit(job.id, f"Astria is working on it — {ready} of {want or job.count} ready…"
                                   if ready else "Astria is working on it…")

            def note(text: str) -> None:
                job.note = text
            job.images = client.generate(job.gen.tune_id, job.prompt, image, job.count, w, h, job.aspect,
                                         job.resolution, job.gen.token, refs, on_prompt, beat, note,
                                         wait=lambda text: self.progress.emit(job.id, text))
            short = len(job.images) < job.count
            if job.upscale and job.images:
                missed = 0
                for i, data in enumerate(job.images):
                    self.progress.emit(job.id, f"Enlarging the results 2× — {i + 1} of {len(job.images)}…")
                    try:
                        job.images[i] = A.upscale_2x(data)
                    except Exception:  # noqa: BLE001 — a result that can't be enlarged is kept as it came
                        missed += 1
                if missed:
                    job.note = (job.note + " " if job.note else "") + \
                        f"{missed} result{'s' if missed != 1 else ''} couldn't be enlarged and came as Astria made " \
                        f"{'them' if missed != 1 else 'it'}."
            if short:
                job.note = (job.note + " " if job.note else "") + \
                    f"Astria returned {len(job.images)} of {job.count} images."
        except A.AIError as e:
            job.error = e
            if not e.recoverable:
                A.drop_pending(job.id)
        except Exception as e:  # noqa: BLE001 — anything else reads as a refusal, never a crash
            job.error = A.AIError("server", str(e))
            A.drop_pending(job.id)

    def resume(self) -> None:
        """Once a run: finish what a quit cut short (quietly; only saves are reported)."""
        if self.resumed:
            return
        self.resumed = True
        busy = set(self.jobs)

        def work() -> None:
            try:
                done = A.resume_pending(CLIENT(), busy)
            except Exception:  # noqa: BLE001
                return
            saved = sum(len(s) for _j, s in done)
            if saved:
                self.recovered.emit(f"Saved {saved} AI image{'s' if saved != 1 else ''} from a generation that "
                                    "was still running when Photo Browser for Mac last closed.")
        threading.Thread(target=work, daemon=True).start()


_JOBS: Jobs | None = None


def jobs() -> Jobs:
    global _JOBS
    _door()
    if _JOBS is None:
        _JOBS = Jobs()
    return _JOBS


def _door() -> None:
    """The browser-window way to Astria (astria_door.py), made ready on the window's thread — for when Cloudflare
    checks the network's address and only the person can answer. Costs nothing until it's needed."""
    try:
        import astria_door
        astria_door.ensure()
    except Exception:  # noqa: BLE001 — no web engine in this run: the two direct ways remain
        pass


# ----------------------------------------------------------------------------- the form

class _TunesLoader(QObject):
    loaded = Signal(object)


class RequestWindow(QWidget):
    """Edit with AI (a photo) or Create with AI (a folder)."""

    def __init__(self, mode: str, target: str, hooks: AIHooks, theme, parent=None,
                 settings: dict | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # Edit with AI takes one photo or several: the same prompt and settings go to each (a job a photo), and
        # the results come back together in one window (BatchResultsWindow).
        self.targets = [target] if isinstance(target, str) else list(target)
        target = self.targets[0]
        self.mode, self.target, self.hooks, self.theme = mode, target, hooks, theme
        self.all_tunes: list[A.Tune] = []
        self.picked_tunes: list[int] = []
        self.refs: list[str] = []
        self.setWindowTitle(("Edit with AI" if len(self.targets) == 1 else f"Edit {len(self.targets)} Photos with AI")
                            if mode == "edit" else "Create with AI")
        self.setStyleSheet(_style(theme))
        self.resize(640, 860)
        s = settings or A.store().get(f"run_{mode}", {}) or {}
        self._build(s)
        self._load_tunes()

    # -- layout
    def _build(self, s: dict) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("AIScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("AIBody")
        v = QVBoxLayout(body)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)
        head = QHBoxLayout()
        many = self.mode == "edit" and len(self.targets) > 1
        title = QLabel((f"Edit {len(self.targets)} Photos with AI" if many else "Edit with AI")
                       if self.mode == "edit" else "Create with AI")
        title.setObjectName("SheetTitle")
        head.addWidget(title, 1)
        gear = QPushButton("Astria Settings…")
        gear.clicked.connect(self._settings)
        head.addWidget(gear)
        v.addLayout(head)
        if many:
            strip = QHBoxLayout()
            strip.setSpacing(6)
            self.previews: list[QLabel] = []
            for _p in self.targets[:BATCH_SHOWN]:
                lab = QLabel()
                lab.setFixedSize(64, 64)
                lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
                strip.addWidget(lab)
                self.previews.append(lab)
            if len(self.targets) > BATCH_SHOWN:
                strip.addWidget(_small(f"+{len(self.targets) - BATCH_SHOWN} more", wrap=False))
            strip.addStretch(1)
            v.addLayout(strip)
            v.addWidget(_small(f"The same prompt goes to each of the {len(self.targets)} photos, and the results "
                               "come back together in one window. Each photo's results are saved into an “AI” "
                               "folder beside it, with its date, place and tags."))
            QTimer.singleShot(0, self._load_preview)
        elif self.mode == "edit":
            row = QHBoxLayout()
            self.preview = QLabel()
            self.preview.setFixedSize(96, 96)
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(self.preview)
            row.addWidget(_small(f"“{os.path.basename(self.target)}” — the results go into an “AI” folder beside "
                                 "it, with its date, place and tags."), 1)
            v.addLayout(row)
            QTimer.singleShot(0, self._load_preview)
        else:
            v.addWidget(_small(f"Into an “AI” folder in “{os.path.basename(self.target) or self.target}”."))
        self.key_row = KeyRow()
        self.key_row.saved.connect(self._key_saved)
        self.key_row.setVisible(not A.get_key())
        v.addWidget(self.key_row)
        v.addWidget(self._head(("What would you like to change in every photo?" if many else
                                "What would you like to change?") if self.mode == "edit" else "Describe the image"))
        self.prompt = QPlainTextEdit(s.get("prompt", ""))
        self.prompt.setObjectName("AIPrompt")
        self.prompt.setPlaceholderText("e.g. make the sky a sunset, remove the sign…" if self.mode == "edit"
                                       else "e.g. a woman on a balcony in Positano at golden hour, film photo…")
        self.prompt.setFixedHeight(96)
        self.prompt.textChanged.connect(self._update)
        v.addWidget(self.prompt)
        neg = QHBoxLayout()
        self.neg_on = QCheckBox("Negative prompt")
        self.neg_on.setChecked(bool(s.get("negative_on")))
        self.neg = QLineEdit(s.get("negative", ""))
        self.neg.setPlaceholderText("what to leave out — sent as “Negative Prompt: …” in the text")
        self.neg.setEnabled(self.neg_on.isChecked())
        self.neg_on.toggled.connect(self.neg.setEnabled)
        neg.addWidget(self.neg_on)
        neg.addWidget(self.neg, 1)
        v.addLayout(neg)
        v.addWidget(_small("💡 " + A.PROMPTING_REMINDER))
        v.addWidget(self._head("Reusable prompts"))
        for p in A.REUSABLE_PROMPTS:
            row = QHBoxLayout()
            lab = _small(p[:110] + ("…" if len(p) > 110 else ""), wrap=True)
            lab.setToolTip(p)
            row.addWidget(lab, 1)
            use = QPushButton("Use")
            use.clicked.connect(lambda _=False, p=p: self.prompt.setPlainText(p))
            copy = QPushButton("Copy")
            copy.clicked.connect(lambda _=False, p=p: QGuiApplication.clipboard().setText(p))
            row.addWidget(use)
            row.addWidget(copy)
            v.addLayout(row)
        hist_head = QHBoxLayout()
        self.hist_title = self._head("Recent prompts")
        hist_head.addWidget(self.hist_title, 1)
        self.hist_mode, self.hist_group = _seg(self, ["All", "♥ Favorites"], "All")
        self.hist_group.idClicked.connect(lambda _i: self._fill_history())
        hist_head.addWidget(self.hist_mode)
        v.addLayout(hist_head)
        self.history = QListWidget()
        self.history.setFixedHeight(120)
        self.history.itemDoubleClicked.connect(lambda it: self.prompt.setPlainText(it.data(Qt.ItemDataRole.UserRole)))
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._history_menu)
        v.addWidget(self.history)
        self.hist_hint = _small("Double-click a prompt to use it; right-click to ♥ it (hearted prompts are kept).")
        v.addWidget(self.hist_hint)
        self._fill_history()
        v.addWidget(self._head("Model & tunes"))
        mrow = QHBoxLayout()
        self.model = QComboBox()
        self.model.addItems(list(A.MODELS))
        self.model.setCurrentText(s.get("model") if s.get("model") in A.MODELS else A.default_model())
        self.model.currentTextChanged.connect(self._model_changed)
        mrow.addWidget(self.model)
        mrow.addStretch(1)
        v.addLayout(mrow)
        self.tunes = QListWidget()
        self.tunes.setFixedHeight(110)
        self.tunes.itemChanged.connect(self._tune_toggled)
        v.addWidget(self.tunes)
        self.combo_note = _small("")
        v.addWidget(self.combo_note)
        self.picked_tunes = [int(x) for x in s.get("tunes", []) if str(x).isdigit()]
        v.addWidget(self._head("References"))
        rrow = QHBoxLayout()
        self.ref_btn = QPushButton("Add Reference Photos…")
        self.ref_btn.clicked.connect(self._add_refs)
        rrow.addWidget(self.ref_btn)
        self.ref_count = _small("", wrap=False)
        rrow.addWidget(self.ref_count, 1)
        v.addLayout(rrow)
        self.ref_strip = QHBoxLayout()
        self.ref_strip.setSpacing(6)
        strip = QWidget()
        strip.setLayout(self.ref_strip)
        v.addWidget(strip)
        self.refs = [p for p in s.get("references", []) if os.path.exists(p) and p not in self.targets]
        v.addWidget(self._head("Output"))
        form = QFormLayout()
        self.res_box, self.res = _seg(self, list(A.RESOLUTIONS),
                                      s.get("resolution") if s.get("resolution") in A.RESOLUTIONS else "2K")
        self.res_wanted = _checked(self.res)               # the tier last asked for (a model may not have it)
        self.res.buttonClicked.connect(lambda b: setattr(self, "res_wanted", b.text()))
        form.addRow("Resolution", self.res_box)
        aspects = list(A.ASPECTS) if self.mode == "edit" else [a for a in A.ASPECTS if a != "Original"]
        self.asp_box, self.asp = _seg(self, aspects, s.get("aspect", "Original" if self.mode == "edit" else "1:1"))
        form.addRow("Dimensions", self.asp_box)
        self.cnt_box, self.cnt = _seg(self, [str(c) for c in A.COUNTS], str(s.get("count", 1)))
        form.addRow("How many", self.cnt_box)
        self.upscale = QCheckBox("Upscale results 2× (Lanczos)")
        self.upscale.setChecked(bool(s.get("upscale2x", False)))
        self.upscale.setToolTip("Each result is enlarged to twice its width and height on this Mac as it comes back "
                                "(Lanczos resampling — no AI, no extra cost on Astria): a 2K result is saved as 4K. "
                                "Saved files get the “upscaled” tag.")
        self.upscale.toggled.connect(lambda _on: self._update())
        form.addRow("", self.upscale)
        v.addLayout(form)
        v.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        bar = QFrame()
        bar.setObjectName("AIBar")
        bh = QHBoxLayout(bar)
        bh.setContentsMargins(16, 10, 16, 10)
        self.status = _small("", wrap=False)
        bh.addWidget(self.status, 1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.close)
        self.go = QPushButton("Generate")
        self.go.setObjectName("Primary")
        self.go.setDefault(True)
        self.go.clicked.connect(self.generate)
        bh.addWidget(cancel)
        bh.addWidget(self.go)
        outer.addWidget(bar)
        self._refs_changed()
        self._model_changed(self.model.currentText())

    def _head(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("AIHead")
        return lab

    def _load_preview(self) -> None:
        if len(self.targets) > 1:
            for path, lab in zip(self.targets, self.previews):
                try:
                    pm = _thumb_of(A.upload_jpeg(path, 128)[0], 64)
                except A.AIError:
                    pm = None
                if pm is not None:
                    lab.setPixmap(pm)
                    lab.setToolTip(os.path.basename(path))
            return
        try:
            data, _w, _h = A.upload_jpeg(self.target, 256)
        except A.AIError:
            return
        pm = _thumb_of(data, 96)
        if pm is not None:
            self.preview.setPixmap(pm)

    def _settings(self) -> None:
        if SettingsDialog(self).exec():
            self.key_row.setVisible(not A.get_key())
            self._load_tunes()
            self._update()

    def _key_saved(self) -> None:
        self.key_row.setVisible(False)
        self._load_tunes()
        self._update()

    # -- history
    def _fill_history(self) -> None:
        favs = set(A.store().get("favorites", []) or [])
        only_favs = _checked(self.hist_group).startswith("♥")
        self.history.clear()
        for p in A.store().get("history", []) or []:
            if only_favs and p not in favs:
                continue
            it = QListWidgetItem(("♥ " if p in favs else "") + p.replace("\n", " ")[:160])
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setToolTip(p)
            self.history.addItem(it)
        has = bool(A.store().get("history"))              # no history yet: no section (as on the iPhone)
        for w in (self.hist_title, self.hist_mode, self.history, self.hist_hint):
            w.setVisible(has)

    def _history_menu(self, pos) -> None:
        it = self.history.itemAt(pos)
        if it is None:
            return
        p = it.data(Qt.ItemDataRole.UserRole)
        favs = set(A.store().get("favorites", []) or [])
        menu = QMenu(self)
        menu.addAction("Use", lambda: self.prompt.setPlainText(p))
        menu.addAction("Unfavorite" if p in favs else "♥ Favorite", lambda: (A.toggle_favorite(p), self._fill_history()))
        menu.addAction("Copy", lambda: QGuiApplication.clipboard().setText(p))
        menu.addAction("Remove from History", lambda: (
            A.store().update("history", lambda h: [x for x in (h or []) if x != p]),
            A.store().update("favorites", lambda f: [x for x in (f or []) if x != p]), self._fill_history()))
        menu.exec(self.history.viewport().mapToGlobal(pos))

    # -- tunes and model
    def _load_tunes(self) -> None:
        if not A.get_key():
            self._fill_tunes()
            return
        loader = self._loader = _TunesLoader()
        loader.loaded.connect(self._tunes_loaded)
        self.tunes.clear()
        self.tunes.addItem("Loading your tunes…")

        def work() -> None:
            try:
                loader.loaded.emit(CLIENT().list_tunes())
            except Exception:  # noqa: BLE001
                loader.loaded.emit([])
        threading.Thread(target=work, daemon=True).start()

    def _tunes_loaded(self, tunes) -> None:
        self.all_tunes = list(tunes)
        self._fill_tunes()

    def _fill_tunes(self) -> None:
        self.tunes.blockSignals(True)
        self.tunes.clear()
        usable = A.compatible(self.all_tunes, self.model.currentText())
        ids = {t.id for t in usable}
        self.picked_tunes = [i for i in self.picked_tunes if i in ids] if self.all_tunes else self.picked_tunes
        if not usable:
            it = QListWidgetItem("No tunes of yours run on this model — it runs on its own."
                                 if self.all_tunes or not A.get_key() else "No tunes on your account.")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.tunes.addItem(it)
        for t in usable:
            it = QListWidgetItem(t.label + ("" if t.ready else " (still training)") +
                                 (f" — “{t.trigger}”" if t.trigger else ""))
            it.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            it.setCheckState(Qt.CheckState.Checked if t.id in self.picked_tunes else Qt.CheckState.Unchecked)
            it.setData(Qt.ItemDataRole.UserRole, t.id)
            self.tunes.addItem(it)
        self.tunes.blockSignals(False)
        self._update()

    def _tune_toggled(self, it: QListWidgetItem) -> None:
        tid = it.data(Qt.ItemDataRole.UserRole)
        if tid is None:
            return
        if it.checkState() == Qt.CheckState.Checked:
            if tid not in self.picked_tunes:
                if len(self.picked_tunes) >= A.MAX_TUNES:
                    self.tunes.blockSignals(True)
                    it.setCheckState(Qt.CheckState.Unchecked)
                    self.tunes.blockSignals(False)
                    self.status.setText(f"At most {A.MAX_TUNES} tunes at once.")
                    return
                self.picked_tunes.append(tid)
        elif tid in self.picked_tunes:
            self.picked_tunes.remove(tid)
        self._update()

    def _model_changed(self, model: str) -> None:
        self._fill_tunes()
        limit = A.MODELS[model][1]
        if len(self.refs) > limit:
            self.refs = self.refs[:limit]
            self._refs_changed()
        self._update()

    def _selected(self) -> list[A.Tune]:
        by = {t.id: t for t in self.all_tunes}
        return [by[i] for i in self.picked_tunes if i in by]

    def _update(self) -> None:
        model = self.model.currentText()
        gen = A.resolve_generation(model, self._selected())
        pinned = A.MODELS[model][2]
        have = A.resolutions(model)                        # Seedream 5.5: 1K / 2K / 3K; most: 1K / 2K / 4K
        fit = A.fit_resolution(model, getattr(self, "res_wanted", "2K"))
        for b in self.res.buttons():
            b.setEnabled(gen.supports_resolution and pinned is None and b.text() in have)
            b.setToolTip("" if b.text() in have or not gen.supports_resolution else f"{model} doesn't make {b.text()}")
            if gen.supports_resolution and fit:
                b.setChecked(b.text() == fit)
        if not gen.supports_resolution:
            note = f"{gen.label} — Flux takes no resolution choice."
        elif pinned:
            note = f"{gen.label} — always {pinned} on Astria."
            if getattr(self, "upscale", None) is not None and not self.upscale.isChecked():
                note += " “Upscale results 2×” below makes them larger on this Mac."
        elif have != A.USUAL_RESOLUTIONS:
            note = f"Runs on {gen.label} — up to {have[-1]}."
        else:
            note = f"Runs on {gen.label}."
        tunes = self._selected()
        if len(tunes) > 1:
            note += " The tunes are combined in one image, in the order picked."
        self.combo_note.setText(note)
        limit = A.MODELS[model][1]
        self.ref_btn.setEnabled(limit > 0 and len(self.refs) < limit)
        self.ref_count.setText(f"{len(self.refs)} of {limit}" if limit else "Flux takes no reference photos.")
        ready = bool(A.get_key()) and bool(self.prompt.toPlainText().strip())
        self.go.setEnabled(ready)
        if not A.get_key():
            self.status.setText("Add your Astria API key first.")
        elif not self.prompt.toPlainText().strip():
            self.status.setText("Write a prompt.")
        elif self.mode == "edit" and len(self.targets) > 1:
            n, each = len(self.targets), int(_checked(self.cnt) or 1)
            self.status.setText(f"{n} photos × {each} = {n * each} images from Astria." if each > 1
                                else f"{n} photos — one image each.")
        else:
            self.status.setText("")
        if self.mode == "edit" and len(self.targets) > 1:
            self.go.setText(f"Generate for {len(self.targets)} Photos")

    # -- references
    def _add_refs(self) -> None:
        limit = A.MODELS[self.model.currentText()][1]
        start = os.path.dirname(self.refs[-1]) if self.refs else (os.path.dirname(self.target)
                                                                   if self.mode == "edit" else self.target)
        files, _f = QFileDialog.getOpenFileNames(self, "Reference Photos", start,
                                                 "Photos (*.jpg *.jpeg *.png *.heic *.heif *.webp *.tif *.tiff)")
        for f in files:
            if f != self.target and f not in self.refs and len(self.refs) < limit:
                self.refs.append(f)
        self._refs_changed()

    def _refs_changed(self) -> None:
        while self.ref_strip.count():
            it = self.ref_strip.takeAt(0)
            w = it.widget()
            if w is not None:              # keep a hold until it's gone
                w.setParent(None)
                w.deleteLater()
        for i, p in enumerate(self.refs):
            b = QToolButton()
            b.setToolTip(f"{i + 1}. {os.path.basename(p)} — click to remove")
            b.setText(f"{i + 1} ✕")
            b.setFixedSize(64, 64)
            try:
                data, _w, _h = A.upload_jpeg(p, 128)
                pm = _thumb_of(data, 60)
                if pm is not None:
                    b.setIcon(pm)
                    b.setIconSize(QSize(56, 56))
                    b.setText("")
            except A.AIError:
                pass
            b.clicked.connect(lambda _=False, p=p: (self.refs.remove(p), self._refs_changed()))
            self.ref_strip.addWidget(b)
        self.ref_strip.addStretch(1)
        self._update()

    # -- go
    def form(self) -> dict:
        return {"prompt": self.prompt.toPlainText(), "negative_on": self.neg_on.isChecked(), "negative": self.neg.text(),
                "model": self.model.currentText(), "tunes": list(self.picked_tunes), "references": list(self.refs),
                "resolution": _checked(self.res), "aspect": _checked(self.asp), "count": int(_checked(self.cnt) or 1),
                "upscale2x": self.upscale.isChecked()}

    def generate(self) -> Job | None:
        s = self.form()
        if not A.get_key() or not s["prompt"].strip():
            return None
        A.store().set(f"run_{self.mode}", s)
        A.record_prompt(s["prompt"])
        model = s["model"]
        gen = A.resolve_generation(model, self._selected())
        resolution = A.fit_resolution(model, s["resolution"]) if gen.supports_resolution else None
        text = gen.prefix + A.compose_prompt(s["prompt"], s["negative"] if s["negative_on"] else None)
        aspect = A.ASPECTS.get(s["aspect"]) if self.mode == "edit" else (A.ASPECTS.get(s["aspect"]) or "1:1")
        if self.mode == "edit" and len(self.targets) > 1:
            total = len(self.targets) * s["count"]
            if total > BATCH_ASK and QMessageBox.question(
                    self, "Edit with AI", f"That's {total} images from Astria ({len(self.targets)} photos × "
                    f"{s['count']}). Send them all?") != QMessageBox.StandardButton.Yes:
                return None
            refs = list(s["references"]) if A.MODELS[model][1] else []
            batch = [Job(uuid.uuid4().hex, "edit", text, gen.label, gen, s["count"], aspect, resolution, source=path,
                         references=refs, settings=s, upscale=s["upscale2x"]) for path in self.targets]
            win = BatchResultsWindow(batch, self.hooks, self.theme, self.parentWidget())
            if self.hooks.keep_open:
                self.hooks.keep_open(win)
            win.show()
            for job in batch:
                jobs().start(job)
            self.close()
            return batch[0]
        job = Job(uuid.uuid4().hex, self.mode, text, gen.label, gen, s["count"], aspect, resolution,
                  source=self.target if self.mode == "edit" else "",
                  folder=self.target if self.mode == "create" else "",
                  references=list(s["references"]) if A.MODELS[model][1] else [], settings=s,
                  upscale=s["upscale2x"])
        win = ResultsWindow(job, self.hooks, self.theme, self.parentWidget())
        if self.hooks.keep_open:
            self.hooks.keep_open(win)
        win.show()
        jobs().start(job)
        self.close()
        return job


# ----------------------------------------------------------------------------- a job's results

class _Result(QWidget):
    """One result: kept unless clicked (then a red ✕); double-click to see it full size; the pencil (or a
    right-click) opens it in the photo editor before it's saved — the edit replaces `data`, the result as
    Astria made it stays in `original` so the edit can be taken back."""
    toggled = Signal()
    opened = Signal(int)
    edit_asked = Signal()
    _pictured = Signal(QImage)
    PENCIL = 30                                         # the pencil's circle, top left

    def __init__(self, i: int, data: bytes, side: int, parent=None) -> None:
        super().__init__(parent)
        self.i, self.data, self.keep = i, data, True
        self.original = data                            # as Astria made it (`data` is what's saved: edited, maybe)
        self.edit_tags: list[str] = []                  # what the edit earns ("edited", "cropped") — put on at save
        self.on_saved: Callable[[str, list[str]], None] | None = None     # (file, tags): the window tags it
        self.saved_to = ""                              # where it was saved, once it has been (from the viewer, or Save)
        self.side = side
        # The tile's picture is made off the window's thread: a 4K or 8K result (a PNG above all) takes a second
        # or more to read, and a window of them used to stand still for all of it.
        self.pm: QPixmap | None = None
        self.unreadable = False
        self._pictured.connect(self._got_picture)
        self._picture(data)
        self.setFixedSize(side, side)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to throw this one away (click again to keep it); double-click to see it full size; "
                        "the pencil (or right-click) edits it before it's saved")

    def _picture(self, data: bytes) -> None:
        side = self.side

        def work() -> None:
            img = _thumb_image(data, side)
            try:
                self._pictured.emit(img)
            except RuntimeError:                        # the window closed meanwhile
                pass
        _thumbs_pool().submit(work)

    @property
    def edited(self) -> bool:
        return self.data is not self.original

    def set_data(self, data: bytes, tags: list[str]) -> None:
        """The result as the photo editor left it (or, with `original`, as Astria made it again)."""
        self.data = data
        self.edit_tags = [] if data is self.original else \
            list(dict.fromkeys(self.edit_tags + [t for t in tags if t]))
        self.keep = True
        self._picture(data)
        self.update()
        self.toggled.emit()

    def _on_pencil(self, pos) -> bool:
        return not self.saved_to and QRectF(8, 8, self.PENCIL, self.PENCIL).adjusted(-4, -4, 4, 4).contains(pos)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        if self.saved_to:
            return
        menu = QMenu(self)
        menu.addAction("Edit in Photo Editor…", self.edit_asked.emit)
        undo = menu.addAction("Take Back the Edit", lambda: self.set_data(self.original, []))
        undo.setEnabled(self.edited)
        menu.addSeparator()
        menu.addAction("Leave Out" if self.keep else "Keep", lambda: self.set_keep(not self.keep))
        menu.exec(e.globalPos())

    def _got_picture(self, img: QImage) -> None:
        if img.isNull():
            self.unreadable = True
        else:
            self.pm = QPixmap.fromImage(img)
        self.update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self._on_pencil(e.position()):
            self.edit_asked.emit()
            return
        if e.button() == Qt.MouseButton.LeftButton and not self.saved_to:
            self.keep = not self.keep
            self.update()
            self.toggled.emit()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self._on_pencil(e.position()):
            return
        if not self.saved_to:
            self.keep = not self.keep                   # the double-click's first click doesn't count
            self.update()
            self.toggled.emit()
        self.opened.emit(self.i)

    def set_keep(self, keep: bool) -> None:
        if not self.saved_to and keep != self.keep:
            self.keep = keep
            self.update()
            self.toggled.emit()

    def mark_saved(self, path: str) -> None:
        self.saved_to, self.keep = path, True
        self.setToolTip(f"Saved as “{os.path.basename(path)}” — double-click to see it full size")
        self.update()
        if self.edit_tags and self.on_saved is not None:
            # After the save's own tags (the photo's, carried over) — those set the file's tags afresh.
            tags, on_saved = list(self.edit_tags), self.on_saved
            QTimer.singleShot(0, lambda: on_saved(path, tags))

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.fillPath(path, QColor("#2C2C2E"))
        if self.pm is not None:
            x = (self.width() - self.pm.width()) / 2
            y = (self.height() - self.pm.height()) / 2
            p.save()
            p.setClipPath(path)
            p.drawPixmap(int(x), int(y), self.pm)
            if not self.keep:
                p.fillRect(r, QColor(0, 0, 0, 120))
            p.restore()
        else:                                           # still being read — or a kind nothing here can draw
            p.setPen(QColor("#8E8E93"))
            p.drawText(r.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       "Can't be previewed here —\nit will still save" if self.unreadable else "Loading…")
        d = 30
        ring = QRectF(self.width() - d - 8, 8, d, d)
        p.setPen(QPen(QColor("white"), 2))
        p.setBrush(QColor("#0A84FF") if self.saved_to else QColor("#30D158") if self.keep else QColor("#FF453A"))
        p.drawEllipse(ring)
        p.setPen(QPen(QColor("white"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c = ring.center()
        if self.keep:
            path2 = QPainterPath()
            path2.moveTo(ring.left() + d * 0.28, ring.top() + d * 0.53)
            path2.lineTo(ring.left() + d * 0.44, ring.top() + d * 0.69)
            path2.lineTo(ring.left() + d * 0.74, ring.top() + d * 0.34)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path2)
        else:
            p.drawLine(QPoint(int(c.x() - 6), int(c.y() - 6)), QPoint(int(c.x() + 6), int(c.y() + 6)))
            p.drawLine(QPoint(int(c.x() + 6), int(c.y() - 6)), QPoint(int(c.x() - 6), int(c.y() + 6)))
        if not self.saved_to:                           # the pencil: edit before saving
            pen_ring = QRectF(8, 8, self.PENCIL, self.PENCIL)
            p.setPen(QPen(QColor("white"), 2))
            p.setBrush(QColor("#FF9F0A") if self.edited else QColor(0, 0, 0, 150))
            p.drawEllipse(pen_ring)
            c2 = pen_ring.center()
            p.setPen(QPen(QColor("white"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPoint(int(c2.x() - 6), int(c2.y() + 6)), QPoint(int(c2.x() + 6), int(c2.y() - 6)))
            p.drawLine(QPoint(int(c2.x() - 7), int(c2.y() + 7)), QPoint(int(c2.x() - 5), int(c2.y() + 7)))
        if self.edited and self.keep and not self.saved_to:
            f = QFont(self.font())
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            band = QRectF(0, self.height() - 26, self.width(), 26)
            p.save()
            p.setClipPath(path)
            p.fillRect(band, QColor(0, 0, 0, 150))
            p.restore()
            p.setPen(QColor("white"))
            p.drawText(band, Qt.AlignmentFlag.AlignCenter, "Edited")
        if not self.keep:
            p.setPen(QColor("white"))
            f = QFont(self.font())
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Won't be saved")
        elif self.saved_to:
            f = QFont(self.font())
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            band = QRectF(0, self.height() - 26, self.width(), 26)
            p.save()
            p.setClipPath(path)
            p.fillRect(band, QColor(0, 0, 0, 150))
            p.restore()
            p.setPen(QColor("white"))
            p.drawText(band, Qt.AlignmentFlag.AlignCenter, "Saved")
        p.end()


class _Reviewed:
    """What a results window needs to let its results be saved or discarded from the full-size viewer: the
    temporary copies it showed (file → tile), the viewers it opened, and the `media_viewer.Review` it hands them.
    The window supplies `_save_tile(tile) -> str` (the saved file; raises OSError / ValueError) and
    `_tile_saved(tile, path)` (tags, counts)."""

    def _review_init(self) -> None:
        self._shown: dict[str, _Result] = {}
        self._viewers: list = []
        self._gone = False

    def _review(self):
        import media_viewer

        def state(path: str) -> str:
            t = self._shown.get(path)
            if t is None or self._gone:
                return ""
            return "saved" if t.saved_to else "keep" if t.keep else "discard"

        def save(path: str) -> str:
            t = self._shown.get(path)
            if t is None or self._gone or t.saved_to:
                return ""
            try:
                out = self._save_tile(t)
            except (OSError, ValueError) as e:
                raise RuntimeError(str(e)) from e
            t.mark_saved(out)
            self._tile_saved(t, out)
            return f"Saved as “{os.path.basename(out)}” in “{os.path.basename(os.path.dirname(out))}”."

        def discard(path: str, leave: bool) -> None:
            t = self._shown.get(path)
            if t is not None and not self._gone:
                t.set_keep(not leave)

        return media_viewer.Review(state=state, save=save, discard=discard)

    def _view(self, paths: list[str], start: str) -> None:
        """The viewer on the results' temporary copies — with Save / Discard there when Photo Browser offers it."""
        hooks = self.hooks
        if getattr(hooks, "review", None) is not None:
            viewer = hooks.review(paths, start, self._review())
            if viewer is not None:
                self._viewers.append(viewer)
        elif hooks.view is not None:
            hooks.view(paths, start)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(start))

    def _wire_tile(self, t: _Result) -> None:
        """A new tile: its pencil opens the editor, and an edited one is tagged as it's saved."""
        t.edit_asked.connect(lambda t=t: self._edit_tile(t))
        if getattr(self.hooks, "add_tags", None) is not None:
            t.on_saved = lambda path, tags: self._tag_quietly([path], tags)

    def _tag_quietly(self, paths: list[str], tags: list[str]) -> None:
        try:
            self.hooks.add_tags(paths, tags)
        except Exception:  # noqa: BLE001 — a tag that couldn't be written never loses a saved picture
            pass

    def _edit_tile(self, t: _Result) -> None:
        """The result in the full photo editor before it's saved: written to a draft file on the Mac (never the
        drive), edited there, and the editor's picture becomes what Save writes — with the prompt and model added
        as for any result."""
        if t.saved_to or self._gone:
            return
        import photo_editor_window
        drafts = Path(app_identity.support()) / "AI Drafts"
        try:
            drafts.mkdir(parents=True, exist_ok=True)
            draft = drafts / f"{uuid.uuid4().hex}{_picture_ext(t.data)}"
            draft.write_bytes(t.data)
        except OSError as e:
            QMessageBox.warning(self, "Edit Result", f"The result couldn't be opened in the editor: {e}")
            return

        def back(data: bytes, tags: list[str]) -> None:
            if self._gone:
                return
            t.set_data(data, tags)
            self._forget_shown(t)

        def gone(*_a) -> None:
            try:
                draft.unlink()
            except OSError:
                pass
        win = photo_editor_window.EditorWindow(self, str(draft), app_identity.settings(), lambda *_a: None,
                                               draft=back)
        win.setWindowTitle("Edit AI Result" + (" (edited)" if t.edited else ""))
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.finished.connect(gone)
        win.destroyed.connect(gone)
        win.open()

    def _forget_shown(self, t: _Result) -> None:
        """The viewer's temporary copy of an edited result is out of date: it's written again next time."""
        for path, tile in list(self._shown.items()):
            if tile is t:
                self._shown.pop(path, None)
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def _review_closed(self) -> None:
        """The window is going: its viewers (temporary copies of results now saved or dropped) go with it."""
        self._gone = True
        for v in self._viewers:
            try:
                v.close()
            except RuntimeError:                      # closed by hand already
                pass
        self._viewers.clear()


def _unsaved_before_run_again(parent: QWidget, count: int) -> str:
    """Run Again closes the results it came from. When some there were kept but not saved: "save", "discard"
    or "cancel" — asked once, and the answer can stand for every time after (they were paid for; nothing is
    thrown away without the person having said so at least once)."""
    from PySide6.QtWidgets import QCheckBox
    settings = app_identity.settings()
    choice = str(settings.value("ai/run_again_unsaved", "ask") or "ask")
    if choice == "save":                                   # (an earlier version could remember "discard": no longer honoured)
        return choice
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Run Again")
    box.setText(f"Save the {count} result{'s' if count != 1 else ''} here first?")
    box.setInformativeText("Run Again closes this window and opens the form as it was.")
    save = box.addButton("Save and Run Again", QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(save)
    always = QCheckBox("Always save first, without asking")
    box.setCheckBox(always)
    box.exec()
    clicked = box.clickedButton()
    answer = "save" if clicked is save else "discard" if clicked is discard else "cancel"
    if answer == "save" and always.isChecked():           # throwing results away is never made a habit: only
        settings.setValue("ai/run_again_unsaved", "save")  # "save every time" is remembered
    return answer


class ResultsWindow(_Reviewed, QWidget):
    def __init__(self, job: Job, hooks: AIHooks, theme, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.job, self.hooks, self.theme = job, hooks, theme
        self._review_init()
        self.saved: list[str] = []
        self.failed = 0                 # results the last Save couldn't write (the window stays open for them)
        self._settled = False           # closing after Save / Run Again: nothing left to ask
        self.tiles: list[_Result] = []
        self.setWindowTitle(("Edit with AI — " + os.path.basename(job.source)) if job.mode == "edit"
                            else "Create with AI")
        self.setStyleSheet(_style(theme))
        self.resize(900, 720)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QFrame()
        tv = QVBoxLayout(top)
        tv.setContentsMargins(18, 14, 18, 10)
        self.title = QLabel(job.model_label)
        self.title.setObjectName("SheetTitle")
        tv.addWidget(self.title)
        shown = job.settings.get("prompt", job.prompt)
        pl = _small(shown if len(shown) < 400 else shown[:400] + "…")
        pl.setToolTip(job.prompt)
        tv.addWidget(pl)
        self.state = _small("Starting…")
        tv.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        tv.addWidget(self.bar)
        v.addWidget(top)
        scroll = QScrollArea()
        scroll.setObjectName("AIScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget()
        self.body.setObjectName("AIBody")
        self.flow = FlowLayout(self.body, 12)
        self.flow.setContentsMargins(18, 14, 18, 14)
        scroll.setWidget(self.body)
        v.addWidget(scroll, 1)
        bar = QFrame()
        bar.setObjectName("AIBar")
        bh = QHBoxLayout(bar)
        bh.setContentsMargins(16, 10, 16, 10)
        self.summary = _small("", wrap=False)
        bh.addWidget(self.summary, 1)
        self.again = QPushButton("Run Again")
        self.again.setToolTip("Opens the form as it was, and closes these results")
        self.again.clicked.connect(self.run_again)
        self.show_btn = QPushButton("Show in Photo Browser")
        self.show_btn.setVisible(False)
        self.show_btn.clicked.connect(lambda: self.hooks.reveal(self.saved[0]) if self.saved and self.hooks.reveal else None)
        self.save_btn = QPushButton("Save")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setEnabled(False)
        self.save_btn.setToolTip("Saves the kept results and closes this window")
        self.save_btn.clicked.connect(self.save_and_close)
        for b in (self.again, self.show_btn, self.save_btn):
            bh.addWidget(b)
        v.addWidget(bar)
        jobs().progress.connect(self._progress)
        jobs().finished.connect(self._finished)
        if job.done:
            QTimer.singleShot(0, lambda: self._finished(job.id))

    def _progress(self, jid: str, text: str) -> None:
        if jid == self.job.id:
            self.state.setText(text)

    def _finished(self, jid: str) -> None:
        if jid != self.job.id:
            return
        self.bar.setVisible(False)
        job = self.job
        if job.error is not None and not job.images:
            self.state.setText(job.error.describe() + (f" ({job.error.message})" if job.error.kind == "server"
                                                         and job.error.message not in job.error.describe() else ""))
            self.summary.setText("")
            return
        self.state.setText(job.note or f"{len(job.images)} result{'s' if len(job.images) != 1 else ''} — "
                           "click one to leave it out; double-click to see it full size, and save or discard it "
                           "there.")
        side = 260
        for i, data in enumerate(job.images):
            t = _Result(i, data, side, self.body)
            self._wire_tile(t)
            t.toggled.connect(self._update)
            t.opened.connect(self._open)
            self.flow.addWidget(t)
            self.tiles.append(t)
        self._update()

    def _update(self) -> None:
        keep = sum(1 for t in self.tiles if t.keep and not t.saved_to)
        done = [t.saved_to for t in self.tiles if t.saved_to]
        self.saved = done
        self.show_btn.setVisible(bool(done) and self.hooks.reveal is not None)
        where = "the “AI” folder beside the photo" if self.job.mode == "edit" else \
            f"“{os.path.basename(self.job.folder)}/AI”"
        if done and not keep:                                 # everything kept is on the drive (some from the viewer)
            self.save_btn.setText("Saved")
            self.save_btn.setEnabled(False)
            self.summary.setText(f"Saved {len(done)} into “{os.path.basename(os.path.dirname(done[0]))}”.")
            return
        self.save_btn.setText(f"Save {keep}" if keep else "Save")
        self.save_btn.setEnabled(keep > 0)
        self.summary.setText((f"{keep} of {len(self.tiles)} kept — saved into {where}."
                              + (f" {len(done)} already saved." if done else "")) if self.tiles else "")

    def _open(self, i: int) -> None:
        """Full size: through the viewer, from a temporary copy — where each can be saved or discarded."""
        tmp = Path(tempfile.gettempdir()) / "PhotoBrowserAI" / self.job.id
        tmp.mkdir(parents=True, exist_ok=True)
        paths = []
        for k, t in enumerate(self.tiles):
            p = tmp / f"Result {k + 1}{' (edited)' if t.edited else ''}{_picture_ext(t.data)}"
            if not p.exists():
                p.write_bytes(t.data)
            paths.append(str(p))
            self._shown[str(p)] = t
        self._view(paths, paths[i])

    def _save_tile(self, t: _Result) -> str:
        """One result onto the drive, with the prompt and the model in its metadata. Raises OSError / ValueError."""
        if self.job.mode == "edit":
            return A.save_edit(t.data, self.job.source, self.job.model_label, said_prompt(self.job))
        return A.save_created(t.data, self.job.folder, self.job.model_label, said_prompt(self.job))

    def _tile_saved(self, t: _Result, path: str) -> None:
        """A result saved by itself (from the viewer): its tags, and the window's counts."""
        if self.job.mode == "edit" and self.hooks.carry_tags is not None:
            self.hooks.carry_tags([(self.job.source, path)])
        _tag_upscaled(self.hooks, self.job, [path])
        self._update()

    def save(self) -> list[str]:
        out, failed = [], 0
        for t in self.tiles:
            if not t.keep or t.saved_to:                          # (one saved already — here or in the viewer — isn't saved twice)
                continue
            try:
                t.mark_saved(self._save_tile(t))
                out.append(t.saved_to)
            except (OSError, ValueError) as e:
                failed += 1
                self.state.setText(f"Couldn't save one: {e}")
        if out and self.job.mode == "edit" and self.hooks.carry_tags is not None:
            self.hooks.carry_tags([(self.job.source, p) for p in out])
        _tag_upscaled(self.hooks, self.job, out)
        if not failed:
            A.drop_pending(self.job.id)                      # only once every kept result is on the drive: they were paid for
        out = [t.saved_to for t in self.tiles if t.saved_to]
        self.saved = out
        self.failed = failed
        self.save_btn.setEnabled(bool(failed))
        self.save_btn.setText("Try Saving Again" if failed else "Saved")
        self.show_btn.setVisible(bool(out) and self.hooks.reveal is not None)
        folder = os.path.dirname(out[0]) if out else ""
        self.summary.setText(f"Saved {len(out)} into “{os.path.basename(folder)}”." +
                             (f" {failed} couldn't be saved." if failed else ""))
        return out

    def save_and_close(self) -> None:
        """The Save button: the kept results are saved and the window goes — what was saved is said on the main
        window's status line instead. It stays only when something couldn't be saved, with why."""
        self.save()
        if self.saved and not self.failed:
            if self.hooks.note is not None:
                self.hooks.note(self.summary.text())
            self._settled = True
            self.close()

    def _unsaved(self) -> list:
        return [t for t in self.tiles if t.keep and not t.saved_to]

    def run_again(self) -> None:
        """The form as it was, in place of these results: the window closes. Kept results that weren't saved are
        asked about first (`_unsaved_before_run_again`)."""
        unsaved = self._unsaved()
        if unsaved:
            answer = _unsaved_before_run_again(self, len(unsaved))
            if answer == "cancel":
                return
            if answer == "save":
                self.save()
                if self.failed:
                    return                                # why is on the window; nothing closes over an error
                if self.hooks.note is not None:
                    self.hooks.note(self.summary.text())
            else:
                A.drop_pending(self.job.id)
        win = RequestWindow(self.job.mode, self.job.source or self.job.folder, self.hooks, self.theme,
                            self.parentWidget(), settings=self.job.settings)
        if self.hooks.keep_open:
            self.hooks.keep_open(win)
        win.show()
        self._settled = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        unsaved = [] if self._settled else self._unsaved()
        if unsaved:
            box = QMessageBox(self)
            box.setWindowTitle("Unsaved results")
            box.setText(f"Save the {len(unsaved)} kept result{'s' if len(unsaved) != 1 else ''} before closing?")
            save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
            discard = box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(save)
            box.exec()
            if box.clickedButton() is save:
                self.save()
                if self.failed:                            # the drive's gone, or full: the window stays, with why
                    event.ignore()
                    return
            elif box.clickedButton() is discard:
                A.drop_pending(self.job.id)
            else:
                event.ignore()
                return
        elif not self.job.done:
            pass                                          # still running: the job finishes and is kept for later
        elif self.tiles:
            # Every result was dealt with — saved, or left out on purpose: nothing of this job is fetched again
            # (its note was only dropped by Save before, so results thrown away came back at the next launch).
            A.drop_pending(self.job.id)
        try:
            jobs().progress.disconnect(self._progress)
            jobs().finished.disconnect(self._finished)
        except (RuntimeError, TypeError):
            pass
        self._review_closed()
        super().closeEvent(event)


# ----------------------------------------------------------------------------- several photos, one prompt

class _PhotoSection(QFrame):
    """One photo of a batch: the original, how its generation is going, and its results."""

    def __init__(self, job: Job, side: int, parent=None) -> None:
        super().__init__(parent)
        self.job = job
        self.tiles: list[_Result] = []
        self.setObjectName("AISection")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 4, 0, 10)
        col.setSpacing(6)
        head = QHBoxLayout()
        self.thumb = QLabel()
        self.thumb.setFixedSize(52, 52)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setToolTip("The original")
        head.addWidget(self.thumb)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name = QLabel(os.path.basename(job.source))
        self.name.setObjectName("AIHead")
        self.name.setToolTip(job.source)
        self.state = _small("Waiting…", wrap=True)
        names.addWidget(self.name)
        names.addWidget(self.state)
        head.addLayout(names, 1)
        self.retry = QPushButton("Try Again")
        self.retry.setVisible(False)
        head.addWidget(self.retry)
        col.addLayout(head)
        self.box = QWidget()
        self.flow = FlowLayout(self.box, 10)
        self.flow.setContentsMargins(58, 0, 0, 0)
        col.addWidget(self.box)
        self.side = side


class BatchResultsWindow(_Reviewed, QWidget):
    """Edit with AI on several photos: one window for all of them. Each photo is its own generation on Astria
    (the same prompt and settings); they're sent a few at a time and their results appear under each photo as
    they arrive. **Save** is for the whole batch — offered once every photo has come back (or failed) — and
    puts each photo's kept results in the "AI" folder beside it, with its metadata and tags. A photo that
    failed can be tried again on its own."""

    def __init__(self, batch: list[Job], hooks: AIHooks, theme, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.batch, self.hooks, self.theme = list(batch), hooks, theme
        self._review_init()
        for job in self.batch:
            job.bulk = True                              # (their prompts can be left out of the Astria.ai Browser)
        self.saved: list[str] = []
        self.failed = 0
        self._settled = False           # closing after Save All / Run Again: nothing left to ask
        self.sections: dict[str, _PhotoSection] = {}
        first = batch[0]
        self.setWindowTitle(f"Edit with AI — {len(batch)} photos")
        self.setStyleSheet(_style(theme))
        self.resize(980, 780)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QFrame()
        tv = QVBoxLayout(top)
        tv.setContentsMargins(18, 14, 18, 10)
        self.title = QLabel(f"{first.model_label} — {len(batch)} photos")
        self.title.setObjectName("SheetTitle")
        tv.addWidget(self.title)
        shown = first.settings.get("prompt", first.prompt)
        pl = _small(shown if len(shown) < 400 else shown[:400] + "…")
        pl.setToolTip(first.prompt)
        tv.addWidget(pl)
        self.state = _small("Sending the photos to Astria…")
        tv.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.setRange(0, len(batch))
        self.bar.setFormat("%v of %m photos back")
        tv.addWidget(self.bar)
        v.addWidget(top)
        scroll = QScrollArea()
        scroll.setObjectName("AIScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget()
        self.body.setObjectName("AIBody")
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(18, 10, 18, 14)
        self.col.setSpacing(4)
        for job in batch:
            self._add_section(job)
        self.col.addStretch(1)
        scroll.setWidget(self.body)
        v.addWidget(scroll, 1)
        bar = QFrame()
        bar.setObjectName("AIBar")
        bh = QHBoxLayout(bar)
        bh.setContentsMargins(16, 10, 16, 10)
        self.summary = _small("", wrap=False)
        bh.addWidget(self.summary, 1)
        self.again = QPushButton("Run Again")
        self.again.setToolTip("The form again, for the same photos — these results close")
        self.again.clicked.connect(self.run_again)
        self.show_btn = QPushButton("Show in Photo Browser")
        self.show_btn.setVisible(False)
        self.show_btn.clicked.connect(lambda: self.hooks.reveal(self.saved[0]) if self.saved and self.hooks.reveal else None)
        self.save_btn = QPushButton("Save All")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setEnabled(False)
        self.save_btn.setToolTip("Saves every kept result beside its own photo and closes this window")
        self.save_btn.clicked.connect(self.save_and_close)
        for b in (self.again, self.show_btn, self.save_btn):
            bh.addWidget(b)
        v.addWidget(bar)
        jobs().progress.connect(self._progress)
        jobs().finished.connect(self._finished)
        QTimer.singleShot(0, self._load_thumbs)
        for job in batch:
            if job.done:
                QTimer.singleShot(0, lambda jid=job.id: self._finished(jid))

    # -- the photos
    def _add_section(self, job: Job, at: int | None = None) -> _PhotoSection:
        sec = _PhotoSection(job, 220, self.body)
        sec.retry.clicked.connect(lambda _=False, jid=job.id: self.try_again(jid))
        self.sections[job.id] = sec
        if at is None:
            self.col.addWidget(sec)
        else:
            self.col.insertWidget(at, sec)
        return sec

    def _load_thumbs(self) -> None:
        """The originals' thumbnails, a few a tick (each is a read of the photo)."""
        todo = [s for s in self.sections.values() if s.thumb.pixmap().isNull()][:3]
        for sec in todo:
            try:
                pm = _thumb_of(A.upload_jpeg(sec.job.source, 128)[0], 52)
            except A.AIError:
                pm = None
            if pm is None:
                pm = QPixmap(52, 52)
                pm.fill(QColor("#3A3A3C"))
            sec.thumb.setPixmap(pm)
        if any(s.thumb.pixmap().isNull() for s in self.sections.values()):
            QTimer.singleShot(10, self._load_thumbs)

    def _job(self, jid: str) -> Job | None:
        return next((j for j in self.batch if j.id == jid), None)

    def _progress(self, jid: str, text: str) -> None:
        sec = self.sections.get(jid)
        if sec is not None and not sec.job.done:
            sec.state.setText(text)

    def _finished(self, jid: str) -> None:
        sec = self.sections.get(jid)
        job = self._job(jid)
        if sec is None or job is None or sec.tiles or sec.retry.isVisible():
            return
        if job.error is not None and not job.images:
            sec.state.setText(job.error.describe() + (f" ({job.error.message})" if job.error.kind == "server"
                                                      and job.error.message not in job.error.describe() else ""))
            sec.state.setStyleSheet("color: #FF453A;")
            sec.retry.setVisible(not job.error.recoverable)        # one Astria may still deliver isn't asked twice
        else:
            n = len(job.images)
            sec.state.setText(job.note or f"{n} result{'s' if n != 1 else ''}")
            for i, data in enumerate(job.images):
                t = _Result(i, data, sec.side, sec.box)
                self._wire_tile(t)
                t.toggled.connect(self._update)
                t.opened.connect(lambda _i, t=t: self._open(t))
                sec.flow.addWidget(t)
                sec.tiles.append(t)
        self._update()

    def all_done(self) -> bool:
        return all(j.done for j in self.batch)

    def tiles(self) -> list[tuple[Job, _Result]]:
        return [(self.sections[j.id].job, t) for j in self.batch for t in self.sections[j.id].tiles]

    def _update(self) -> None:
        done = sum(1 for j in self.batch if j.done)
        failed = sum(1 for j in self.batch if j.done and j.error is not None and not j.images)
        got = self.tiles()
        keep = sum(1 for _j, t in got if t.keep and not t.saved_to)
        early = [t.saved_to for _j, t in got if t.saved_to]
        self.bar.setValue(done)
        n = len(self.batch)
        if self.saved:
            return
        self.show_btn.setVisible(bool(early) and self.hooks.reveal is not None)
        if done < n:
            self.state.setText(f"{done} of {n} photos back" + (f" · {failed} couldn't be done" if failed else "")
                               + " — the results are saved together once they're all in.")
            self.save_btn.setText("Save All")
            self.save_btn.setEnabled(False)
            self.summary.setText(f"{len(got)} result{'s' if len(got) != 1 else ''} so far.")
            return
        self.bar.setVisible(False)
        if not got:
            self.state.setText("None of the photos could be done." if failed else "Astria returned no images.")
            self.summary.setText("")
            self.save_btn.setEnabled(False)
            return
        self.state.setText(f"All {n} photos are back" + (f" — {failed} couldn't be done (Try Again beside "
                           f"{'it' if failed == 1 else 'them'})." if failed else ".")
                           + " Click a result to leave it out; double-click to see it full size, and save or "
                             "discard it there.")
        if early and not keep:                                # everything kept was saved one by one, in the viewer
            self.save_btn.setText("Saved")
            self.save_btn.setEnabled(False)
            self.summary.setText(f"Saved {len(early)} result{'s' if len(early) != 1 else ''}, each into the “AI” "
                                 "folder beside its photo.")
            return
        self.save_btn.setText(f"Save All {keep}" if keep else "Save All")
        self.save_btn.setEnabled(keep > 0)
        self.summary.setText(f"{keep} of {len(got)} kept — each saved into the “AI” folder beside its photo."
                             + (f" {len(early)} already saved." if early else ""))

    def _open(self, tile: _Result) -> None:
        """Full size, through the viewer: every result of the batch, in order, from temporary copies."""
        tmp = Path(tempfile.gettempdir()) / "PhotoBrowserAI" / self.batch[0].id
        tmp.mkdir(parents=True, exist_ok=True)
        paths, start = [], ""
        for job, t in self.tiles():
            p = tmp / f"{Path(job.source).stem} — result {t.i + 1}{' (edited)' if t.edited else ''}{_picture_ext(t.data)}"
            if not p.exists():
                p.write_bytes(t.data)
            paths.append(str(p))
            self._shown[str(p)] = t
            t.job = job
            if t is tile:
                start = str(p)
        if start:
            self._view(paths, start)

    def _save_tile(self, t: _Result) -> str:
        job = t.job
        return A.save_edit(t.data, job.source, job.model_label, said_prompt(job))

    def _tile_saved(self, t: _Result, path: str) -> None:
        """A result saved by itself (from the viewer): its photo's tags, and the window's counts."""
        if self.hooks.carry_tags is not None:
            self.hooks.carry_tags([(t.job.source, path)])
        _tag_upscaled(self.hooks, t.job, [path])
        self._update()

    def _kept_unsaved(self) -> list[_Result]:
        return [t for _j, t in self.tiles() if t.keep and not t.saved_to]

    def try_again(self, jid: str) -> None:
        """A photo whose generation failed, sent again (the others stay as they are)."""
        old = self._job(jid)
        sec = self.sections.get(jid)
        if old is None or sec is None or self.saved:
            return
        new = Job(uuid.uuid4().hex, "edit", old.prompt, old.model_label, old.gen, old.count, old.aspect,
                  old.resolution, source=old.source, references=list(old.references), settings=old.settings,
                  upscale=old.upscale, bulk=True)
        at = self.col.indexOf(sec)
        self.batch[self.batch.index(old)] = new
        self.sections.pop(jid, None)
        sec.setParent(None)
        sec.deleteLater()
        fresh = self._add_section(new, at)
        fresh.state.setText("Sending to Astria again…")
        self.bar.setVisible(True)
        QTimer.singleShot(0, self._load_thumbs)
        jobs().start(new)
        self._update()

    def save(self) -> list[str]:
        out, failed = [], 0
        photos = 0
        for job in self.batch:
            made, missed = [], 0
            for t in self.sections[job.id].tiles:
                if not t.keep or t.saved_to:                      # (one saved from the viewer isn't saved twice)
                    continue
                try:
                    t.mark_saved(A.save_edit(t.data, job.source, job.model_label, said_prompt(job)))
                    made.append(t.saved_to)
                except (OSError, ValueError) as e:
                    failed += 1
                    missed += 1
                    self.sections[job.id].state.setText(f"Couldn't save one: {e}")
            if made and self.hooks.carry_tags is not None:
                self.hooks.carry_tags([(job.source, p) for p in made])
            _tag_upscaled(self.hooks, job, made)
            if not missed:
                A.drop_pending(job.id)                           # one whose results couldn't all be written is kept
            photos += any(t.saved_to for t in self.sections[job.id].tiles)
        out = [t.saved_to for _j, t in self.tiles() if t.saved_to]
        self.saved = out
        self.failed = failed
        self.save_btn.setEnabled(False)
        self.save_btn.setText("Saved")
        self.show_btn.setVisible(bool(out) and self.hooks.reveal is not None)
        folders = {os.path.dirname(p) for p in out}
        where = f"“{os.path.basename(next(iter(folders)))}”" if len(folders) == 1 else "the “AI” folders beside the photos"
        self.summary.setText(f"Saved {len(out)} result{'s' if len(out) != 1 else ''} for {photos} "
                             f"photo{'s' if photos != 1 else ''} into {where}."
                             + (f" {failed} couldn't be saved." if failed else ""))
        return out

    def save_and_close(self) -> None:
        """Save All: everything kept is saved and the window goes (said on the main window's status line). It stays
        when something couldn't be saved, or when a photo that failed is still there to Try Again."""
        self.save()
        waiting = any(j.error is not None and not j.images for j in self.batch)
        if self.saved and not self.failed and not waiting:
            if self.hooks.note is not None:
                self.hooks.note(self.summary.text())
            self._settled = True
            self.close()

    def run_again(self) -> None:
        """The form again for the same photos, in place of these results (see `ResultsWindow.run_again`). Photos
        still with Astria are asked about by the close itself."""
        unsaved = self._kept_unsaved()
        running = sum(1 for j in self.batch if not j.done)
        if unsaved and not running:
            answer = _unsaved_before_run_again(self, len(unsaved))
            if answer == "cancel":
                return
            if answer == "save":
                self.save()
                if self.failed:
                    return
                if self.hooks.note is not None:
                    self.hooks.note(self.summary.text())
            else:
                for j in self.batch:
                    A.drop_pending(j.id)
            self._settled = True
        elif not running:
            self._settled = True
        photos = [j.source for j in self.batch]
        settings = self.batch[0].settings
        hooks, theme, parent = self.hooks, self.theme, self.parentWidget()
        if not self.close():                              # still running, and the person chose to stay
            return
        win = RequestWindow("edit", photos, hooks, theme, parent, settings=settings)
        if hooks.keep_open:
            hooks.keep_open(win)
        win.show()

    def closeEvent(self, event) -> None:  # noqa: N802
        unsaved = self._kept_unsaved() if not self._settled else []
        running = 0 if self._settled else sum(1 for j in self.batch if not j.done)
        if unsaved or running:
            box = QMessageBox(self)
            box.setWindowTitle("Edit with AI")
            if running:
                box.setText(f"{running} of the {len(self.batch)} photos {'is' if running == 1 else 'are'} still with "
                            "Astria.")
                box.setInformativeText("Close anyway? What's still coming is saved into its photo's “AI” folder "
                                       "when it arrives (the next time Photo Browser for Mac's AI is used)."
                                       + (f" The {len(unsaved)} kept result{'s' if len(unsaved) != 1 else ''} here "
                                          "can be saved now." if unsaved else ""))
            else:
                box.setText(f"Save the {len(unsaved)} kept result{'s' if len(unsaved) != 1 else ''} before closing?")
            save = box.addButton("Save" if unsaved else "Close", QMessageBox.ButtonRole.AcceptRole)
            discard = box.addButton("Don't Save", QMessageBox.ButtonRole.DestructiveRole) if unsaved else None
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(save)
            box.exec()
            clicked = box.clickedButton()
            if clicked is save:
                if unsaved:
                    self.unwritten = 0
                    self.save_finished_only()
                    if self.unwritten:
                        QMessageBox.warning(self, "Edit with AI", f"{self.unwritten} result"
                                            f"{'s' if self.unwritten != 1 else ''} couldn't be saved — is the drive "
                                            "connected? They're still here.")
                        self.saved = []
                        event.ignore()
                        return
            elif discard is not None and clicked is discard:
                for j in self.batch:
                    if j.done:
                        A.drop_pending(j.id)
            else:
                event.ignore()
                return
        for j in self.batch:
            # A photo whose results were all dealt with — saved, or left out on purpose — isn't fetched again.
            sec = self.sections.get(j.id)
            if j.done and sec is not None and sec.tiles and not any(t.keep and not t.saved_to for t in sec.tiles):
                A.drop_pending(j.id)
        try:
            jobs().progress.disconnect(self._progress)
            jobs().finished.disconnect(self._finished)
        except (RuntimeError, TypeError):
            pass
        self._review_closed()
        super().closeEvent(event)

    def save_finished_only(self) -> list[str]:
        """Closing with photos still out: what's here is saved; the rest keep their note for later."""
        out = []
        for job in self.batch:
            if not job.done:
                continue
            made, missed = [], 0
            for t in self.sections[job.id].tiles:
                if t.keep and not t.saved_to:
                    try:
                        t.mark_saved(A.save_edit(t.data, job.source, job.model_label, said_prompt(job)))
                        made.append(t.saved_to)
                    except (OSError, ValueError):
                        missed += 1
            if made and self.hooks.carry_tags is not None:
                self.hooks.carry_tags([(job.source, p) for p in made])
            _tag_upscaled(self.hooks, job, made)
            if not missed:
                A.drop_pending(job.id)                       # a job whose results couldn't all be written is kept
            self.unwritten = getattr(self, "unwritten", 0) + missed
            out += made
        self.saved = [t.saved_to for _j, t in self.tiles() if t.saved_to]
        return out

