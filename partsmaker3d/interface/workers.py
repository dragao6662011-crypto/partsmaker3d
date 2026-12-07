"""Execução de operações pesadas em segundo plano (a interface não trava)."""
from __future__ import annotations

import logging
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger(__name__)


class _Signals(QObject):
    finished = Signal(object)
    failed = Signal(str, str)  # mensagem amigável, detalhe técnico


class Task(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()
        self.setAutoDelete(True)

    def run(self) -> None:  # executa fora da thread da interface
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # noqa: BLE001
            log.exception("Falha em operação de segundo plano")
            msg = str(exc) or type(exc).__name__
            if isinstance(exc, MemoryError):
                msg = "Faltou memória para esta operação. Feche outros programas ou use um modelo mais leve."
            self.signals.failed.emit(msg, traceback.format_exc())
            return
        self.signals.finished.emit(result)


_active: set[Task] = set()


def run_task(fn, *args, on_done=None, on_error=None, **kwargs) -> Task:
    task = Task(fn, *args, **kwargs)
    task.setAutoDelete(False)
    _active.add(task)
    task.signals.finished.connect(lambda *_: _active.discard(task))
    task.signals.failed.connect(lambda *_: _active.discard(task))
    if on_done:
        task.signals.finished.connect(on_done)
    if on_error:
        task.signals.failed.connect(on_error)
    QThreadPool.globalInstance().start(task)
    return task
