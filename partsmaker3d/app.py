"""Ponto de entrada da aplicação."""
from __future__ import annotations

import logging
import os
import sys


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    os.environ.setdefault("QT_API", "pyside6")
    from .logging_setup import setup_logging

    setup_logging()
    if "--autoteste" in argv:
        from .selftest import run
        return run(window_test="--sem-janela" not in argv)
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .interface.main_window import MainWindow
    from .interface.theme import apply_palette

    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("PartsMaker3D")
    apply_palette(app)
    win = MainWindow()
    win.show()
    files = [a for a in argv[1:] if not a.startswith("-")]
    if files:
        win.open_path(os.path.abspath(files[0]))

    def excepthook(exc_type, exc, tb):
        logging.getLogger("partsmaker3d").critical("Erro não tratado", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = excepthook
    code = app.exec()
    # libera a janela (e as malhas/cortes do manifold3d) antes de o Python encerrar
    win.deleteLater()
    del win
    import gc
    gc.collect()
    return code
