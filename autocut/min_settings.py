"""Jrector · engrenagem: o Finder como configuração (ligar, atalho da busca, teclas para presets), igual ao mockup.

Quem faz o trabalho é o Finder de antes (host.effects), montado escondido: aqui só se chama os métodos dele. Para a
tela acompanhar, _end_capture e _refresh_bindings dele também avisam esta tela. Idioma/tema, pasta de dados,
atualizações, Galeria, CapMarker e o Autocut completo ficam no menu do ícone perto do relógio (e no botão direito no
nome "Jrector").
"""
import tkinter as tk

from . import finder, ui_min
from .app import BG, CUT_FG, FONT, MARGIN_FG, MAX_LINE, MUTED, TEXT, tr
from .ui_min import BLOCK, Card, KeyCap, PillButton, glyph_label, px

KIND_GLYPH = {"preset": "", "lib": "", "fcpreset": "", "drx": "color", "fclook": "color",
              "vtrans": "", "atrans": "", "dvtrans": "", "dvatrans": "", "fcvtrans": "",
              "fcatrans": "", "audio": "music", "fcafx": "music"}
WARN = (CUT_FG, MAX_LINE)   # cores dos avisos do Finder de antes (o resto, "Pronto…", não aparece aqui)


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
        tk.Label(head, text="Finder", bg=BG, fg=TEXT, font=(FONT, 12, "bold")).pack(side="left", padx=(10, 0))
        self.enabled = tk.BooleanVar(value=not f.cache["off"])
        ui_min.Switch(head, self.enabled, command=self._toggle).pack(side="right")

        ui_min.caption(body, "Abrir a busca", BG).pack(fill="x", pady=(px(parent, 14), px(parent, 6)))
        row = Card(body, BLOCK, radius=12, padx=12, pady=8)
        row.pack(fill="x")
        glyph_label(row.inner, "keyboard", BLOCK, fg=TEXT, size=11).pack(side="left")
        tk.Label(row.inner, text=tr("Atalho"), bg=BLOCK, fg=TEXT, font=(FONT, 10)).pack(side="left", padx=10)
        self.key = KeyCap(row.inner, f.hotkey_combo["label"], self._capture_hotkey)
        self.key.pack(side="right")
        self.key_status = tk.Label(body, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                   wraplength=px(parent, 320))

        self.keys_caption = ui_min.caption(body, "Teclas para presets", BG)
        self.keys_caption.pack(fill="x", pady=(px(parent, 14), px(parent, 6)))
        self.list = tk.Frame(body, bg=BG)
        self.list.pack(fill="x")
        PillButton(body, "Nova tecla", self._new, glyph="plus", height=38, size=10).pack(fill="x",
                                                                                     pady=(px(parent, 2), 0))
        self.bind_status = tk.Label(body, text="", bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                                    wraplength=px(parent, 320))
        self.note = tk.Label(body, text=tr("Clique numa tecla para gravar outra. As teclas só valem com o "
                                           "Premiere em foco."), bg=BG, fg=MUTED, font=(FONT, 9), anchor="w",
                             justify="left", wraplength=px(parent, 320))
        self.note.pack(fill="x", pady=(px(parent, 10), 0))

        # colar print: Ctrl+V com uma imagem copiada põe a imagem na timeline (printpaste)
        prints = getattr(host, "prints", None)
        if prints is not None:
            ui_min.caption(body, "Prints", BG).pack(fill="x", pady=(px(parent, 18), px(parent, 6)))
            prow = Card(body, BLOCK, radius=12, padx=12, pady=8)
            prow.pack(fill="x")
            glyph_label(prow.inner, "keyboard", BLOCK, fg=TEXT, size=11).pack(side="left")
            tk.Label(prow.inner, text=tr("Ctrl+V cola o print na timeline"), bg=BLOCK, fg=TEXT,
                     font=(FONT, 10)).pack(side="left", padx=10)
            self.prints_on = tk.BooleanVar(value=prints.on)
            ui_min.Switch(prow.inner, self.prints_on, command=lambda: prints.set_on(self.prints_on.get())).pack(
                side="right")
            tk.Label(body, text=tr("Tire um print (Win+Shift+S ou Print Screen), clique na timeline e aperte Ctrl+V: "
                                   "a imagem entra no cursor, numa trilha livre. Salvos em Imagens › Jrector Prints."),
                     bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", justify="left",
                     wraplength=px(parent, 320)).pack(fill="x", pady=(px(parent, 6), 0))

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
        self._key_note("" if on else tr("Finder desligado: o atalho e as teclas não fazem nada."), MUTED)

    def _key_note(self, text, fg=MUTED):
        """aviso embaixo do atalho: só aparece quando há o que dizer (em uso por outro programa, gravando…)"""
        if text:
            self.key_status.config(text=text, fg=fg)
            if not self.key_status.winfo_ismapped():
                self.key_status.pack(fill="x", pady=(px(self.page, 6), 0), before=self.keys_caption)
        else:
            self.key_status.pack_forget()

    # ---------- atalho da busca ----------
    def _capture_hotkey(self):
        self.key.set(tr("Aperte…"), recording=True)
        self.f.capture_hotkey()

    def _paint_hotkey(self):
        self.key.set(self.f.hotkey_combo["label"])

    # ---------- teclas ----------
    def _say(self, text, fg=MUTED):
        if text:
            self.bind_status.config(text=text, fg=fg)
            if not self.bind_status.winfo_ismapped():
                self.bind_status.pack(fill="x", pady=(px(self.page, 8), 0), before=self.note)
        else:
            self.bind_status.pack_forget()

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
                     font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, 6))
            return
        for b in binds:
            card = Card(self.list, BLOCK, radius=12, padx=12, pady=7)
            card.pack(fill="x", pady=(0, px(self.page, 6)))
            row = card.inner
            glyph_label(row, KIND_GLYPH.get(b.get("kind"), "tune"), BLOCK, size=11).pack(side="left")
            x = glyph_label(row, "close", BLOCK, fg=MUTED, size=9, tip="Remover")
            x.config(cursor="hand2")
            x.bind("<Enter>", lambda e, w=x: w.config(fg=TEXT))
            x.bind("<Leave>", lambda e, w=x: w.config(fg=MUTED))
            x.bind("<ButtonRelease-1>", lambda e, b=b: self.f.remove_binding(b))
            x.pack(side="right", padx=(px(self.page, 8), 0))
            KeyCap(row, b["label"], lambda b=b: self._rerecord(b)).pack(side="right")
            name = tk.Label(row, text=b["name"], bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w", width=1)
            name.pack(side="left", fill="x", expand=True, padx=10)
            name.bind("<Configure>", lambda e, w=name, t=b["name"]: _ellipsize(w, t, e.width))

    def on_show(self):
        self._paint_hotkey()
        self._paint_bindings()
        self._tick()

    def _tick(self):
        """os avisos do atalho (em uso por outro programa…) vêm do Finder de antes; "Pronto…" não aparece"""
        if self._job:
            self.root.after_cancel(self._job)
            self._job = None
        if self.host.current != "settings":
            return
        if self.enabled.get():
            fg = self.f.key_status.cget("fg")
            self._key_note(self.f.key_status.cget("text") if fg in WARN else "", fg)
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
