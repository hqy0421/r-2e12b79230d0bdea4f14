"""Drive the multi-edge chain pairing controls under a virtual display.

Run with (from /workspace):
  PYTHONPATH=/workspace xvfb-run -a -s '-screen 0 1150x760x24' \
    python3 -B tests/chain_walkthrough.py --out /tmp/seamgrade-chain-proof
"""

import argparse
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import xml.etree.ElementTree as ET

from seamgrade import model, patterns
from seamgrade.desk import Desk, SAMPLE, PAIR


def select_indices(listbox, indices):
    listbox.selection_clear(0, "end")
    for index in indices:
        listbox.selection_set(index)


def button(frame, name):
    for child in frame.winfo_children():
        if isinstance(child, ttk.Button) and child.cget("text") == name:
            return child
        found = button(child, name)
        if found is not None:
            return found
    return None


def check(directory):
    directory.mkdir(parents=True, exist_ok=True)
    root = tk.Tk()
    root.geometry("1150x760")
    try:
        app = Desk(root, model.load(SAMPLE))
        root.update()
        assert root.winfo_ismapped() and len(app.canvas.find_all()) >= 20

        # The loaded body-side match is a single edge on each list.
        assert app.left_list.curselection() == (1,), app.left_list.curselection()
        assert app.right_list.curselection() == (7,), app.right_list.curselection()

        # --- Apply a real two-edge chain to the existing body-side match. ---
        # bindings order: front top=0 side=1 hem=2 opening=3;
        #                 back top=4 center=5 hem=6 side=7; collar 8..11.
        select_indices(app.left_list, [0, 1])       # front top + side (turn at shoulder)
        select_indices(app.right_list, [4, 7])      # back top + side (wrap arc)
        app.reverse.set(True)
        app.tolerance.set("1")
        button(app, "Apply pairing").invoke()
        root.update()

        row = app.project.matches[0]
        assert row.id == "body-side"
        assert row.left.edges == ("top", "side"), row.left.edges
        assert row.right.edges == ("side", "top"), row.right.edges  # canonical ring order
        assert app.walk_label.get().startswith("Review"), app.walk_label.get()
        assert "282.77" in app.walk_label.get() and "262.77" in app.walk_label.get()
        assert len(app.stations.get_children()) == 3  # Waist, Lower ease, Collar stay
        assert abs(app.slider.cget("to") - 262.77102598542703) < 1e-6
        item_fills = {app.canvas.itemcget(item, "fill") for item in app.canvas.find_all()}
        assert PAIR[0] in item_fills and PAIR[1] in item_fills, item_fills
        print("chain apply OK:", app.walk_label.get())

        # --- A disconnected pick is rejected; the applied chain is kept and
        #     the lists are restored to the retained pairing. ---
        select_indices(app.left_list, [0, 2])       # front top + hem: no shared vertex
        button(app, "Apply pairing").invoke()
        root.update()
        assert "Pairing rejected" in app.status.get(), app.status.get()
        assert "not one connected chain" in app.status.get(), app.status.get()
        assert app.status_label.winfo_ismapped(), "rejection status label must be visible"
        status_bottom = app.status_label.winfo_rooty() + app.status_label.winfo_height()
        assert status_bottom <= root.winfo_rooty() + root.winfo_height() + 2
        assert app.project.matches[0].left.edges == ("top", "side")
        assert app.left_list.curselection() == (0, 1), app.left_list.curselection()
        assert app.right_list.curselection() == (4, 7), app.right_list.curselection()
        print("disconnected rejection OK:", app.status.get())

        # --- More than three edges is rejected too. ---
        select_indices(app.left_list, [0, 1, 2, 3])
        button(app, "Apply pairing").invoke()
        root.update()
        assert "at most 3" in app.status.get(), app.status.get()
        assert app.project.matches[0].left.edges == ("top", "side")
        assert app.left_list.curselection() == (0, 1)
        print("three-edge limit OK")

        # --- Mixing pieces inside one side list is rejected. ---
        select_indices(app.left_list, [1, 7])       # front side + back side
        button(app, "Apply pairing").invoke()
        root.update()
        assert "same piece" in app.status.get(), app.status.get()
        assert app.project.matches[0].left.edges == ("top", "side")
        print("cross-piece rejection OK")

        # --- Create a brand-new chain pairing. ---
        app.match_box.current(len(app.project.matches))  # last entry: "New pairing…"
        app.match_changed()
        root.update()
        select_indices(app.left_list, [0, 1])
        select_indices(app.right_list, [4, 7])
        button(app, "Apply pairing").invoke()
        root.update()
        assert len(app.project.matches) == 3, len(app.project.matches)
        new_pair = app.project.matches[-1]
        assert new_pair.id == "pair-1"
        assert new_pair.left.edges == ("top", "side")
        assert new_pair.right.edges == ("side", "top")
        assert app.match_box.current() == 2
        assert len(app.stations.get_children()) == 3
        print("new chain pairing OK:", new_pair.id, new_pair.name)

        # --- Save the chain project, reopen it, and export the sheet. ---
        project_path = directory / "chain-fitting.json"
        svg_path = directory / "chain-L.svg"
        app.size_box.set("L")
        app.size_box.event_generate("<<ComboboxSelected>>")
        root.update()
        app.save_path(project_path)
        app.open_path(project_path)
        root.update()
        assert [row.id for row in app.project.matches] == ["body-side", "collar", "pair-1"]
        assert app.project.matches[0].left.edges == ("top", "side")
        assert app.project.matches[-1].right.edges == ("side", "top")
        app.export_path(svg_path)
        sheet = ET.parse(svg_path).getroot()
        assert len(sheet.findall("{*}g[@data-piece]")) == 3
        print(f"save/reopen/export OK: {project_path.name}, {svg_path.name}")

        # --- Layout sanity: every pairing control stays inside the window. ---
        root.update_idletasks()
        root_bottom = root.winfo_rooty() + root.winfo_height()
        for name in ("left_list", "right_list", "pair_button", "stations",
                     "slider", "cursor_label", "status_label"):
            widget = getattr(app, name)
            assert widget.winfo_ismapped(), name
            bottom = widget.winfo_rooty() + widget.winfo_height()
            assert bottom <= root_bottom + 2, (name, bottom, root_bottom)
            print(f"layout {name:14s} bottom={bottom:7.1f} root_bottom={root_bottom:.1f}")

        print("Tk chain pairing PASS: apply chain, reject bad picks, restore, "
              "new pair, save/reopen, export, layout")
    finally:
        root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    check(parser.parse_args().out)
