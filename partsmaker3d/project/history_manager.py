"""Histórico de operações (desfazer/refazer).

Usa o padrão "memento": cada entrada guarda o estado completo do documento
(``DocState``). Como as malhas são imutáveis e compartilhadas entre estados,
o custo de memória é só o das malhas que realmente mudaram.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class HistoryEntry:
    label: str
    state: object  # DocState depois da operação
    timestamp: str


class HistoryManager:
    def __init__(self, initial_state, limit: int = 60):
        self.limit = limit
        self._entries: list[HistoryEntry] = [HistoryEntry("Projeto vazio", initial_state, _now())]
        self._index = 0

    @property
    def current(self):
        return self._entries[self._index].state

    def push(self, label: str, state) -> None:
        del self._entries[self._index + 1:]
        self._entries.append(HistoryEntry(label, state, _now()))
        if len(self._entries) > self.limit:
            # mantém sempre o primeiro estado como base
            del self._entries[1]
        self._index = len(self._entries) - 1

    def reset(self, state, label: str = "Projeto aberto") -> None:
        self._entries = [HistoryEntry(label, state, _now())]
        self._index = 0

    def can_undo(self) -> bool:
        return self._index > 0

    def can_redo(self) -> bool:
        return self._index < len(self._entries) - 1

    def undo_label(self) -> str | None:
        return self._entries[self._index].label if self.can_undo() else None

    def redo_label(self) -> str | None:
        return self._entries[self._index + 1].label if self.can_redo() else None

    def undo(self):
        if not self.can_undo():
            return None
        self._index -= 1
        return self.current

    def redo(self):
        if not self.can_redo():
            return None
        self._index += 1
        return self.current

    def labels(self) -> list[tuple[str, bool]]:
        """(rótulo, está_ativo) para mostrar na interface."""
        return [(e.label, i <= self._index) for i, e in enumerate(self._entries)]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
