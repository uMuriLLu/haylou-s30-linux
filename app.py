#!/usr/bin/env python3
"""Haylou S30 Pro para Linux - janela Tk + ícone na bandeja (pystray)."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import threading
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw

import protocol as P

CONFIG = os.path.join(os.path.expanduser("~/.config"), "haylou-linux", "config.json")
COLORS = {P.ANC_ANC: "#FF3B5C", P.ANC_TRANSPARENCY: "#3B82F6", P.ANC_NORMAL: "#64748B"}


def load_cfg() -> dict:
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_cfg(cfg: dict) -> None:
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def make_icon(mode: int, batt: int | None) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=COLORS.get(mode, "#64748B"))
    d.arc((16, 14, 48, 46), 180, 360, fill="white", width=5)
    d.rectangle((14, 30, 21, 46), fill="white")
    d.rectangle((43, 30, 50, 46), fill="white")
    if batt is not None:
        d.text((22, 48), f"{batt}", fill="white")
    return img


class App:
    def __init__(self, mac: str | None, debug: bool):
        self.cfg = load_cfg()
        self.debug = debug
        self.state = {"mode": P.ANC_NORMAL, "batt": None, "game": False, "leak": False}
        mac = mac or self.cfg.get("mac")

        # event loop asyncio em thread própria
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

        self.root = tk.Tk()
        self.root.title("Haylou S30 Pro")
        self.root.geometry("340x380")
        self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)  # fechar = esconder na bandeja
        self._build_ui(mac or "")

        self.link = P.HaylouLink(
            mac=mac, debug=debug,
            on_status=lambda t, l: self.ui(self._set_status, t, l),
            on_battery=lambda v: self.ui(self._on_state, "batt", v),
            on_anc=lambda v: self.ui(self._on_state, "mode", v),
            on_game=lambda v: self.ui(self._on_state, "game", v),
            on_leak=lambda v: self.ui(self._on_state, "leak", v),
            on_device=self._on_device,
        )
        self.tray = self._start_tray()
        self.submit(self.link.connect())
        self.root.after(30000, self._watchdog)

    # ── infra ──
    def ui(self, fn, *a):
        try:
            self.root.after(0, lambda: fn(*a))
        except RuntimeError:
            pass

    def submit(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        fut.add_done_callback(lambda f: f.exception() and logging.getLogger("haylou").error(
            "erro: %s", P.explain_error(f.exception())))

    def _watchdog(self):
        async def tick():
            if not await self.link.ensure():
                return
            await self.link.refresh()
        self.submit(tick())
        self.root.after(30000, self._watchdog)

    def _on_device(self, addr: str):
        if self.cfg.get("mac") != addr:
            self.cfg["mac"] = addr
            save_cfg(self.cfg)
            self.ui(self.mac_var.set, addr)

    # ── UI ──
    def _build_ui(self, mac: str):
        f = ttk.Frame(self.root, padding=12)
        f.pack(fill="both", expand=True)
        self.status = ttk.Label(f, text="Iniciando...", wraplength=310)
        self.status.pack(anchor="w")
        self.batt_lbl = ttk.Label(f, text="Bateria: --", font=("", 11, "bold"))
        self.batt_lbl.pack(anchor="w", pady=(6, 2))
        self.mode_lbl = ttk.Label(f, text="Modo: --")
        self.mode_lbl.pack(anchor="w")

        row = ttk.Frame(f)
        row.pack(fill="x", pady=10)
        for m in (P.ANC_ANC, P.ANC_TRANSPARENCY, P.ANC_NORMAL):
            ttk.Button(row, text=P.ANC_NAMES[m],
                       command=lambda m=m: self.set_anc(m)).pack(side="left", expand=True, fill="x", padx=2)

        self.game_var = tk.BooleanVar()
        self.leak_var = tk.BooleanVar()
        ttk.Checkbutton(f, text="Game Mode", variable=self.game_var,
                        command=lambda: self.submit(self.link.set_game(self.game_var.get()))).pack(anchor="w")
        ttk.Checkbutton(f, text="Anti-vazamento de som", variable=self.leak_var,
                        command=lambda: self.submit(self.link.set_antileak(self.leak_var.get()))).pack(anchor="w")

        ttk.Separator(f).pack(fill="x", pady=10)
        ttk.Label(f, text="MAC do fone (AA:BB:CC:DD:EE:FF):").pack(anchor="w")
        self.mac_var = tk.StringVar(value=mac)
        ttk.Entry(f, textvariable=self.mac_var).pack(fill="x")
        b = ttk.Frame(f)
        b.pack(fill="x", pady=6)
        ttk.Button(b, text="Salvar e reconectar", command=self.save_mac).pack(side="left", padx=2)
        ttk.Button(b, text="Reconectar", command=self.reconnect).pack(side="left", padx=2)

    def _set_status(self, text: str, level: str):
        self.status.config(text=text, foreground={"ok": "#16A34A", "warn": "#D97706", "error": "#DC2626"}.get(level, ""))

    def _on_state(self, key: str, val):
        self.state[key] = val
        self.batt_lbl.config(text=f"Bateria: {self.state['batt']}%" if self.state["batt"] is not None else "Bateria: --")
        self.mode_lbl.config(text=f"Modo: {P.ANC_NAMES.get(self.state['mode'], '--')}")
        self.game_var.set(self.state["game"])
        self.leak_var.set(self.state["leak"])
        self._refresh_tray()

    def set_anc(self, m: int):
        self._on_state("mode", m)
        self.submit(self.link.set_anc(m))

    def save_mac(self):
        mac = self.mac_var.get().strip().upper()
        if mac and not P.MAC_RE.match(mac):
            self._set_status("MAC inválido. Formato AA:BB:CC:DD:EE:FF", "error")
            return
        self.cfg["mac"] = mac or None
        save_cfg(self.cfg)
        self.link.mac = mac or None
        self.reconnect()

    def reconnect(self):
        async def go():
            await self.link.disconnect()
            await self.link.connect()
        self.submit(go())

    # ── tray ──
    def _menu(self):
        import pystray
        it = pystray.MenuItem
        return pystray.Menu(
            it("Abrir janela", lambda *_: self.ui(self.root.deiconify), default=True),
            it("ANC", lambda *_: self.set_anc_ts(P.ANC_ANC)),
            it("Transparência", lambda *_: self.set_anc_ts(P.ANC_TRANSPARENCY)),
            it("Normal", lambda *_: self.set_anc_ts(P.ANC_NORMAL)),
            it("Game Mode", lambda *_: self.ui(self._toggle_game), checked=lambda _i: self.state["game"]),
            it("Reconectar", lambda *_: self.ui(self.reconnect)),
            it("Sair", lambda *_: self.ui(self.quit)),
        )

    def set_anc_ts(self, m):
        self.ui(self.set_anc, m)

    def _toggle_game(self):
        v = not self.state["game"]
        self._on_state("game", v)
        self.submit(self.link.set_game(v))

    def _start_tray(self):
        try:
            import pystray
            icon = pystray.Icon("haylou", make_icon(self.state["mode"], None), "Haylou S30 Pro", self._menu())
            icon.run_detached()
            return icon
        except Exception as e:  # noqa: BLE001
            logging.getLogger("haylou").warning(
                "Bandeja indisponível (%s). Instale libappindicator/AppIndicator no GNOME.", e)
            return None

    def _refresh_tray(self):
        if self.tray:
            try:
                self.tray.icon = make_icon(self.state["mode"], self.state["batt"])
                b = self.state["batt"]
                self.tray.title = f"Haylou S30 Pro - {P.ANC_NAMES.get(self.state['mode'], '')}" + (f" - {b}%" if b else "")
            except Exception:  # noqa: BLE001
                pass

    def quit(self):
        try:
            asyncio.run_coroutine_threadsafe(self.link.disconnect(), self.loop).result(3)
        except Exception:  # noqa: BLE001
            pass
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    ap = argparse.ArgumentParser(description="Haylou S30 Pro para Linux")
    ap.add_argument("--mac", help="MAC do fone (salvo para as próximas execuções)")
    ap.add_argument("--debug", action="store_true", help="imprime Services/Characteristics e pacotes TX/RX")
    args = ap.parse_args()
    if args.mac:
        args.mac = args.mac.strip().upper()
        if not P.MAC_RE.match(args.mac):
            ap.error("MAC inválido (use AA:BB:CC:DD:EE:FF)")
        cfg = load_cfg()
        cfg["mac"] = args.mac
        save_cfg(cfg)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not args.debug:
        logging.getLogger("bleak").setLevel(logging.WARNING)
    App(args.mac, args.debug).run()


if __name__ == "__main__":
    main()
