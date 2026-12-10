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
    plane_moved = Signal(object, object)  # normal, origem (arrastado pelo usuário no 3D)
    # modo de pintura das partes
    paint_pressed = Signal(int, object)  # face, ponto 3D
    paint_dragged = Signal(int, object)
    paint_released = Signal()
    paint_hover = Signal(int, object)  # ferramenta Contorno: face e ponto sob o mouse
    polygon_drawn = Signal(object)  # pontos na tela (retângulo ou laço)
    brush_hover = Signal(object)  # ponto 3D ou None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plotter = QtInteractor(self, auto_update=False)
        layout.addWidget(self.plotter.interactor)
        self.plotter.set_background("#1a1d23", top="#3a4150")
        # FXAA: suavização de bordas barata (a SSAA renderizava 4x os pixels e pesava ao girar)
        try:
            self.plotter.enable_anti_aliasing("fxaa")
        except Exception:  # noqa: BLE001
            pass
        self._axes = self.plotter.add_axes(color="white", labels_off=False)
        self._actors: dict[str, object] = {}
        self._meshes: dict[str, int] = {}  # id da peça -> id(malha) desenhada
        self._colors: dict[str, tuple] = {}
        self._selected: set[str] = set()
        self._show_edges = False
        self._show_file_colors = True  # cores do arquivo (textura/cor por vértice) nas peças
        self._file_colored: set[str] = set()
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
        # modo de corte
        self._cut_part_id: str | None = None
        self._cut_polydata = None
        self._cut_colors = ((0.8, 0.8, 0.8), (0.4, 0.6, 0.9))
        self._plane_widget = None
        self._setting_widget = False
        # vista explodida / em corte / prévia de encaixes (só visual: não altera a geometria)
        self._centers: dict[str, np.ndarray] = {}
        self._explode = 0.0
        self._section = None  # vtkPlane ou None
        self._section_normal = np.array([0.0, 1.0, 0.0])
        self._section_origin = None
        self._ghost: set[str] = set()
        self._preview_names: list[str] = []
        self._paint_chunks = None
        self._paint_part = None
        self._old_style = None
        self._section_names: list[str] = []
        self._section_cache: dict[str, tuple] = {}
        self._part_meshes: dict[str, object] = {}
        self._visible: dict[str, bool] = {}
        self._preview_hidden: str | None = None  # peça escondida durante a prévia de base/totem
        self._preview_ghost: str | None = None  # boneco translúcido durante a prévia de base/totem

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
                self._file_colored.discard(pid)
        for p in parts:
            if self._meshes.get(p.id) != id(p.mesh):
                if p.id in self._actors:
                    self.plotter.remove_actor(self._actors.pop(p.id), render=False)
                poly = to_polydata(p.mesh)
                rgb = self._file_rgb(p)
                extra = {}
                if rgb is not None:
                    poly.cell_data["cores_arquivo"] = rgb
                    extra = {"scalars": "cores_arquivo", "rgb": True}
                actor = self.plotter.add_mesh(
                    poly, color=p.color, smooth_shading=len(p.mesh.faces) > 2000, split_sharp_edges=True,
                    feature_angle=40,
                    show_edges=self._show_edges, edge_color="#20242c", specular=0.25,
                    specular_power=20, name=f"part-{p.id}", render=False, pickable=True,
                    reset_camera=False, **extra,
                )
                self._actors[p.id] = actor
                self._meshes[p.id] = id(p.mesh)
                if rgb is not None:
                    self._file_colored.add(p.id)
                else:
                    self._file_colored.discard(p.id)
            actor = self._actors[p.id]
            actor.SetVisibility(bool(p.visible) and p.id not in (self._cut_part_id, self._paint_part, self._preview_hidden))
            self._colors[p.id] = p.color
            self._part_meshes[p.id] = p.mesh
            self._visible[p.id] = bool(p.visible)
            self._centers[p.id] = np.asarray(p.mesh.bounds).mean(axis=0) if len(p.mesh.vertices) else np.zeros(3)
            self._apply_color(p.id)
        for d in (self._centers, self._part_meshes, self._visible, self._section_cache):
            for pid in list(d):
                if pid not in wanted:
                    d.pop(pid)
        bounds = self._scene_bounds(parts)
        changed = bounds is not None and (self._last_bounds is None or not np.allclose(bounds, self._last_bounds))
        if changed:
            self._last_bounds = bounds
            self._update_grid()
            self._update_rulers()
        if bounds is None:
            self._clear_helpers()
            self._last_bounds = None
        self._apply_explode()
        self._apply_section()
        if reset_camera and bounds is not None:
            self.view("iso")
        else:
            self.plotter.render()

    def _file_rgb(self, part):
        """Cores do arquivo por face (uint8), ou None."""
        probe = getattr(part, "colors", None)
        if not self._show_file_colors or probe is None or not len(part.mesh.faces):
            return None
        try:
            return np.ascontiguousarray(probe.display_colors(part.mesh), dtype=np.uint8)
        except Exception:  # noqa: BLE001 - cor é só visual: nunca impede de mostrar a peça
            log.exception("Falha ao mostrar as cores do arquivo")
            return None

    def set_show_file_colors(self, on: bool, parts=None) -> None:
        self._show_file_colors = bool(on)
        self._meshes.clear()  # redesenha as peças com/sem as cores
        if parts is not None:
            self.set_parts(parts, self._selected)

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
        if pid in self._file_colored:  # selecionada: laranja; senão as cores do arquivo
            actor.GetMapper().SetScalarVisibility(pid not in self._selected)
        if pid in self._selected:
            prop.SetColor(*SELECT_COLOR)
            prop.SetAmbient(0.15)
        else:
            prop.SetColor(*self._colors.get(pid, (0.8, 0.8, 0.8)))
            prop.SetAmbient(0.05)
        prop.SetOpacity(0.3 if pid in self._ghost else 0.45 if pid == self._preview_ghost else 1.0)

    def set_selection(self, ids) -> None:
        self._selected = set(ids)
        for pid in self._actors:
            self._apply_color(pid)
        if self._section is not None:
            self._apply_section()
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
        if self._last_bounds is not None and self._explode > 0:
            lo, hi = self._last_bounds
            pad = (hi - lo) * self._explode * 0.6
            lo, hi = lo - pad, hi + pad
            self.plotter.reset_camera(bounds=[lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]], render=False)
        elif self._last_bounds is not None:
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
        if self._cut_part_id is not None or self.in_paint_mode:
            self._press_pos = None
            return  # no modo de corte/pintura o clique tem outra função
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

    # ----------------------------------------------------------- corte
    @property
    def in_cut_mode(self) -> bool:
        return self._cut_part_id is not None

    def enter_cut_mode(self, part, plane, other_color) -> None:
        """Mostra o plano e a prévia do corte.

        Desempenho: a prévia NÃO recorta a malha. Ela pinta cada vértice conforme
        o lado do plano (um array numérico atualizado em milissegundos), então
        mover o plano ou girar a câmera continua leve mesmo em malhas grandes.
        O plano desenhado não é clicável: arrastar sobre o modelo sempre gira a
        câmera; o plano só se move pelas alças (esfera = mover, seta = girar).
        """
        self.exit_cut_mode(render=False)
        self._cut_part_id = part.id
        self._cut_colors = (part.color, other_color)
        actor = self._actors.get(part.id)
        if actor is not None:
            actor.SetVisibility(False)
        lo, hi = part.mesh.bounds
        self._cut_size = float(np.linalg.norm(hi - lo)) * 0.75
        poly = to_polydata(part.mesh)
        smooth = len(part.mesh.faces) > 2000
        if smooth:  # normais calculadas uma única vez
            poly = poly.compute_normals(split_vertices=True, feature_angle=40, cell_normals=False)
        poly.point_data["lado"] = np.ones(poly.n_points)
        from matplotlib.colors import ListedColormap
        cmap = ListedColormap([self._cut_colors[1], self._cut_colors[0]])
        prev = self.plotter.add_mesh(
            poly, scalars="lado", cmap=cmap, clim=[-1e-9, 1e-9], show_scalar_bar=False,
            smooth_shading=False, specular=0.25, name="cut-preview", pickable=False, render=False, reset_camera=False,
            interpolate_before_map=True,
        )
        if smooth:
            prev.GetProperty().SetInterpolationToPhong()
        self._cut_polydata = poly
        self._cut_points = np.asarray(poly.points)
        pad = (hi - lo) * 0.15 + 1e-6
        bounds = [lo[0] - pad[0], hi[0] + pad[0], lo[1] - pad[1], hi[1] + pad[1], lo[2] - pad[2], hi[2] + pad[2]]
        self._plane_widget = self.plotter.add_plane_widget(
            self._on_widget, normal=tuple(plane.n), origin=tuple(plane.o), bounds=bounds, factor=1.0,
            color="#ffb347", implicit=True, normal_rotation=True, origin_translation=True,
            outline_translation=False, interaction_event="always", outline_opacity=0.0, test_callback=False,
        )
        w = self._plane_widget
        if hasattr(w, "SetDrawPlane"):
            w.SetDrawPlane(False)  # o plano visível é um ator próprio, não clicável
        if hasattr(w, "SetOutlineTranslation"):
            w.SetOutlineTranslation(False)
        if hasattr(w, "GetOutlineProperty"):
            w.GetOutlineProperty().SetOpacity(0.0)
        if hasattr(w, "GetEdgesProperty"):
            w.GetEdgesProperty().SetOpacity(0.0)
        self.update_cut_preview(plane, True)

    def _on_widget(self, normal, origin):
        if self._setting_widget:
            return
        self.plane_moved.emit(np.asarray(normal, float), np.asarray(origin, float))

    def set_cut_plane(self, plane) -> None:
        """Move o plano 3D para refletir os controles do painel."""
        if self._plane_widget is None:
            return
        self._setting_widget = True
        try:
            self._plane_widget.SetNormal(*[float(x) for x in plane.n])
            self._plane_widget.SetOrigin(*[float(x) for x in plane.o])
        finally:
            self._setting_widget = False

    def _draw_plane(self, plane) -> None:
        quad = pv.Plane(center=tuple(plane.o), direction=tuple(plane.n),
                        i_size=self._cut_size, j_size=self._cut_size)
        self.plotter.add_mesh(quad, color=(1.0, 0.7, 0.3), opacity=0.22, name="cut-plane", pickable=False,
                              render=False, reset_camera=False, show_edges=False, lighting=False)
        edge = quad.extract_feature_edges(boundary_edges=True, feature_edges=False, manifold_edges=False)
        self.plotter.add_mesh(edge, color=(1.0, 0.6, 0.2), line_width=2, name="cut-plane-edge",
                              pickable=False, render=False, reset_camera=False)

    def update_cut_preview(self, plane, show: bool) -> None:
        if self._cut_polydata is None:
            return
        side = (self._cut_points - plane.o) @ plane.n if show else np.ones(len(self._cut_points))
        arr = self._cut_polydata.point_data["lado"]
        arr[:] = side
        self._cut_polydata.Modified()
        self._draw_plane(plane)
        self.plotter.render()

    def exit_cut_mode(self, render: bool = True) -> None:
        if self._plane_widget is not None:
            self.plotter.clear_plane_widgets()
            self._plane_widget = None
        for name in ("cut-preview", "cut-plane", "cut-plane-edge"):
            self.plotter.remove_actor(name, render=False)
        if self._cut_part_id and self._cut_part_id in self._actors:
            self._actors[self._cut_part_id].SetVisibility(True)
        self._cut_part_id = None
        self._cut_polydata = None
        self._cut_points = None
        if render:
            self.plotter.render()

    # ------------------------------------------------- vista explodida
    def explode_offset(self, pid: str) -> np.ndarray:
        if self._explode <= 0 or self._last_bounds is None or pid not in self._centers:
            return np.zeros(3)
        center = self._last_bounds.mean(axis=0)
        return (self._centers[pid] - center) * self._explode

    def set_explode(self, factor: float) -> None:
        """Afasta as peças do centro (0 = montado). Só move o desenho, nunca a malha."""
        self._explode = max(0.0, float(factor))
        self._apply_explode()
        self.frame()  # enquadra as peças afastadas

    def _apply_explode(self) -> None:
        for pid, actor in self._actors.items():
            actor.SetPosition(*self.explode_offset(pid))
            sa = self.plotter.actors.get(f"section-{pid}")
            if sa is not None:
                sa.SetPosition(*self.explode_offset(pid))

    # ---------------------------------------------------- vista em corte
    def set_section(self, on: bool, origin=None, normal=None) -> None:
        """Corta o desenho ao meio para ver o interior (pinos dentro das cavidades)."""
        if not on:
            self._section = None
        else:
            import vtk
            self._section = vtk.vtkPlane()
            if normal is not None:
                self._section_normal = np.asarray(normal, float) / (np.linalg.norm(normal) or 1.0)
            self._section_origin = None if origin is None else np.asarray(origin, float)
        self._apply_section()
        self.plotter.render()

    @property
    def section_on(self) -> bool:
        return self._section is not None

    def _section_plane(self):
        o = self._section_origin
        if o is None:
            o = self._last_bounds.mean(axis=0) if self._last_bounds is not None else np.zeros(3)
        return np.asarray(o, float), self._section_normal

    def _apply_section(self) -> None:
        """Vista em corte com tampa: cada peça é cortada de verdade (só para desenhar),
        então o pino, a cavidade e a folga entre eles aparecem nítidos em cores diferentes.
        A malha das peças no projeto não muda."""
        import vtk
        for name in list(self._section_names):
            self.plotter.remove_actor(name, render=False)
        self._section_names = []
        if self._section is not None:
            o, n = self._section_plane()
            self._section.SetOrigin(*o)
            self._section.SetNormal(*n)
        for pid, actor in self._actors.items():
            visible = self._visible.get(pid, True) and pid not in (self._cut_part_id, self._paint_part,
                                                                   self._preview_hidden)
            if self._section is None or not visible:
                actor.SetVisibility(visible)
                continue
            half = self._section_half(pid)
            if half is None:  # malha que não é sólida: recorta só o desenho
                actor.SetVisibility(True)
                actor.GetMapper().RemoveAllClippingPlanes()
                actor.GetMapper().AddClippingPlane(self._section)
                continue
            actor.SetVisibility(False)
            if len(half.faces) == 0:
                continue
            name = f"section-{pid}"
            color = SELECT_COLOR if pid in self._selected else self._colors.get(pid, (0.8, 0.8, 0.8))
            sa = self.plotter.add_mesh(to_polydata(half), color=color, specular=0.2, name=name, pickable=False,
                                       render=False, reset_camera=False)
            sa.SetPosition(*self.explode_offset(pid))
            self._section_names.append(name)
        for pid, actor in self._actors.items():
            if self._section is None:
                actor.GetMapper().RemoveAllClippingPlanes()
        for name in self._preview_names:  # prévia (ainda não aplicada): recorte simples do desenho
            actor = self.plotter.actors.get(name)
            if actor is None:
                continue
            actor.GetMapper().RemoveAllClippingPlanes()
            if self._section is not None:
                actor.GetMapper().AddClippingPlane(self._section)
        del vtk

    def _section_half(self, pid):
        mesh = self._part_meshes.get(pid)
        if mesh is None:
            return None
        o, n = self._section_plane()
        key = (tuple(np.round(o, 6)), tuple(np.round(n, 6)))
        hit = self._section_cache.get(pid)
        if hit is not None and hit[0] is mesh and hit[1] == key:
            return hit[2]
        try:
            from ..connectors.shapes import to_manifold, to_trimesh
            m = to_manifold(mesh)
            if m.status().name != "NoError" or m.is_empty():
                half = None
            else:
                half = to_trimesh(m.trim_by_plane(tuple(float(x) for x in n), float(np.dot(n, o))))
        except Exception as exc:  # noqa: BLE001
            log.debug("vista em corte sem tampa para %s: %s", pid, exc)
            half = None
        self._section_cache[pid] = (mesh, key, half)
        return half

    # ------------------------------------------------ prévia de encaixes
    def set_ghost(self, ids) -> None:
        """Deixa estas peças semitransparentes (para ver os encaixes por dentro)."""
        self._ghost = set(ids)
        for pid in self._actors:
            self._apply_color(pid)
        self.plotter.render()

    def show_connector_preview(self, pins, cavities, pin_part=None, cav_part=None) -> None:
        self.clear_connector_preview(render=False)
        for i, m in enumerate(pins):
            name = f"conn-pin-{i}"
            a = self.plotter.add_mesh(to_polydata(m), color="#ff9a3c", specular=0.3, name=name, pickable=False,
                                      render=False, reset_camera=False)
            a.SetPosition(*self.explode_offset(pin_part))
            self._preview_names.append(name)
        for i, m in enumerate(cavities):
            name = f"conn-cav-{i}"
            a = self.plotter.add_mesh(to_polydata(m), color="#38c6e8", opacity=0.45, name=name, pickable=False,
                                      render=False, reset_camera=False)
            a.SetPosition(*self.explode_offset(cav_part))
            self._preview_names.append(name)
        self._apply_section()
        self.plotter.render()

    def clear_connector_preview(self, render: bool = True) -> None:
        for name in self._preview_names:
            self.plotter.remove_actor(name, render=False)
        self._preview_names = []
        if render:
            self.plotter.render()

    # ------------------------------------------------- pintura das partes
    @property
    def in_paint_mode(self) -> bool:
        return getattr(self, "_paint_chunks", None) is not None

    def enter_paint_mode(self, part_id: str, mesh, rgb: np.ndarray) -> None:
        """Mostra a malha com uma cor por face e liga o pincel.

        Botão esquerdo: ferramenta atual. Botão direito: girar. Roda: zoom. Meio: mover.

        Desempenho (malhas de milhões de triângulos):
        * a malha é dividida em blocos; pintar só reenvia à placa de vídeo os blocos que mudaram;
        * os movimentos do mouse são juntados e processados no máximo ~40 vezes por segundo,
          com um único desenho da tela por vez (antes cada evento pintava e redesenhava);
        * o cursor do pincel é criado uma vez e só muda de lugar.
        """
        import vtk
        from PySide6.QtCore import QTimer
        from vtk.util.numpy_support import vtk_to_numpy
        self.exit_paint_mode(render=False)
        self._paint_part = part_id
        if part_id in self._actors:
            self._actors[part_id].SetVisibility(False)
        faces = np.asarray(mesh.faces)
        verts = np.asarray(mesh.vertices, dtype=np.float64)
        groups = _spatial_chunks(np.asarray(mesh.triangles_center), max_faces=40000)
        self._paint_chunks = []  # (faces globais, actor, array vtk, view numpy)
        self._chunk_of = np.empty(len(faces), dtype=np.int32)
        self._local_of = np.empty(len(faces), dtype=np.int64)
        self._paint_picker = vtk.vtkCellPicker()
        self._paint_picker.SetTolerance(0.0005)
        self._paint_picker.PickFromListOn()
        rgb = np.asarray(rgb, dtype=np.uint8)
        for k, idx in enumerate(groups):
            f = faces[idx]
            used, inv = np.unique(f.ravel(), return_inverse=True)
            cells = np.hstack([np.full((len(idx), 1), 3, dtype=np.int64), inv.reshape(-1, 3)])
            poly = pv.PolyData(verts[used], cells.ravel())
            poly.cell_data["rgb"] = rgb[idx]
            actor = self.plotter.add_mesh(poly, scalars="rgb", rgb=True, name=f"paint-{k}", pickable=True,
                                          render=False, reset_camera=False, specular=0.15)
            actor.GetProperty().SetInterpolationToFlat()
            arr = poly.GetCellData().GetArray("rgb")
            loc = vtk.vtkStaticCellLocator()
            loc.SetDataSet(poly)
            loc.BuildLocator()
            self._paint_picker.AddLocator(loc)
            self._paint_picker.AddPickList(actor)
            self._paint_chunks.append((idx, actor, arr, vtk_to_numpy(arr), loc))
            self._chunk_of[idx] = k
            self._local_of[idx] = np.arange(len(idx))
        self._actor_chunk = {id(c[1]): k for k, c in enumerate(self._paint_chunks)}
        self._paint_tool = "pincel"
        self._paint_radius = 3.0
        self._stroke = None
        self._poly_points = []
        self._pending_move = None
        self._needs_render = False
        cursor = pv.Sphere(radius=1.0, theta_resolution=24, phi_resolution=12)
        self._cursor_actor = self.plotter.add_mesh(cursor, color="white", style="wireframe", line_width=1,
                                                   opacity=0.6, name="paint-cursor", pickable=False,
                                                   render=False, reset_camera=False, lighting=False)
        self._cursor_actor.SetVisibility(False)
        self._paint_timer = QTimer(self)
        self._paint_timer.setInterval(25)
        self._paint_timer.timeout.connect(self._paint_tick)
        self._paint_timer.start()
        self._install_paint_style()
        self.plotter.render()

    def set_paint_tool(self, tool: str, radius: float) -> None:
        if not self.in_paint_mode:
            return
        self._paint_tool = tool
        self._paint_radius = float(radius)
        self._cursor_actor.SetScale(self._paint_radius)
        if tool not in ("pincel", "inteligente"):
            self._cursor_actor.SetVisibility(False)
        self.request_render()

    def request_render(self) -> None:
        """Redesenha no próximo ciclo (junta vários pedidos num desenho só)."""
        self._needs_render = True

    def update_paint_colors(self, rgb: np.ndarray, render: bool = True) -> None:
        """Troca todas as cores (``rgb``: uma linha por face)."""
        if not self.in_paint_mode:
            return
        for idx, _actor, arr, view, _loc in self._paint_chunks:
            view[:] = rgb[idx]
            arr.Modified()
        self.plotter.render() if render else self.request_render()

    def set_face_colors(self, faces, colors, render: bool = False) -> None:
        """Troca a cor só destas faces; só os blocos afetados são reenviados à placa de vídeo."""
        if not self.in_paint_mode or len(faces) == 0:
            return
        faces = np.asarray(faces, dtype=np.int64)
        colors = np.asarray(colors, dtype=np.uint8)
        ch = self._chunk_of[faces]
        for k in np.unique(ch):
            m = ch == k
            _idx, _actor, arr, view, _loc = self._paint_chunks[k]
            view[self._local_of[faces[m]]] = colors[m]
            arr.Modified()
        self.plotter.render() if render else self.request_render()

    def pick_paint(self, x: int, y: int):
        if not self.in_paint_mode:
            return None, None
        if not self._paint_picker.Pick(x, y, 0, self.plotter.renderer):
            return None, None
        cid = self._paint_picker.GetCellId()
        k = self._actor_chunk.get(id(self._paint_picker.GetActor()))
        if cid < 0 or k is None:
            return None, None
        return int(self._paint_chunks[k][0][cid]), np.array(self._paint_picker.GetPickPosition())

    def world_to_display(self, pts: np.ndarray) -> np.ndarray:
        """Projeta pontos 3D para a tela (pixels do VTK, origem embaixo à esquerda)."""
        ren = self.plotter.renderer
        cam = ren.GetActiveCamera()
        w, h = ren.GetSize()
        aspect = w / max(h, 1)
        m = np.array([[cam.GetCompositeProjectionTransformMatrix(aspect, -1, 1).GetElement(i, j)
                       for j in range(4)] for i in range(4)])
        hp = np.c_[pts, np.ones(len(pts))] @ m.T
        ndc = hp[:, :2] / hp[:, 3:4]
        ox, oy = ren.GetOrigin()
        return np.c_[(ndc[:, 0] + 1) * 0.5 * w + ox, (ndc[:, 1] + 1) * 0.5 * h + oy]

    def camera_info(self):
        cam = self.plotter.renderer.GetActiveCamera()
        par = np.array(cam.GetDirectionOfProjection()) if cam.GetParallelProjection() else None
        return np.array(cam.GetPosition()), par

    def _paint_tick(self) -> None:
        """Processa o último movimento do mouse (os intermediários são descartados)."""
        pending, self._pending_move = self._pending_move, None
        try:
            if pending is not None:
                x, y, stroke = pending
                if stroke in ("retangulo", "laco"):
                    self._draw_lasso(stroke)
                elif self._paint_tool == "contorno":
                    face, pt = self.pick_paint(x, y)
                    if face is not None:
                        self.paint_hover.emit(face, pt)
                elif self._paint_tool in ("pincel", "inteligente"):
                    face, pt = self.pick_paint(x, y)
                    # o cursor anda primeiro: se a pintura falhar, ele continua seguindo o mouse
                    self._move_cursor(pt)
                    if face is not None and stroke in ("pincel", "inteligente"):
                        self.paint_dragged.emit(face, pt)
        except Exception:  # noqa: BLE001
            log.exception("falha ao processar o movimento do pincel")
        finally:
            if self._needs_render:
                self._needs_render = False
                self.plotter.render()

    def _move_cursor(self, pt) -> None:
        if pt is None:
            if self._cursor_actor.GetVisibility():
                self._cursor_actor.SetVisibility(False)
                self.request_render()
            return
        self._cursor_actor.SetPosition(*pt)
        self._cursor_actor.SetScale(self._paint_radius)
        self._cursor_actor.SetVisibility(True)
        self.request_render()

    def _install_paint_style(self) -> None:
        import vtk
        view = self

        class PaintStyle(vtk.vtkInteractorStyleTrackballCamera):
            def __init__(self):
                super().__init__()
                self.AddObserver("LeftButtonPressEvent", self._left_down)
                self.AddObserver("LeftButtonReleaseEvent", self._left_up)
                self.AddObserver("MouseMoveEvent", self._move)
                self.AddObserver("RightButtonPressEvent", self._right_down)
                self.AddObserver("RightButtonReleaseEvent", lambda o, e: self.OnLeftButtonUp())
                self.AddObserver("LeaveEvent", self._leave)

            def _leave(self, obj, evt):
                # o mouse saiu da janela no meio da pincelada: encerra (o botão pode ser solto fora)
                if view._stroke in ("pincel", "inteligente"):
                    self._left_up(obj, evt)
                view._cursor_actor.SetVisibility(False)
                view.request_render()

            def _pos(self):
                return self.GetInteractor().GetEventPosition()

            def _right_down(self, obj, evt):
                view._cursor_actor.SetVisibility(False)
                self.OnLeftButtonDown()

            def _left_down(self, obj, evt):
                if view._stroke is not None:
                    # a soltura anterior se perdeu (duplo clique rápido, botão solto fora da
                    # janela): fecha a pincelada antiga antes de começar outra
                    self._left_up(obj, evt)
                tool = view._paint_tool
                if tool == "girar":
                    self.OnLeftButtonDown()
                    return
                x, y = self._pos()
                if tool in ("retangulo", "laco"):
                    view._poly_points = [(x, y)]
                    view._stroke = tool
                    return
                face, pt = view.pick_paint(x, y)
                if tool in ("contorno", "ia"):  # clique simples, sem arrastar
                    if face is not None:
                        view.paint_pressed.emit(face, pt)
                    return
                view._stroke = tool
                if face is not None:
                    view.paint_pressed.emit(face, pt)

            def _left_up(self, obj, evt):
                tool = view._stroke
                view._stroke = None
                if tool is None:
                    self.OnLeftButtonUp()
                    return
                view._pending_move = None
                if tool in ("retangulo", "laco"):
                    pts = view._poly_points
                    view._poly_points = []
                    view.plotter.remove_actor("paint-lasso", render=False)
                    if tool == "retangulo" and len(pts) >= 2:
                        (x0, y0), (x1, y1) = pts[0], pts[-1]
                        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                    if len(pts) >= 3:
                        view.polygon_drawn.emit(pts)
                    view.request_render()
                    return
                view.paint_released.emit()

            def _move(self, obj, evt):
                tool = view._stroke
                x, y = self._pos()
                if tool in ("retangulo", "laco"):
                    if tool == "laco":
                        view._poly_points.append((x, y))
                    else:
                        view._poly_points = [view._poly_points[0], (x, y)]
                    view._pending_move = (x, y, tool)
                    return
                if tool in ("pincel", "inteligente"):
                    view._pending_move = (x, y, tool)
                    return
                if view._paint_tool in ("pincel", "inteligente", "contorno"):
                    view._pending_move = (x, y, None)  # só o cursor / o contorno
                self.OnMouseMove()

        # Pelo próprio PyVista (iren.style), não direto no VTK: um duplo clique faz o PyVista
        # reaplicar "o estilo dele", e antes isso trocava o pincel pela rotação comum
        # (a bolinha do pincel parava de seguir o mouse).
        self._old_style = self.plotter.iren.style
        self._paint_style = PaintStyle()
        self.plotter.iren.style = self._paint_style

    def _draw_lasso(self, tool) -> None:
        pts = list(self._poly_points)
        if tool == "retangulo" and len(pts) >= 2:
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if len(pts) < 2:
            return
        import vtk
        points = vtk.vtkPoints()
        for x, y in pts + [pts[0]]:
            points.InsertNextPoint(x, y, 0)
        line = vtk.vtkPolyLine()
        line.GetPointIds().SetNumberOfIds(points.GetNumberOfPoints())
        for i in range(points.GetNumberOfPoints()):
            line.GetPointIds().SetId(i, i)
        cells = vtk.vtkCellArray()
        cells.InsertNextCell(line)
        pd = vtk.vtkPolyData()
        pd.SetPoints(points)
        pd.SetLines(cells)
        if getattr(self, "_lasso_actor", None) is None or self.plotter.actors.get("paint-lasso") is None:
            mapper = vtk.vtkPolyDataMapper2D()
            actor = vtk.vtkActor2D()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(1.0, 0.85, 0.3)
            actor.GetProperty().SetLineWidth(2)
            self._lasso_actor = actor
            self.plotter.add_actor(actor, name="paint-lasso", reset_camera=False, render=False, pickable=False)
        self._lasso_actor.GetMapper().SetInputData(pd)
        self.request_render()

    def show_contour(self, kind: str, points, ok: bool = True) -> None:
        """Desenha (ou apaga, com points=None) a linha do contorno: kind = "hover" ou "pin"."""
        name = f"contour-{kind}"
        polys = getattr(self, "_contour_polys", None)
        if polys is None:
            polys = self._contour_polys = {}
        if points is None or len(points) < 2:
            if name in self.plotter.actors:
                self.plotter.remove_actor(name, render=False)
            polys.pop(kind, None)
            self.request_render()
            return
        pts = np.asarray(points, float)
        if pts.ndim == 3:  # segmentos soltos (k, 2, 3): linha reta dentro de cada triângulo
            k = len(pts)
            pts = pts.reshape(-1, 3)
            lines = np.c_[np.full(k, 2), np.arange(0, 2 * k, 2), np.arange(1, 2 * k, 2)].ravel()
        else:
            n = len(pts)
            lines = np.r_[n + 1, np.arange(n), 0]
        color = ("#ffd34d" if ok else "#ff6b6b") if kind == "hover" else "#4dd2ff"
        if kind in polys and name in self.plotter.actors:
            poly = polys[kind]
            poly.points = pts
            poly.lines = lines
            self.plotter.actors[name].GetProperty().SetColor(pv.Color(color).float_rgb)
        else:
            poly = pv.PolyData(pts, lines=lines)
            polys[kind] = poly
            self.plotter.add_mesh(poly, color=color, line_width=4, name=name, pickable=False,
                                  reset_camera=False, render=False, lighting=False)
        self.request_render()

    def exit_paint_mode(self, render: bool = True) -> None:
        if not self.in_paint_mode:
            return
        self._paint_timer.stop()
        for k in range(len(self._paint_chunks)):
            self.plotter.remove_actor(f"paint-{k}", render=False)
        for name in ("paint-cursor", "paint-lasso", "contour-hover", "contour-pin"):
            self.plotter.remove_actor(name, render=False)
        self._contour_polys = {}
        self._lasso_actor = None
        if getattr(self, "_old_style", None) is not None:
            self.plotter.iren.style = self._old_style
            self._old_style = None
        pid = self._paint_part
        if pid in self._actors:
            self._actors[pid].SetVisibility(self._visible.get(pid, True))
        self._paint_chunks = None
        self._paint_part = None
        if render:
            self.plotter.render()

    # ----------------------------------------------------- prévia de peça nova
    PREVIEW_COLOR = (0.42, 0.85, 0.55)

    def begin_preview(self, hide_id: str | None = None, ghost_id: str | None = None) -> None:
        """Entra no modo de prévia (base/totem). ``hide_id`` esconde a peça sendo editada;
        ``ghost_id`` deixa o boneco translúcido para ver o rebaixo e os pinos."""
        self._preview_hidden = hide_id
        self._preview_ghost = ghost_id
        if hide_id in self._actors:
            self._actors[hide_id].SetVisibility(False)
        self._apply_color(ghost_id) if ghost_id in self._actors else None
        self.plotter.render()

    def show_preview(self, mesh, reset_camera: bool = False) -> None:
        self.plotter.remove_actor("base-preview", render=False)
        if mesh is not None:
            self.plotter.add_mesh(to_polydata(mesh), color=self.PREVIEW_COLOR, smooth_shading=False,
                                  specular=0.3, specular_power=20, name="base-preview", pickable=False,
                                  render=False, reset_camera=False)
            if reset_camera:
                lo, hi = mesh.bounds
                if self._last_bounds is not None:
                    lo = np.minimum(lo, self._last_bounds[0])
                    hi = np.maximum(hi, self._last_bounds[1])
                self.plotter.reset_camera(bounds=[lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]], render=False)
        self.plotter.render()

    def end_preview(self) -> None:
        self.plotter.remove_actor("base-preview", render=False)
        hidden = self._preview_hidden
        self._preview_hidden = None
        ghost = self._preview_ghost
        self._preview_ghost = None
        if ghost in self._actors:
            self._apply_color(ghost)
        if hidden in self._actors:
            self._actors[hidden].SetVisibility(self._visible.get(hidden, True))
        self.plotter.render()

    def close(self):
        try:
            self.plotter.close()
        except Exception:  # noqa: BLE001
            pass
        return super().close()


def _spatial_chunks(centers: np.ndarray, max_faces: int = 40000) -> list[np.ndarray]:
    """Divide as faces em blocos vizinhos no espaço (corta ao meio no eixo mais comprido)."""
    out = []
    stack = [np.arange(len(centers))]
    while stack:
        idx = stack.pop()
        if len(idx) <= max_faces:
            out.append(idx)
            continue
        c = centers[idx]
        ax = int(np.argmax(c.max(axis=0) - c.min(axis=0)))
        order = np.argsort(c[:, ax], kind="stable")
        half = len(idx) // 2
        stack += [idx[order[:half]], idx[order[half:]]]
    return out


def _nice_step(raw: float) -> float:
    if raw <= 0:
        return 1.0
    exp = np.floor(np.log10(raw))
    base = raw / 10 ** exp
    nice = 1 if base < 1.5 else 2 if base < 3.5 else 5 if base < 7.5 else 10
    return float(nice * 10 ** exp)
