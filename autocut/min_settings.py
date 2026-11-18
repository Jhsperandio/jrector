"""Jrector · engrenagem: o Finder como configuração (ligar, atalho da busca, teclas para presets), igual ao mockup.

Quem faz o trabalho é o Finder de antes (host.effects), montado escondido: aqui só se chama os métodos dele. Para a
tela acompanhar, _end_capture e _refresh_bindings dele também avisam esta tela. Idioma/tema, pasta de dados,
atualizações, Galeria, CapMarker e o Autocut completo ficam no menu do ícone perto do relógio (e no botão direito no
nome "Jrector").
"""
import tkinter as tk

from . import finder, ui_min
from .app import ACCENT, BG, CUT_FG, FONT, MARGIN_FG, MAX_LINE, MUTED, TEXT, tr
from .ui_min import BLOCK, KeyCap, SettingIcon, glyph_label, px

KIND_GLYPH = {"preset": "", "lib": "", "fcpreset": "", "drx": "color", "fclook": "color",
              "vtrans": "", "atrans": "", "dvtrans": "", "dvatrans": "", "fcvtrans": "",
              "fcatrans": "", "audio": "music", "fcafx": "music"}
# cor do quadradinho de cada tipo (como os ícones dos Ajustes da Apple)
KIND_COLOR = {"preset": ui_min.ORANGE, "fcpreset": ui_min.ORANGE, "lib": ui_min.TEAL, "drx": ui_min.RED,
              "fclook": ui_min.RED, "vtrans": ui_min.PURPLE, "atrans": ui_min.PURPLE, "dvtrans": ui_min.PURPLE,
              "dvatrans": ui_min.PURPLE, "fcvtrans": ui_min.PURPLE, "fcatrans": ui_min.PURPLE,
              "audio": ui_min.PINK, "fcafx": ui_min.PINK}
GRAY_ICON = "#8e8e93"
TAB_COLOR = {"cut": ui_min.RED, "color": ui_min.PURPLE, "ramp": ui_min.INDIGO, "download": ui_min.GREEN,
             "gallery": ui_min.ORANGE, "chapters": ui_min.TEAL}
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
        self.wrap = px(parent, 320)
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True, padx=pad, pady=(px(parent, 6), pad))
        scroll = ui_min.ScrollArea(outer)
        scroll.pack(fill="both", expand=True)
        body = self.body = scroll.inner

        # ABAS: quais telas aparecem na barra de cima (a engrenagem fica sempre)
        tabs = getattr(host, "set_tab_visible", None)
        if tabs is not None:
            from .jrector import NAV
            g = ui_min.Group(body, "Abas", pady=(0, 6)).place()
            self.tab_vars = {}
            for key, glyph, name in NAV:
                var = self.tab_vars[key] = tk.BooleanVar(value=host.tab_visible(key))
                g.switch_row(name, var, command=lambda k=key, v=var: host.set_tab_visible(k, v.get()), icon=glyph,
                             icon_bg=TAB_COLOR.get(key, ACCENT))
            self._footer(body, "Escolha quais telas aparecem na barra de cima. Esconder uma tela não desliga o que "
                               "ela faz por trás; para trazer de volta, é só ligar aqui de novo.")

        # FINDER: ligar e o atalho da busca
        g = ui_min.Group(body, "Finder", pady=(px(parent, 10) if tabs is not None else 0, 6)).place()
        self.enabled = tk.BooleanVar(value=not f.cache["off"])
        g.switch_row("Finder", self.enabled, command=self._toggle, icon="search", icon_bg=ACCENT)
        r = g.row(pady=7)
        SettingIcon(r, "keyboard", GRAY_ICON).pack(side="left", padx=(0, px(parent, 10)))
        tk.Label(r, text=tr("Atalho"), bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w").pack(side="left")
        self.key = KeyCap(r, f.hotkey_combo["label"], self._capture_hotkey)
        self.key.pack(side="right")
        self.key_status = self._footer(body, "")
        self.key_status.pack_forget()

        # TECLAS PARA PRESETS: uma linha por tecla e, no fim, "Nova tecla" (como o "Adicionar" do iOS)
        self.keys = ui_min.Group(body, "Teclas para presets", pady=(px(parent, 10), 6)).place()
        self.list = self.keys.body
        self.bind_status = self._footer(body, "")
        self.bind_status.pack_forget()
        self.note = self._footer(body, "Clique numa tecla para gravar outra. As teclas só valem com o Premiere em "
                                       "foco.")

        # PRINTS: Ctrl+V com uma imagem copiada põe a imagem na timeline (printpaste)
        prints = getattr(host, "prints", None)
        if prints is not None:
            g = ui_min.Group(body, "Prints", pady=(px(parent, 10), 6)).place()
            self.prints_on = tk.BooleanVar(value=prints.on)
            g.switch_row("Ctrl+V cola o print na timeline", self.prints_on,
                         command=lambda: prints.set_on(self.prints_on.get()), icon="paste", icon_bg=ui_min.GREEN)
            self._footer(body, "Tire um print (Win+Shift+S ou Print Screen), clique na timeline e aperte Ctrl+V: a "
                               "imagem entra no cursor, numa trilha livre. Salvos em Imagens › Jrector Prints.")

        self._paint_bindings()
        self._job = None

    def _footer(self, parent, text):
        lbl = tk.Label(parent, text=tr(text), bg=BG, fg=MUTED, font=(FONT, 8), anchor="w", justify="left",
                       wraplength=self.wrap)
        lbl.pack(fill="x", padx=px(parent, 12), pady=(0, px(parent, 6)))
        return lbl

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
            if not self.key_status.winfo_manager():
                self.key_status.pack(fill="x", padx=px(self.page, 12), pady=(0, px(self.page, 6)),
                                     before=self.keys)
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
            if not self.bind_status.winfo_manager():
                self.bind_status.pack(fill="x", padx=px(self.page, 12), pady=(0, px(self.page, 6)),
                                      before=self.note)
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
        self.keys._rows = 0
        u = px(self.page, 1)
        binds = sorted(self.f.cache["bindings"], key=lambda x: x["name"].lower())
        if not binds:
            r = self.keys.row(pady=10)
            tk.Label(r, text=tr("Nenhuma tecla ainda. Ex.: F3 → Desfoque gaussiano."), bg=BLOCK, fg=MUTED,
                     font=(FONT, 10), anchor="w").pack(fill="x")
        for b in binds:
            row = self.keys.row(pady=7)
            SettingIcon(row, KIND_GLYPH.get(b.get("kind"), "tune"), KIND_COLOR.get(b.get("kind"), ui_min.INDIGO)) \
                .pack(side="left", padx=(0, 10 * u))
            x = glyph_label(row, "close", BLOCK, fg=MUTED, size=8, tip="Remover")
            x.config(cursor="hand2")
            x.bind("<Enter>", lambda e, w=x: w.config(fg=TEXT))
            x.bind("<Leave>", lambda e, w=x: w.config(fg=MUTED))
            x.bind("<ButtonRelease-1>", lambda e, b=b: self.f.remove_binding(b))
            x.pack(side="right", padx=(8 * u, 0))
            KeyCap(row, b["label"], lambda b=b: self._rerecord(b)).pack(side="right")
            name = tk.Label(row, text=b["name"], bg=BLOCK, fg=TEXT, font=(FONT, 10), anchor="w", width=1)
            name.pack(side="left", fill="x", expand=True, padx=(0, 10 * u))
            name.bind("<Configure>", lambda e, w=name, t=b["name"]: _ellipsize(w, t, e.width))
        # "Nova tecla": linha com o texto azul
        row = self.keys.row(pady=10)
        add = [glyph_label(row, "plus", BLOCK, fg=ACCENT, size=10),
               tk.Label(row, text=tr("Nova tecla"), bg=BLOCK, fg=ACCENT, font=(FONT, 10), anchor="w")]
        add[0].pack(side="left", padx=(6 * u, 14 * u))
        add[1].pack(side="left", fill="x", expand=True)
        for w in (row, *add):
            w.config(cursor="hand2")
            w.bind("<ButtonRelease-1>", lambda e: self._new())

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
