"""第一次打开：先问两件事——你的语言、你的服务器上大家说什么语言。之后程序只翻这一对。

这一页的文字直接写在这里（每种语言一份），不走对照表：用户点哪种语言，整页马上换成那种语言。
"""
import tkinter as tk

BG, CARD, EDGE, LINE = "#170e09", "#24170f", "#4a3b30", "#2e2119"
GOLD, TEXT, DIM, WHITE = "#edaf00", "#ebdec2", "#b1997f", "#ffffff"
BTN, BTN_HOVER, SEC, SEC_HOVER = "#aa2409", "#c22c0c", "#2a1e15", "#3a2a1d"
FONT = "Microsoft YaHei UI"

# (代码, 列表里显示的名字, 中文的简繁)。中文分两行，其余一种语言一行
CHOICES = [("zh", "简体中文", "hans"), ("zh", "繁體中文", "hant"), ("en", "English", None), ("ko", "한국어", None),
           ("de", "Deutsch", None), ("fr", "Français", None), ("es", "Español", None), ("pt", "Português", None),
           ("it", "Italiano", None), ("ru", "Русский", None)]
SERVER_NAMES = {"zh": "中文", "en": "English", "ko": "한국어", "de": "Deutsch", "fr": "Français", "es": "Español",
                "pt": "Português", "it": "Italiano", "ru": "Русский"}

TEXTS = {
    "hans": dict(t1="选择你的语言", s1="界面和译文都用这个语言。", next="继续", t2="选择服务器语言", s2="你所在服务器的玩家主要使用的语言。",
                 incoming="别人说的话", outgoing="你打的字（Ctrl+T）", n2="以后可以在设置里改。", start="开始使用",
                 back="返回"),
    "hant": dict(t1="選擇你的語言", s1="介面和譯文都用這個語言。", next="繼續", t2="選擇伺服器語言", s2="你所在伺服器的玩家主要使用的語言。",
                 incoming="別人說的話", outgoing="你打的字（Ctrl+T）", n2="之後可以在設定裡改。", start="開始使用",
                 back="返回"),
    "en": dict(t1="Choose your language", s1="The app and all translations will use it.", next="Continue",
               t2="Select your server's language", s2="The language most players on your server use.", incoming="What others say",
               outgoing="What you type (Ctrl+T)", n2="You can change this later in settings.", start="Start",
               back="Back"),
    "ko": dict(t1="언어 선택", s1="화면과 번역 결과가 이 언어로 표시됩니다.", next="다음",
               t2="서버 언어 선택", s2="서버의 플레이어들이 주로 사용하는 언어입니다.", incoming="다른 사람의 말", outgoing="내가 쓰는 말 (Ctrl+T)",
               n2="나중에 설정에서 바꿀 수 있습니다.", start="시작", back="뒤로"),
    "de": dict(t1="Sprache wählen", s1="Oberfläche und Übersetzungen erscheinen in dieser Sprache.", next="Weiter",
               t2="Serversprache wählen", s2="Die Sprache, die die meisten Spieler auf deinem Server verwenden.", incoming="Nachrichten anderer",
               outgoing="Deine Nachrichten (Strg+T)", n2="Später in den Einstellungen änderbar.", start="Los geht's",
               back="Zurück"),
    "fr": dict(t1="Choisissez votre langue", s1="L'interface et les traductions seront dans cette langue.",
               next="Continuer", t2="Choisissez la langue du serveur", s2="La langue utilisée par la plupart des joueurs de votre serveur.", incoming="Messages des autres",
               outgoing="Vos messages (Ctrl+T)", n2="Modifiable plus tard dans les réglages.", start="Commencer",
               back="Retour"),
    "es": dict(t1="Elige tu idioma", s1="La interfaz y las traducciones usarán este idioma.", next="Continuar",
               t2="Elige el idioma del servidor", s2="El idioma que usa la mayoría de los jugadores de tu servidor.", incoming="Mensajes de otros",
               outgoing="Tus mensajes (Ctrl+T)", n2="Puedes cambiarlo luego en los ajustes.", start="Empezar",
               back="Atrás"),
    "pt": dict(t1="Escolha seu idioma", s1="A interface e as traduções usarão este idioma.", next="Continuar",
               t2="Escolha o idioma do servidor", s2="O idioma usado pela maioria dos jogadores do seu servidor.", incoming="Mensagens dos outros",
               outgoing="Suas mensagens (Ctrl+T)", n2="Você pode mudar depois nas configurações.", start="Começar",
               back="Voltar"),
    "it": dict(t1="Scegli la tua lingua", s1="Interfaccia e traduzioni useranno questa lingua.", next="Continua",
               t2="Scegli la lingua del server", s2="La lingua usata dalla maggior parte dei giocatori del tuo server.", incoming="Messaggi degli altri",
               outgoing="I tuoi messaggi (Ctrl+T)", n2="Puoi cambiarla più tardi nelle impostazioni.", start="Inizia",
               back="Indietro"),
    "ru": dict(t1="Выберите язык", s1="На нём будут интерфейс и переводы.", next="Далее",
               t2="Выберите язык сервера", s2="Язык, на котором общается большинство игроков вашего сервера.", incoming="Чужие сообщения",
               outgoing="Ваши сообщения (Ctrl+T)", n2="Потом можно изменить в настройках.", start="Начать",
               back="Назад"),
}


class FirstRun:
    """两步小窗口。结果在 self.result：(我的语言, 简繁或 None, 服务器语言)；用户直接关掉就是 None。"""

    def __init__(self, guess="en", variant=None, server=None, icon=None, parent=None):
        self.result = None
        self.root = tk.Toplevel(parent) if parent else tk.Tk()
        self.root.title("RuneLingo")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        if icon:
            try:
                self.root.iconbitmap(icon)
            except tk.TclError:
                pass
        self.pick = next((i for i, c in enumerate(CHOICES) if c[0] == guess and (c[2] in (None, variant) or not variant)), 2)
        self.server = server
        self.k = self.root.winfo_fpixels("1i") / 96.0          # 系统缩放：像素尺寸要跟着放大，字体 Tk 自己会放大
        self.col = int(230 * self.k)                           # 一列选项的宽度；两步的窗口一样宽，切换时不跳
        self.body = tk.Frame(self.root, bg=BG, padx=int(28 * self.k), pady=int(22 * self.k))
        self.body.pack(fill="both", expand=True)
        self.step = 1
        self.draw()
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        x, y = (self.root.winfo_screenwidth() - w) // 2, (self.root.winfo_screenheight() - h) // 3
        self.root.geometry("+%d+%d" % (x, y))

    # --- 小部件 ---
    def texts(self):
        code, _, variant = CHOICES[self.pick]
        return TEXTS[variant or code]

    @staticmethod
    def paint(box, on):
        box.configure(bg=SEC_HOVER if on else SEC, fg=WHITE if on else TEXT, highlightbackground=GOLD if on else EDGE)

    def button(self, parent, label, command, primary=True):
        b = tk.Label(parent, text=label, bg=BTN if primary else SEC, fg=WHITE if primary else TEXT,
                     font=(FONT, 11, "bold" if primary else "normal"), padx=22, pady=8, cursor="hand2")
        b.bind("<Button-1>", lambda e: command())
        b.bind("<Enter>", lambda e: b.configure(bg=BTN_HOVER if primary else SEC_HOVER))
        b.bind("<Leave>", lambda e: b.configure(bg=BTN if primary else SEC))
        return b

    def grid_options(self, items, chosen, command):
        """两列等宽的选项。items：[(下标或代码, 名字)]。返回 {下标或代码: 那个选项}，选中时只换颜色，不重画。"""
        grid = tk.Frame(self.body, bg=BG)
        grid.pack(fill="x", pady=(14, 0))
        for col in (0, 1):
            grid.grid_columnconfigure(col, weight=1, uniform="opt", minsize=self.col)
        boxes = {}
        for n, (key, label) in enumerate(items):
            box = tk.Label(grid, text=label, font=(FONT, 11), anchor="w", padx=14, pady=7, cursor="hand2",
                           highlightthickness=1)
            self.paint(box, key == chosen)
            box.bind("<Button-1>", lambda e, key=key: command(key))
            box.grid(row=n // 2, column=n % 2, sticky="ew", padx=(0, 8) if n % 2 == 0 else (0, 0), pady=(0, 8))
            boxes[key] = box
        return boxes

    def label(self, parent, key, **kw):
        """一行文字，记在 self.lines[key] 里：换语言时只改字，不重建。"""
        w = tk.Label(parent, text=self.texts().get(key, ""), justify="left", **kw)
        self.lines[key] = w
        return w

    # --- 画（只在换步骤时整页重画；点选项只改颜色和文字，不闪）---
    def draw(self):
        for w in self.body.winfo_children():
            w.destroy()
        self.lines = {}
        wrap = self.col * 2
        if self.step == 1:
            self.label(self.body, "t1", bg=BG, fg=WHITE, font=(FONT, 16, "bold"), anchor="w", wraplength=wrap).pack(fill="x")
            self.label(self.body, "s1", bg=BG, fg=DIM, font=(FONT, 10), anchor="w", wraplength=wrap).pack(fill="x", pady=(4, 0))
            self.boxes = self.grid_options([(i, c[1]) for i, c in enumerate(CHOICES)], self.pick, self.choose_mine)
            row = tk.Frame(self.body, bg=BG)
            row.pack(fill="x", pady=(10, 0))
            self.lines["next"] = self.button(row, self.texts()["next"], self.go_step2)
            self.lines["next"].pack(side="right")
            return
        mine = CHOICES[self.pick][0]
        servers = [(c, n) for c, n in SERVER_NAMES.items() if c != mine]
        if self.server not in dict(servers):
            self.server = "en" if mine != "en" else None
        self.label(self.body, "t2", bg=BG, fg=WHITE, font=(FONT, 16, "bold"), anchor="w", wraplength=wrap).pack(fill="x")
        self.label(self.body, "s2", bg=BG, fg=DIM, font=(FONT, 10), anchor="w", wraplength=wrap).pack(fill="x", pady=(4, 0))
        self.boxes = self.grid_options(servers, self.server, self.choose_server)
        card = tk.Frame(self.body, bg=CARD, padx=14, pady=10, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x", pady=(4, 0))
        card.grid_columnconfigure(1, weight=1)
        self.pairs = []
        for r, key in enumerate(("incoming", "outgoing")):
            self.label(card, key, bg=CARD, fg=DIM, font=(FONT, 9), anchor="w").grid(row=r, column=0, sticky="w", pady=2)
            pair = tk.Label(card, text="", bg=CARD, fg=GOLD, font=(FONT, 9, "bold"), anchor="e")
            pair.grid(row=r, column=1, sticky="e", pady=2)
            self.pairs.append(pair)
        self.label(self.body, "n2", bg=BG, fg=DIM, font=(FONT, 9), anchor="w", wraplength=wrap).pack(fill="x", pady=(10, 0))
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        self.button(row, self.texts()["back"], self.go_step1, primary=False).pack(side="left")
        self.start_button = self.button(row, self.texts()["start"], self.finish)
        self.show_pair()

    def show_pair(self):
        """第二步下面那两行「谁的话 → 翻成什么」，和「开始」按钮：没选服务器语言时空着、不出按钮。"""
        mine = CHOICES[self.pick][0]
        me = SERVER_NAMES[mine] if mine != "zh" else CHOICES[self.pick][1]
        them = SERVER_NAMES.get(self.server, "")
        self.pairs[0].configure(text="%s  →  %s" % (them, me) if them else "")
        self.pairs[1].configure(text="%s  →  %s" % (me, them) if them else "")
        if them:
            self.start_button.pack(side="right")
        else:
            self.start_button.pack_forget()

    def choose_mine(self, index):
        self.paint(self.boxes[self.pick], False)
        self.pick = index
        self.paint(self.boxes[index], True)
        tx = self.texts()
        for key, w in self.lines.items():           # 整页文字换成刚选的语言
            w.configure(text=tx[key])

    def choose_server(self, code):
        if self.server in self.boxes:
            self.paint(self.boxes[self.server], False)
        self.server = code
        self.paint(self.boxes[code], True)
        self.show_pair()

    def go_step1(self):
        self.step = 1
        self.draw()

    def go_step2(self):
        self.step = 2
        self.draw()

    def finish(self):
        code, _, variant = CHOICES[self.pick]
        self.result = (code, variant, self.server)
        self.root.destroy()

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)
        self.root.mainloop()
        return self.result
