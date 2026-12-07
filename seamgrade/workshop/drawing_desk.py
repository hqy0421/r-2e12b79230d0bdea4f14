"""Tk desktop workbench for editing deltas, walking seams and exporting patterns."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from seamgrade import model, patterns, walking


SAMPLE = Path(__file__).resolve().parents[1] / "samples" / "lantern.json"
INK = "#203443"
PAPER = "#f8faf8"
SEW = "#396e94"
MARK = "#a34b31"
PAIR = ("#7b4ea3", "#137d6a")


class Desk(ttk.Frame):
    def __init__(self, root, project, path=None):
        super().__init__(root, padding=12)
        self.root = root
        self.project = project
        self.path = path
        self.dirty = False
        self.proof = None
        self.point = tk.StringVar()
        self.dx, self.dy = tk.StringVar(), tk.StringVar()
        self.reverse = tk.BooleanVar()
        self.tolerance = tk.StringVar(value="1")
        self.distance = tk.DoubleVar(value=0)
        self.status = tk.StringVar()
        self.point_label = tk.StringVar()
        self.walk_label = tk.StringVar()
        self.pack(fill="both", expand=True)
        self.make_ui()
        self.reset_project()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def make_ui(self):
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Heading.TLabel", font=("TkDefaultFont", 12, "bold"), foreground=INK)
        style.configure("Treeview", rowheight=18)

        # Pack the bottom status strip first (side="bottom") so a rejection
        # message always keeps its natural height; the top bar and the
        # expanding viewport are packed afterwards and share the remainder.
        self.status_bar = ttk.Frame(self)
        self.status_bar.pack(side="bottom", fill="x")
        ttk.Separator(self.status_bar).pack(fill="x", pady=(10, 5))
        self.status_label = ttk.Label(self.status_bar, textvariable=self.status,
                                      wraplength=1080)
        self.status_label.pack(fill="x", anchor="w")
        self.status_bar.bind(
            "<Configure>",
            lambda event: self.status_label.configure(wraplength=max(240, event.width - 4)))

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 8))
        for title, action in (("Open project…", self.open_dialog),
                              ("Save project", self.save_dialog),
                              ("Save as…", lambda: self.save_dialog(save_as=True)),
                              ("Export SVG…", self.export_dialog)):
            ttk.Button(bar, text=title, command=action).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Open workroom…", command=self.open_workroom).pack(side="left", padx=(0, 6))
        ttk.Label(bar, text="Size").pack(side="left", padx=(16, 6))
        self.size_box = ttk.Combobox(bar, state="readonly", width=8)
        self.size_box.pack(side="left")
        self.size_box.bind("<<ComboboxSelected>>", self.size_changed)

        viewport = ttk.Panedwindow(self, orient="horizontal")
        viewport.pack(fill="both", expand=True)
        preview = ttk.Frame(viewport)
        viewport.add(preview, weight=4)
        panel = ttk.Frame(viewport, padding=(12, 2, 0, 2))
        viewport.add(panel, weight=1)

        self.canvas = tk.Canvas(preview, width=690, height=520, bg=PAPER, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.draw)
        ttk.Label(preview, text="Solid · cut     Dashed · sew     Rust · notch     Purple / teal · paired walk").pack(
            anchor="w", pady=(6, 0))

        ttk.Label(panel, text="Grading points", style="Heading.TLabel").pack(anchor="w")
        self.piece_box = self.combo(panel, self.piece_changed)
        self.point_box = self.combo(panel, self.point_changed, self.point)
        ttk.Label(panel, textvariable=self.point_label).pack(anchor="w", pady=(4, 0))
        coords = ttk.Frame(panel)
        coords.pack(fill="x", pady=(2, 4))
        self.x_entry = ttk.Entry(coords, width=9, textvariable=self.dx)
        self.y_entry = ttk.Entry(coords, width=9, textvariable=self.dy)
        self.x_entry.pack(side="left", padx=(0, 4))
        self.y_entry.pack(side="left")
        self.point_button = ttk.Button(coords, text="Apply", command=self.apply_point)
        self.point_button.pack(side="left", padx=4)

        ttk.Separator(panel).pack(fill="x", pady=(8, 6))
        ttk.Label(panel, text="Seam walk", style="Heading.TLabel").pack(anchor="w")
        self.match_box = self.combo(panel, self.match_changed)
        ttk.Label(panel, text="First side · 1–3 connected edges").pack(anchor="w", pady=(2, 0))
        self.left_list = self.edge_list(panel)
        ttk.Label(panel, text="Second side · 1–3 connected edges").pack(anchor="w", pady=(2, 0))
        self.right_list = self.edge_list(panel)
        ttk.Label(panel,
                  text="Up to 3 connected edges per side.\n"
                       "A disconnected pick is rejected and keeps the pair.",
                  wraplength=310, foreground="#5a6b78",
                  font=("TkDefaultFont", 8), justify="left").pack(anchor="w", pady=(2, 0))
        opts = ttk.Frame(panel)
        opts.pack(fill="x", pady=(3, 3))
        ttk.Checkbutton(opts, text="Reverse second side", variable=self.reverse).pack(side="left")
        ttk.Entry(opts, width=5, textvariable=self.tolerance).pack(side="left", padx=(4, 2))
        ttk.Label(opts, text="mm").pack(side="left")
        self.pair_button = ttk.Button(panel, text="Apply pairing", command=self.apply_match)
        self.pair_button.pack(anchor="w")
        ttk.Label(panel, textvariable=self.walk_label, wraplength=300).pack(anchor="w", pady=(3, 0))
        self.stations = ttk.Treeview(panel, columns=("left", "right", "delta"), height=3)
        self.stations.heading("#0", text="Notch")
        self.stations.column("#0", width=96, minwidth=60)
        for key, title in (("left", "First"), ("right", "Second"), ("delta", "Δ mm")):
            self.stations.heading(key, text=title)
            self.stations.column(key, width=60, anchor="e")
        self.stations.pack(fill="x", pady=(3, 0))
        self.slider = ttk.Scale(panel, variable=self.distance, from_=0, to=1, command=self.walk_cursor)
        self.slider.pack(fill="x", pady=(4, 0))
        self.cursor_label = ttk.Label(panel)
        self.cursor_label.pack(anchor="w")

    def combo(self, parent, callback=None, variable=None):
        box = ttk.Combobox(parent, state="readonly", textvariable=variable, width=31)
        box.pack(fill="x", pady=(2, 2))
        if callback:
            box.bind("<<ComboboxSelected>>", callback)
        return box

    def edge_list(self, parent):
        """Multi-select list of every authored edge for one pairing side."""
        frame = ttk.Frame(parent)
        frame.pack(fill="x", pady=(1, 2))
        listbox = tk.Listbox(frame, height=3, selectmode=tk.EXTENDED,
                             exportselection=False, activestyle="dotbox",
                             font=("TkDefaultFont", 9), relief="solid", borderwidth=1)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=listbox.yview)
        listbox.configure(yscrollcommand=scrollbar.set)
        listbox.pack(side="left", fill="x", expand=True)
        scrollbar.pack(side="right", fill="y")
        return listbox

    def reset_project(self):
        self.size_box["values"] = self.project.sizes
        self.size_box.set(self.project.base)
        self.piece_ids = tuple(self.project.pieces)
        self.piece_box["values"] = [f"{self.project.pieces[key].name} · {key}" for key in self.piece_ids]
        self.piece_box.current(0)
        self.bindings = tuple(model.Side(piece.id, edge.id)
                              for piece in self.project.pieces.values() for edge in piece.edges)
        labels = [f"{side.piece} / {side.edge}" for side in self.bindings]
        for listbox in (self.left_list, self.right_list):
            listbox.delete(0, "end")
            for label in labels:
                listbox.insert("end", label)
        self.refresh_matches()
        self.piece_changed()

    def select_side_in_list(self, listbox, side):
        wanted = {(side.piece, edge_id) for edge_id in side.edges}
        listbox.selection_clear(0, "end")
        first = None
        for index, binding in enumerate(self.bindings):
            if (binding.piece, binding.edge) in wanted:
                listbox.selection_set(index)
                if first is None:
                    first = index
        if first is not None:
            listbox.see(first)

    def side_from_list(self, listbox):
        indices = list(listbox.curselection())
        if not indices:
            return None
        if len(indices) > model.MAX_SIDE_EDGES:
            raise ValueError(
                f"Each side may select at most {model.MAX_SIDE_EDGES} connected edges")
        chosen = [self.bindings[index] for index in indices]
        piece_id = chosen[0].piece
        if any(binding.piece != piece_id for binding in chosen):
            raise ValueError("All edges of one side must belong to the same piece")
        return model.Side(piece_id, [binding.edge for binding in chosen])

    def refresh_matches(self, select=0):
        self.match_box["values"] = [row.name + " · " + row.id for row in self.project.matches] + ["New pairing…"]
        self.match_box.current(select)
        self.match_changed()

    def piece_changed(self, event=None):
        key = self.piece_ids[self.piece_box.current()]
        self.point_box["values"] = tuple(self.project.pieces[key].points)
        self.point_box.current(0)
        self.size_changed()

    def size_changed(self, event=None):
        self.proof = patterns.prepare(self.project, self.size_box.get())
        self.distance.set(0)
        self.point_changed()
        self.refresh_walk()

    def point_changed(self, event=None):
        key = self.piece_ids[self.piece_box.current()]
        point = self.point.get()
        size = self.size_box.get()
        base = size == self.project.base
        x, y = self.project.pieces[key].points[point] if base else self.project.offset(size, key, point)
        self.point_label.set("Base X / Y (mm)" if base else "Base-relative ΔX / ΔY (mm)")
        self.dx.set(f"{x:.8g}")
        self.dy.set(f"{y:.8g}")
        self.draw()

    def apply_point(self):
        try:
            value = (float(self.dx.get()), float(self.dy.get()))
            key = self.piece_ids[self.piece_box.current()]
            revised = self.project.edit_point(self.size_box.get(), key, self.point.get(), value)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.project = revised
        self.dirty = True
        self.size_changed()

    def selected_match(self):
        index = self.match_box.current()
        return self.project.matches[index] if 0 <= index < len(self.project.matches) else None

    def match_changed(self, event=None):
        row = self.selected_match()
        if row:
            self.select_side_in_list(self.left_list, row.left)
            self.select_side_in_list(self.right_list, row.right)
            self.reverse.set(row.reverse)
            self.tolerance.set(str(row.tolerance))
        else:
            self.left_list.selection_clear(0, "end")
            self.right_list.selection_clear(0, "end")
            if self.bindings:
                self.left_list.selection_set(0)
                first_other = next((index for index, side in enumerate(self.bindings)
                                    if side.piece != self.bindings[0].piece), 0)
                self.right_list.selection_set(first_other)
            self.reverse.set(False)
            self.tolerance.set("1")
        self.distance.set(0)
        self.refresh_walk()

    def apply_match(self):
        try:
            row = self.selected_match()
            left = self.side_from_list(self.left_list)
            right = self.side_from_list(self.right_list)
            if left is None or right is None:
                raise ValueError("Select one to three connected edges for each side")
            if row is None:
                counter = 1
                ids = {entry.id for entry in self.project.matches}
                while f"pair-{counter}" in ids:
                    counter += 1
                key, name = f"pair-{counter}", (
                    f"{'-'.join(left.edges)} to {'-'.join(right.edges)}")
            else:
                key, name = row.id, row.name
            entry = model.Match(key, name, left, right,
                                bool(self.reverse.get()), float(self.tolerance.get()))
            revised = self.project.edit_match(entry)
        except ValueError as exc:
            # Reject the attempted change: reload the form from the retained
            # pairing and leave the project's match tuple untouched.
            self.match_changed()
            self.status.set(f"Pairing rejected · {exc} · original pairing kept")
            return
        self.project = revised
        self.dirty = True
        self.proof = patterns.prepare(self.project, self.size_box.get())
        selected_index = next(index for index, entry in enumerate(self.project.matches)
                              if entry.id == key)
        self.refresh_matches(selected_index)

    def refresh_walk(self):
        if not self.proof or self.proof.project is not self.project:
            return
        for item in self.stations.get_children():
            self.stations.delete(item)
        row = self.selected_match()
        walk = self.proof.walks.get(row.id) if row else None
        if walk:
            review = "Fits" if walk.fits else "Review"
            self.walk_label.set(f"{review} · {walk.left_length:.2f} / {walk.right_length:.2f} mm"
                                f" · Δ {walk.difference:+.2f} mm")
            for station in walk.stations:
                values = ["—" if value is None else f"{value:.2f}"
                          for value in (station.left, station.right, station.difference)]
                self.stations.insert("", "end", text=station.name, values=values)
            self.slider.state(["!disabled"])
            self.slider.configure(to=min(walk.left_length, walk.right_length))
        else:
            self.walk_label.set("Choose two edges and apply the pairing.")
            self.slider.state(["disabled"])
        self.update_status()
        self.walk_cursor()

    def update_status(self):
        self.root.title(f"SeamGrade | {self.project.name}{' *' if self.dirty else ''}")
        if self.proof.issues:
            details = " · ".join(f"{key}: {error}" for key, error in self.proof.issues.items())
            self.status.set(f"Export blocked · {details}")
        else:
            review = sum(not walk.fits for walk in self.proof.walks.values())
            self.status.set(f"{self.proof.size} · {len(self.proof.cuts)} cut pieces · {review} seam(s) to review")

    def walk_cursor(self, value=None):
        self.cursor_label.configure(text=f"From paired start · {self.distance.get():.1f} mm")
        self.draw()

    def draw(self, event=None):
        if self.proof is None:
            return
        canvas = self.canvas
        canvas.delete("all")
        offsets, width, height = patterns.arrange(self.proof)
        w, h = max(canvas.winfo_width(), 2), max(canvas.winfo_height(), 2)
        zoom = max(0.001, min((w - 20) / width, (h - 26) / height))
        origin_x, origin_y = (w - width * zoom) / 2, (h - height * zoom) / 2
        selected = self.piece_ids[self.piece_box.current()]

        def xy(key, point):
            dx, dy = offsets[key]
            return origin_x + zoom * (point[0] + dx), origin_y + zoom * (point[1] + dy)

        def coords(key, points):
            return [value for point in points for value in xy(key, point)]

        for key, piece in self.proof.pieces.items():
            cut = self.proof.cuts.get(key)
            shape = cut.contour if cut else tuple(piece.points.values())
            x0, y0, _, _ = patterns.bounds(shape)
            x, y = xy(key, (x0, y0))
            canvas.create_text(x, y - 14, text=f"{piece.piece.name}  ·  {piece.size}", anchor="w",
                               fill=INK)
            if cut:
                canvas.create_polygon(*coords(key, cut.contour), fill="white",
                                      outline=INK, width=2 if key == selected else 1)
                for notch in cut.notches:
                    canvas.create_line(*coords(key, (notch.tip, notch.rim)), fill=MARK, width=2)
                    x, y = xy(key, notch.stitch_point)
                    canvas.create_text(x + 3, y - 3, text=notch.name, anchor="sw", fill=MARK)
            for trace in piece.traces.values():
                if len(trace.points) > 1:
                    canvas.create_line(*coords(key, trace.points), fill=SEW if cut else MARK, dash=(4, 3))

        row = self.selected_match()
        if row and row.id in self.proof.walks:
            pair_points = walking.walk_positions(row, self.proof.pieces, self.distance.get())
            for index, (side, point) in enumerate(zip((row.left, row.right), pair_points)):
                piece = self.proof.pieces[side.piece]
                points = walking.chain_points(
                    piece, side, reverse=(index == 1 and row.reverse))
                if len(points) > 1:
                    canvas.create_line(*coords(side.piece, points), fill=PAIR[index],
                                       width=2, arrow="last")
                x, y = xy(side.piece, point)
                canvas.create_oval(x - 5, y - 5, x + 5, y + 5, outline=PAIR[index], fill="white", width=2)

        active = self.proof.pieces[selected]
        for name, point in active.points.items():
            x, y = xy(selected, point)
            highlight = name == self.point.get()
            handle = canvas.create_rectangle(x - 4, y - 4, x + 4, y + 4,
                                             fill=INK if highlight else "white", outline=INK)
            canvas.tag_bind(handle, "<Button-1>", lambda _, n=name: self.choose_point(n))

    def choose_point(self, name):
        self.point.set(name)
        self.point_changed()

    def confirm_close(self):
        return not self.dirty or messagebox.askyesno(
            "Unsaved pattern edits", "Discard the unsaved project edits?", parent=self.root)

    def close(self):
        if self.confirm_close():
            self.root.destroy()

    def open_workroom(self):
        from seamgrade.workshop.workroom import Workroom

        drawer = Workroom(self.root, self.project, self.size_box.get())
        drawer.wait_visibility()
        drawer.grab_set()
        return drawer

    def open_path(self, path):
        project = model.load(path)
        self.project, self.path, self.dirty = project, path, False
        self.proof = None
        self.reset_project()

    def save_path(self, path):
        model.save(self.project, path)
        self.path, self.dirty = path, False
        self.update_status()
        self.status.set(f"Saved {path.name} · working size {self.proof.size}")

    def export_path(self, path):
        patterns.export(self.proof, path)
        review = sum(not walk.fits for walk in self.proof.walks.values())
        self.status.set(f"Exported {path.name} · {self.proof.size} · {review} seam(s) to review")

    def open_dialog(self):
        if not self.confirm_close():
            return
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("SeamGrade JSON", "*.json")])
        if path:
            self.run_file_action(self.open_path, Path(path))

    def save_dialog(self, save_as=False):
        path = self.path
        if save_as or path is None:
            choice = filedialog.asksaveasfilename(parent=self.root, defaultextension=".json",
                                                  filetypes=[("SeamGrade JSON", "*.json")])
            if not choice:
                return
            path = Path(choice)
        self.run_file_action(self.save_path, path)

    def export_dialog(self):
        if self.proof.issues:
            messagebox.showerror("Cannot export", self.status.get(), parent=self.root)
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".svg",
                                           initialfile=f"pattern-{self.proof.size}.svg",
                                           filetypes=[("SVG pattern", "*.svg")])
        if path:
            self.run_file_action(self.export_path, Path(path))

    def run_file_action(self, action, path):
        try:
            action(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Pattern file", str(exc), parent=self.root)


def main():
    root = tk.Tk()
    root.geometry("1150x720")
    root.minsize(870, 630)
    Desk(root, model.load(SAMPLE))
    root.mainloop()
