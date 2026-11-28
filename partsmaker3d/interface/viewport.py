"""Visualizador 3D interativo (VTK via PyVista/pyvistaqt).

Controles: botão esquerdo gira, roda do mouse dá zoom, botão do meio
(ou Shift + esquerdo) move. Clique simples seleciona uma peça.
"""
from __future__ import annotations

import logging

import numpy as np
import pyvista as pv
from pyvistaqt import QtInteractor
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

log = logging.getLogger(__name__)

SELECT_COLOR = (1.0, 0.62, 0.25)


def to_polydata(mesh) -> pv.PolyData:
    faces = np.hstack([np.full((len(mesh.faces), 1), 3, dtype=np.int64), mesh.faces.astype(np.int64)])
    return pv.PolyData(np.asarray(mesh.vertices, dtype=np.float64), faces.ravel())


class Viewport(QWidget):
    part_clicked = Signal(object)  # id da peça ou None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plotter = QtInteractor(self, auto_update=False)
        layout.addWidget(self.plotter.interactor)
        self.plotter.set_background("#1a1d23", top="#3a4150")
        self.plotter.enable_anti_aliasing("ssaa") if hasattr(self.plotter, "enable_anti_aliasing") else None
        self._axes = self.plotter.add_axes(color="white", labels_off=False)
        self._actors: dict[str, object] = {}
        self._meshes: dict[str, int] = {}  # id da peça -> id(malha) desenhada
        self._colors: dict[str, tuple] = {}
        self._selected: set[str] = set()
        self._show_edges = False
        self._show_grid = True
        self._show_rulers = False
        self._grid_actor = None
        self._ruler_actor = None
        self._last_bounds = None
        self._press_pos = None
        self._add_lights()
        iren = self.plotter.iren
        iren.add_observer("LeftButtonPressEvent", self._on_press)
        iren.add_observer("LeftButtonReleaseEvent", self._on_release)
        self._picker = None

    # --------------------------------------------------------------- cena
    def _add_lights(self) -> None:
        self.plotter.remove_all_lights()
        self.plotter.add_light(pv.Light(position=(1, -1.2, 1.6), light_type="camera light", intensity=0.75))
        self.plotter.add_light(pv.Light(position=(-1.5, 1, 0.5), light_type="camera light", intensity=0.35))
        self.plotter.add_light(pv.Light(position=(0, 0, -1), light_type="camera light", intensity=0.15))

    def set_parts(self, parts, selected_ids=(), reset_camera: bool = False) -> None:
        self._selected = set(selected_ids)
        wanted = {p.id: p for p in parts}
        for pid in list(self._actors):
            if pid not in wanted:
                self.plotter.remove_actor(self._actors.pop(pid), render=False)
                self._meshes.pop(pid, None)
        for p in parts:
            if self._meshes.get(p.id) != id(p.mesh):
                if p.id in self._actors:
                    self.plotter.remove_actor(self._actors.pop(p.id), render=False)
                actor = self.plotter.add_mesh(
                    to_polydata(p.mesh), color=p.color, smooth_shading=len(p.mesh.faces) > 2000, split_sharp_edges=True,
                    feature_angle=40,
                    show_edges=self._show_edges, edge_color="#20242c", specular=0.25,
                    specular_power=20, name=f"part-{p.id}", render=False, pickable=True,
                    reset_camera=False,
                )
                self._actors[p.id] = actor
                self._meshes[p.id] = id(p.mesh)
            actor = self._actors[p.id]
            actor.SetVisibility(bool(p.visible))
            self._colors[p.id] = p.color
            self._apply_color(p.id)
        bounds = self._scene_bounds(parts)
        changed = bounds is not None and (self._last_bounds is None or not np.allclose(bounds, self._last_bounds))
        if changed:
            self._last_bounds = bounds
            self._update_grid()
            self._update_rulers()
        if bounds is None:
            self._clear_helpers()
            self._last_bounds = None
        if reset_camera and bounds is not None:
            self.view("iso")
        else:
            self.plotter.render()

    def _scene_bounds(self, parts):
        vis = [p for p in parts if len(p.mesh.vertices)]
        if not vis:
            return None
        lo = np.min([p.mesh.bounds[0] for p in vis], axis=0)
        hi = np.max([p.mesh.bounds[1] for p in vis], axis=0)
        return np.array([lo, hi])

    def _apply_color(self, pid: str) -> None:
        actor = self._actors.get(pid)
        if actor is None:
            return
        prop = actor.GetProperty()
        if pid in self._selected:
            prop.SetColor(*SELECT_COLOR)
            prop.SetAmbient(0.15)
        else:
            prop.SetColor(*self._colors.get(pid, (0.8, 0.8, 0.8)))
            prop.SetAmbient(0.05)

    def set_selection(self, ids) -> None:
        self._selected = set(ids)
        for pid in self._actors:
            self._apply_color(pid)
        self.plotter.render()

    def _clear_helpers(self) -> None:
        for name in ("grid", "rulers"):
            self.plotter.remove_actor(name, render=False)
        self._grid_actor = self._ruler_actor = None

    def _update_grid(self) -> None:
        self.plotter.remove_actor("grid", render=False)
        self._grid_actor = None
        if not self._show_grid or self._last_bounds is None:
            return
        lo, hi = self._last_bounds
        size = float(max(hi[0] - lo[0], hi[1] - lo[1])) * 1.6
        step = _nice_step(size / 12)
        half = np.ceil(size / 2 / step) * step
        cx = np.round((lo[0] + hi[0]) / 2 / step) * step
        cy = np.round((lo[1] + hi[1]) / 2 / step) * step
        ticks = np.arange(-half, half + step / 2, step)
        z = lo[2]
        pts = []
        for t in ticks:
            pts += [(cx + t, cy - half, z), (cx + t, cy + half, z), (cx - half, cy + t, z), (cx + half, cy + t, z)]
        lines = pv.line_segments_from_points(np.array(pts, dtype=float))
        self._grid_actor = self.plotter.add_mesh(lines, color="#566070", opacity=0.45, name="grid",
                                                 pickable=False, render=False, reset_camera=False,
                                                 line_width=1)

    def _update_rulers(self) -> None:
        self.plotter.remove_bounds_axes() if hasattr(self.plotter, "remove_bounds_axes") else None
        if not self._show_rulers or self._last_bounds is None:
            return
        lo, hi = self._last_bounds
        self.plotter.show_grid(bounds=[lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]], color="#aab2c0",
                               xtitle="X (mm)", ytitle="Y (mm)", ztitle="Z (mm)", font_size=9,
                               render=False)

    # ----------------------------------------------------------- opções
    def set_show_edges(self, on: bool) -> None:
        self._show_edges = on
        for actor in self._actors.values():
            actor.GetProperty().SetEdgeVisibility(on)
        self.plotter.render()

    def set_show_grid(self, on: bool) -> None:
        self._show_grid = on
        self._update_grid()
        self.plotter.render()

    def set_show_rulers(self, on: bool) -> None:
        self._show_rulers = on
        self._update_rulers()
        self.plotter.render()

    # ----------------------------------------------------------- câmera
    def view(self, name: str) -> None:
        p = self.plotter
        if name == "front":
            p.view_xz(negative=False, render=False)
        elif name == "back":
            p.view_xz(negative=True, render=False)
        elif name == "side":
            p.view_yz(negative=False, render=False)
        elif name == "top":
            p.view_xy(render=False)
        else:
            p.camera_position = [(1, -1.4, 0.9), (0, 0, 0), (0, 0, 1)]
        self.frame()

    def frame(self) -> None:
        if self._last_bounds is not None:
            lo, hi = self._last_bounds
            self.plotter.reset_camera(bounds=[lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]], render=False)
        else:
            self.plotter.reset_camera(render=False)
        self.plotter.render()

    def screenshot(self, path: str | None = None):
        self.plotter.render()
        return self.plotter.screenshot(path, return_img=path is None)

    # ----------------------------------------------------------- seleção
    def _on_press(self, obj, _evt):
        self._press_pos = obj.GetEventPosition()

    def _on_release(self, obj, _evt):
        if self._press_pos is None:
            return
        x0, y0 = self._press_pos
        x1, y1 = obj.GetEventPosition()
        self._press_pos = None
        if abs(x1 - x0) > 3 or abs(y1 - y0) > 3:
            return  # foi um arrasto (rotação), não um clique
        self.part_clicked.emit(self.pick_at(x1, y1))

    def pick_at(self, x: int, y: int):
        import vtk

        if self._picker is None:
            # picker por raio (software): não depende da seleção por hardware da placa de vídeo
            self._picker = vtk.vtkCellPicker()
            self._picker.SetTolerance(0.0005)
        for pid, a in self._actors.items():
            a.SetPickable(bool(a.GetVisibility()))
        if not self._picker.Pick(x, y, 0, self.plotter.renderer):
            return None
        actor = self._picker.GetActor()
        for pid, a in self._actors.items():
            if a is actor:
                return pid
        return None

    def close(self):
        try:
            self.plotter.close()
        except Exception:  # noqa: BLE001
            pass
        return super().close()


def _nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    exp = np.floor(np.log10(raw))
    base = raw / 10 ** exp
    nice = 1 if base < 1.5 else 2 if base < 3.5 else 5 if base < 7.5 else 10
    return float(nice * 10 ** exp)
