# src/proyect_editor/build_panel.py
"""Panel de compilación de proyectos: qué componentes, para qué sistema, cancelar y ajustes."""

from typing import List

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..builder.model import BuildPlanError, Component
from ..builder.project import sync
from ..builder.toolchain import cross_platforms
from ..utils import logger
from ..utils.args import split_args

log = logger.Logger()

_KINDS = {
    "executable": "ejecutable",
    "static_library": "librería estática",
    "shared_library": "librería dinámica",
    "python_module": "módulo de Python",
    "python_app": "aplicación de Python",
    "python_library": "código de Python",
    "external": "con su propia herramienta",
}


class BuildPanel(QGroupBox):
    """Opciones de compilación del proyecto abierto."""

    build_requested = pyqtSignal()
    cancel_requested = pyqtSignal()
    config_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__("Compilar el proyecto", parent)
        self.project_dir = ""
        layout = QVBoxLayout(self)

        self.hint = QLabel("Analiza el proyecto para ver sus componentes.")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.components = QListWidget()
        self.components.setMinimumHeight(110)
        layout.addWidget(self.components)

        options = QHBoxLayout()
        options.addWidget(QLabel("Para:"))
        self.platform = QComboBox()
        self.platform.addItem("Este equipo", "")
        for name in cross_platforms():
            self.platform.addItem(name, name)
        options.addWidget(self.platform)
        self.offline = QCheckBox("Sin internet")
        self.offline.setToolTip("No descargar nada: usar solo lo que ya está en este equipo")
        options.addWidget(self.offline)
        options.addStretch()
        self.edit_btn = QPushButton("Ajustes...")
        self.edit_btn.clicked.connect(self.edit_settings)
        options.addWidget(self.edit_btn)
        layout.addLayout(options)

        buttons = QHBoxLayout()
        self.build_btn = QPushButton("Construir")
        self.build_btn.clicked.connect(self.build_requested)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.clicked.connect(self._cancel)
        buttons.addWidget(self.build_btn)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)
        self.set_running(False)

    def load(self, project_dir: str):
        """Muestra los componentes del proyecto, conservando lo que estuviera desmarcado."""
        same = project_dir == self.project_dir
        previous = {i.data(Qt.ItemDataRole.UserRole): i.checkState() for i in self._items()}
        self.project_dir = project_dir
        self.components.clear()
        try:
            plan, _ = sync(project_dir, save=False)
        except (BuildPlanError, ValueError, OSError) as e:
            log.error(f"[BuildPanel] {e}")
            self.hint.setText(f"No se puede compilar: {e}")
            self.set_running(False)
            return
        for c in plan.components:
            text = f"{c.name}  ({_KINDS.get(c.kind, c.kind)}, {c.language})"
            item = QListWidgetItem(text + ("  · accesorio" if c.optional else ""))
            item.setData(Qt.ItemDataRole.UserRole, c.name)
            item.setData(Qt.ItemDataRole.UserRole + 1, c.optional)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            default = Qt.CheckState.Unchecked if c.optional else Qt.CheckState.Checked
            item.setCheckState(previous.get(c.name, default) if same else default)
            if c.depends_on:
                item.setToolTip(f"Necesita: {', '.join(c.depends_on)} (se compilan antes)")
            self.components.addItem(item)
        self.hint.setText(
            "\n".join(f"⚠️ {w}" for w in plan.warnings)
            or (
                "Marca lo que quieres compilar." if plan.components else "No hay nada que compilar."
            )
        )
        self.set_running(False)

    def _items(self) -> List[QListWidgetItem]:
        return [self.components.item(i) for i in range(self.components.count())]

    def selected(self) -> List[str]:
        return [
            i.data(Qt.ItemDataRole.UserRole)
            for i in self._items()
            if i.checkState() == Qt.CheckState.Checked
        ]

    def restriction(self) -> List[str]:
        """Lo marcado, o nada si es lo que se compila por defecto (incluye los pasos propios)."""
        default = [
            i.data(Qt.ItemDataRole.UserRole)
            for i in self._items()
            if not i.data(Qt.ItemDataRole.UserRole + 1)
        ]
        selected = self.selected()
        return [] if selected == default else selected

    def set_running(self, running: bool):
        ready = bool(self.components.count()) and not running
        self.build_btn.setEnabled(ready)
        self.edit_btn.setEnabled(ready)
        self.components.setEnabled(not running)
        self.platform.setEnabled(not running)
        self.offline.setEnabled(not running)
        self.cancel_btn.setEnabled(running)

    def _cancel(self):
        self.cancel_btn.setEnabled(False)
        self.cancel_requested.emit()

    def edit_settings(self):
        try:
            dialog = SettingsDialog(self.project_dir, self)
        except (BuildPlanError, ValueError, OSError) as e:
            QMessageBox.warning(self, "Ajustes", str(e))
            return
        if dialog.exec_() == QDialog.Accepted:
            self.config_changed.emit()
            self.load(self.project_dir)


class SettingsDialog(QDialog):
    """Edita .compilador con un formulario, sin tocar el YAML."""

    # campo del componente -> (etiqueta, una línea por elemento)
    FIELDS = {
        "sources": ("Archivos fuente:", True),
        "include_dirs": ("Carpetas de cabeceras:", True),
        "cflags": ("Opciones de C:", False),
        "cxxflags": ("Opciones de C++:", False),
        "ldflags": ("Opciones de enlace:", False),
        "commands": ("Comandos:", True),
        "depends_on": ("Compilar después de:", True),
    }

    def __init__(self, project_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ajustes de compilación")
        self.resize(620, 620)
        self.plan, self.config = sync(project_dir, save=False)
        self.data = {c.name: c.to_dict() for c in self.plan.components}
        self.current = ""

        layout = QVBoxLayout(self)
        general = QFormLayout()
        self.output_dir = QLineEdit(self.config.get_output_dir())
        general.addRow("Carpeta de salida:", self.output_dir)
        self.jobs = QSpinBox()
        self.jobs.setRange(0, 256)
        self.jobs.setSpecialValueText("automático")
        self.jobs.setValue(self.config.get_jobs())
        general.addRow("Tareas a la vez:", self.jobs)
        self.selector = QComboBox()
        self.selector.addItems(list(self.data))
        general.addRow("Componente:", self.selector)
        layout.addLayout(general)

        self.form = QFormLayout()
        self.optional = QCheckBox("Accesorio: no compilar salvo que se marque")
        self.form.addRow(self.optional)
        self.editors = {}
        for key, (label, multiline) in self.FIELDS.items():
            editor = QPlainTextEdit() if multiline else QLineEdit()
            if multiline:
                editor.setPlaceholderText("Uno por línea")
            self.editors[key] = editor
            self.form.addRow(label, editor)
        layout.addLayout(self.form)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.selector.currentTextChanged.connect(self.show_component)
        self.show_component(self.selector.currentText())

    def show_component(self, name: str):
        self.store()
        self.current = name
        data = self.data.get(name, {})
        native = bool(data) and Component.from_dict(data).is_native
        self.optional.setChecked(bool(data.get("optional")))
        for key, editor in self.editors.items():
            values = data.get(key, [])
            if isinstance(editor, QPlainTextEdit):
                editor.setPlainText("\n".join(values))
            else:
                editor.setText(" ".join(f'"{v}"' if " " in v else v for v in values))
            visible = key == "depends_on" or native == (key != "commands")
            editor.setVisible(visible)
            self.form.labelForField(editor).setVisible(visible)

    def store(self):
        """Pasa lo escrito en el formulario al componente que se estaba viendo."""
        data = self.data.get(self.current)
        if data is None:
            return
        for key, editor in self.editors.items():
            if isinstance(editor, QPlainTextEdit):
                values = [x.strip() for x in editor.toPlainText().splitlines() if x.strip()]
            else:
                values = split_args(editor.text())
            if values or key in data:
                data[key] = values
        if self.optional.isChecked() or "optional" in data:
            data["optional"] = self.optional.isChecked()

    def save(self):
        try:
            self.store()
            # Pasar por Component deja el mismo formato que escribe el análisis
            components = [Component.from_dict(d).to_dict() for d in self.data.values()]
        except (BuildPlanError, ValueError) as e:
            QMessageBox.warning(self, "Ajustes", f"Hay un dato no válido: {e}")
            return
        known = set(self.data)
        for c in components:
            unknown = [d for d in c.get("depends_on", []) if d not in known]
            if unknown:
                QMessageBox.warning(
                    self, "Ajustes", f"'{c['name']}' depende de '{unknown[0]}', que no existe."
                )
                return
        self.config.set("components", components)
        self.config.set("build.output_dir", self.output_dir.text().strip() or "dist")
        self.config.set("build.jobs", self.jobs.value())
        if not self.config.save():
            QMessageBox.warning(self, "Ajustes", "No se pudo guardar .compilador.")
            return
        self.accept()
