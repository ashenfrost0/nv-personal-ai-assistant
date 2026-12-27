"""Full-screen dimmed overlay: drag a box around anything (Esc to cancel). Prints 'x0 y0 x1 y1' (screen pixels)."""
from __future__ import annotations

import ctypes
import tkinter as tk


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass
    user32 = ctypes.windll.user32
    vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)       # virtual screen (all monitors)
    vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    root = tk.Tk()
    root.overrideredirect(True)
    root.geometry(f"{vw}x{vh}+{vx}+{vy}")
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.35)
    root.configure(bg="#0b0620")
    c = tk.Canvas(root, bg="#0b0620", highlightthickness=0, cursor="crosshair")
    c.pack(fill="both", expand=True)
    c.create_text(vw // 2, 60, text="Drag around what you want N-V to look at  ·  Esc to cancel",
                  fill="#c4b5fd", font=("Segoe UI", 20, "bold"))
    state = {"x": 0, "y": 0, "rect": None}

    def down(e):
        state["x"], state["y"] = e.x, e.y
        state["rect"] = c.create_rectangle(e.x, e.y, e.x, e.y, outline="#22d3ee", width=3)

    def drag(e):
        if state["rect"]:
            c.coords(state["rect"], state["x"], state["y"], e.x, e.y)

    def up(e):
        x0, x1 = sorted((state["x"], e.x))
        y0, y1 = sorted((state["y"], e.y))
        print(f"{x0 + vx} {y0 + vy} {x1 + vx} {y1 + vy}", flush=True)
        root.destroy()

    c.bind("<ButtonPress-1>", down)
    c.bind("<B1-Motion>", drag)
    c.bind("<ButtonRelease-1>", up)
    root.bind("<Escape>", lambda e: root.destroy())
    root.after(100, root.focus_force)
    root.mainloop()


if __name__ == "__main__":
    main()
