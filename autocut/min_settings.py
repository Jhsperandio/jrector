"""Jrector · engrenagem: o Finder como configuração (ligar, atalho da busca, teclas para presets) e o resto das
configurações e ferramentas numa fileira de ícones.

Quem faz o trabalho é o Finder de antes (host.effects), montado escondido: aqui só se chama os métodos dele. Para a
tela acompanhar, _end_capture e _refresh_bindings dele também avisam esta tela.
"""
import tkinter as tk

from . import finder, ui_min
from .app import BG, FONT, MARGIN_FG, MUTED, TEXT, Toggle, tr
from .ui_min import BLOCK, Card, KeyCap, PillButton, glyph_label, px

KIND_GLYPH = {"preset": "list", "lib": "gallery", "fcpreset": "list", "drx": "color", "fclook": "color",
              "vtrans": "ramp", "atrans": "ramp", "dvtrans": "ramp", "dvatrans": "ramp", "fcvtrans": "ramp",
              "fcatrans": "ramp", "audio": "music", "fcafx": "music"}


class MinSettings:
    def __init__(self, parent, host):
        self.host, self.f = host, host.effects
        self.root = host.root
        self.page = parent
        f = self.f
        f.cache.setdefault("off", False)
        if f.cache["off"]:
            self._apply_enabled(False)
        # o Finder de antes avisa esta tela quando muda algo
        end_capture, refresh = f._end_capture, f._refresh_bindings

        def _end_capture(combo):
            end_capture(combo)
            self._paint_hotkey()

        def _refresh_bindings():
            refresh()
            self._paint_bindings()
        f._end_capture, f._refresh_bindings = _end_capture, _refresh_bindings

        pad = px(parent, 16)
        body = tk.Frame(parent, bg=BG)
        body.pack(fill="both", expand=True, padx=pad, pady=(px(parent, 4), pad))

        head = tk.Frame(body, bg=BG)
        head.pack(fill="x")
        glyph_label(head, "search", BG, fg=ui_min.ACCENT, size=13).pack(side="left")
        tk.Label(head, text="Finder", bg=BG, fg=TEXT, font=(FONT, 12, "bold")).pack(side="left", padx=(8, 0))
        self.enabled = tk.BooleanVar(value=not f.cache["off"])
        Toggle(head, self.enabled, BG, command=self._toggle).pack(side="right")

        ui_min.caption(body, "Abrir a busca", BG).pack(fill="x", pady=(px(parent, 14), px(parent, 6)))
        row = Card(body, BLOCK, radius=12, padx=10, pady=7)
        row.pack(fill="x")
        glyph_label(row.inner, "keyboard", BLOCK, fg=TEXT, size=11).pack(side="left")
        tk.Label(row.inner, text=tr("Atalho"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=8)
        self.key = KeyCap(row.inner, f.hotkey_combo["label"], self._capture_hotkey)
        self.key.pack(side="right")
        self.key_status = tk.Label(body, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                   wraplength=px(parent, 320))
        self.key_status.pack(fill="x", pady=(px(parent, 4), 0))

        ui_min.caption(body, "Teclas para presets", BG).pack(fill="x", pady=(px(parent, 10), px(parent, 6)))
        self.list = tk.Frame(body, bg=BG)
        self.list.pack(fill="x")
        PillButton(body, "Nova tecla", self._new, glyph="plus", height=36, size=10).pack(fill="x",
                                                                                     pady=(px(parent, 4), 0))
        self.bind_status = tk.Label(body, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=px(parent, 320))
        self.bind_status.pack(fill="x", pady=(px(parent, 6), 0))
        tk.Label(body, text=tr("Clique numa tecla para gravar outra. As teclas só valem com o Premiere em foco."),
                 bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=px(parent, 320)).pack(fill="x")

        # o resto: uma fileira de ícones (o nome aparece passando o mouse)
        more = tk.Frame(body, bg=BG)
        more.pack(side="bottom", fill="x")
        ui_min.caption(more, "Mais", BG).pack(fill="x", pady=(0, px(parent, 6)))
        tiles = tk.Frame(more, bg=BG)
        tiles.pack(fill="x")
        from .jrector import DataDirDialog, SettingsDialog   # (circular: só quando a tela é montada)
        for glyph, tip, cmd in (("language", "Idioma, tema e tamanho", lambda: SettingsDialog(host)),
                                ("folder", "Pasta de dados", lambda: DataDirDialog(host)),
                                ("refresh", "Procurar atualizações", lambda: host.check_updates(manual=True)),
                                ("gallery", "Galeria de presets", lambda: host.show("gallery")),
                                ("flag", "CapMarker", lambda: host.show("chapters")),
                                ("tune", "Autocut completo (dB, margens, crossfade)", lambda: host.show("cut_full"))):
            ui_min.IconTile(tiles, glyph, tip, cmd, size=(40, 36)).pack(side="left", padx=(0, px(parent, 6)))
        start = tk.Frame(more, bg=BG)
        start.pack(fill="x", pady=(px(parent, 12), 0))
        Toggle(start, f.startup, BG, command=f._toggle_startup).pack(side="left")
        tk.Label(start, text=tr("Iniciar o Jrector junto com o Windows"), bg=BG, fg=TEXT,
                 font=(FONT, 10)).pack(side="left", padx=6)

        self._paint_bindings()
        self._job = None

    # ---------- ligar / desligar ----------
    def _apply_enabled(self, on):
        f = self.f
        if on:
            f.hotkey.resume()
        else:
            f.hotkey.pause()
        f.keyhook.enabled = on

    def _toggle(self):
        on = self.enabled.get()
        self.f.cache["off"] = not on
        finder.save_cache(self.f.cache)
        self._apply_enabled(on)
        self.key_status.config(text="" if on else tr("Finder desligado: o atalho e as teclas não fazem nada."),
                               fg=MUTED)

    # ---------- atalho da busca ----------
    def _capture_hotkey(self):
        self.key.set(tr("Aperte…"), recording=True)
        self.f.capture_hotkey()

    def _paint_hotkey(self):
        self.key.set(self.f.hotkey_combo["label"])

    # ---------- teclas ----------
    def _say(self, text, fg=MUTED):
        self.bind_status.config(text=text, fg=fg)

    def _new(self):
        self.f.new_binding(status=self._say)

    def _rerecord(self, b):
        """grava outra tecla para o mesmo item; a antiga só sai se a nova der certo"""
        item = self.f.item_for_binding(b)
        if item is None:
            self._say(tr("Esse preset não existe mais. Remova a tecla."), ui_min.BAD)
            return

        def say(text, fg=MUTED):
            self._say(text, fg)
            binds = self.f.cache["bindings"]
            # a tecla nova já entrou (com outra combinação): a antiga sai
            if fg == MARGIN_FG and b in binds and any(x is not b and x["key"] == b["key"] for x in binds):
                self.f.cache["bindings"] = [x for x in binds if x is not b]
                finder.save_cache(self.f.cache)
                self.f._sync_bindings()
                self.f._refresh_bindings()
        self.f.new_binding(item=item, status=say)

    def _paint_bindings(self):
        for child in self.list.winfo_children():
            child.destroy()
        binds = sorted(self.f.cache["bindings"], key=lambda x: x["name"].lower())
        if not binds:
            tk.Label(self.list, text=tr("Nenhuma tecla ainda. Ex.: F3 → Desfoque gaussiano."), bg=BG, fg=MUTED,
                     font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, 4))
            return
        for b in binds:
            card = Card(self.list, BLOCK, radius=12, padx=10, pady=6)
            card.pack(fill="x", pady=(0, px(self.page, 6)))
            row = card.inner
            glyph_label(row, KIND_GLYPH.get(b.get("kind"), "tune"), BLOCK, size=11).pack(side="left")
            ui_min.RoundIcon(row, "close", "Remover", lambda b=b: self.f.remove_binding(b), size=24,
                             glyph_size=8).pack(side="right")
            KeyCap(row, b["label"], lambda b=b: self._rerecord(b)).pack(side="right", padx=(0, 6))
            name = tk.Label(row, text=b["name"], bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w", width=1)
            name.pack(side="left", fill="x", expand=True, padx=8)
            name.bind("<Configure>", lambda e, w=name, t=b["name"]: _ellipsize(w, t, e.width))

    def on_show(self):
        self._paint_hotkey()
        self._paint_bindings()
        self._tick()

    def _tick(self):
        """o aviso do atalho (em uso por outro programa, pronto…) vem do Finder de antes"""
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        if self.host.current != "settings":
            return
        if self.enabled.get():
            self.key_status.config(text=self.f.key_status.cget("text"), fg=self.f.key_status.cget("fg"))
        self._job = self.root.after(500, self._tick)


def _ellipsize(label, text, width):
    from tkinter import font as tkfont
    f = tkfont.Font(root=label, font=label.cget("font"))
    if f.measure(text) <= width or width < 20:
        if label.cget("text") != text:
            label.config(text=text)
        return
    while text and f.measure(text + "…") > width:
        text = text[:-1]
    label.config(text=text + "…")
