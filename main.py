# main.py — окно Эхо
"""
Интерфейс Эхо: чат + живая панель памяти.

• Сообщения — карточки с отметкой времени и цветным ярлыком типа ответа
  (обучение / вывод / память / советник), служебный «[XXX]» больше не мешает читать.
• Эхо отвечает в фоне — окно не замирает, видно «Эхо думает…».
• Справа — панель «Память»: сколько выучено сегодня и всего, сколько исправлено,
  лента последних выученных фактов (из журнала обучения), состояние и действия.
• Быстрые вопросы под полем ввода, история сообщений на ↑/↓.
• Горячие клавиши: Enter — отправить, Shift+Enter — новая строка, ↑/↓ — история,
  Ctrl+L — очистить чат, Ctrl+B — скрыть/показать панель, Esc — очистить поле.
"""
import os
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import messagebox

from echo_core.config import SYSTEM_VERSION, KNOWLEDGE_INPUT_DIR
from echo_core.echo_core import EchoCore

# ─── Тема ────────────────────────────────────────────────────────
C = {
    "bg": "#0e1116", "panel": "#141922", "card": "#1a2029", "card_hi": "#202837",
    "border": "#262e3b", "text": "#e7eaf0", "muted": "#8b95a8", "faint": "#5d6678",
    "accent": "#7c9cff", "accent_dim": "#3a4a7a", "user": "#22304d", "echo": "#18202b",
    "ok": "#3ecf8e", "warn": "#f5b84b", "bad": "#ff6b6b", "violet": "#b18cff", "cyan": "#5ec8f2",
}
BADGES = {
    "DUL": ("обучение", C["ok"]), "ВЫВОД": ("вывод", C["violet"]), "ПАМЯТЬ": ("память", C["warn"]),
    "СОВЕТНИК": ("советник", C["bad"]), "ЗАЩИТА": ("защита", C["bad"]), "СКИЛЛ": ("команда", C["cyan"]),
    "ОШИБКА": ("ошибка", C["bad"]), "ПОНИМАНИЕ": ("понимание", C["cyan"]),
}
MODE_RU = {"stable": "стабильна", "analytical": "анализирует", "exploratory": "исследует",
           "curious": "любопытна", "inspired": "вдохновлена"}
MOOD_RU = {"curious": "любопытство", "inspired": "вдохновение", "analytical": "сосредоточенность",
           "playful": "игривость", "calm": "спокойствие", "tired": "усталость", "sad": "грусть"}
QUICK = ["Что ты запомнила сегодня?", "Сколько ты знаешь?", "Что ты не знаешь про ", "/помощь"]
PLACEHOLDER = "Напиши Эхо…   Enter — отправить · Shift+Enter — новая строка"


def pick_font(candidates, fallback="TkDefaultFont"):
    families = set(tkfont.families())
    for name in candidates:
        if name in families:
            return name
    return fallback


def split_badge(response: str):
    """«[ВЫВОД] Да…» → ("вывод", цвет, "Да…"). Режимы вроде [STABLE] — просто «ответ»."""
    text = response.strip()
    if text.startswith("[") and "]" in text[:16]:
        tag, body = text[1:].split("]", 1)
        label, color = BADGES.get(tag.strip().upper(), ("ответ", C["muted"]))
        return label, color, body.strip()
    return "ответ", C["muted"], text


class FlatButton(tk.Label):
    """Плоская кнопка с подсветкой при наведении (tk.Button на Windows плохо красится)."""

    def __init__(self, master, text, command, bg=None, fg=None, hover=None, font=None, padx=12, pady=7, **kw):
        self._bg, self._hover = bg or C["card"], hover or C["card_hi"]
        self._fg = fg or C["text"]
        self._command, self._enabled = command, True
        super().__init__(master, text=text, bg=self._bg, fg=self._fg, font=font, padx=padx, pady=pady,
                         cursor="hand2", **kw)
        self.bind("<Enter>", lambda e: self._enabled and self.config(bg=self._hover))
        self.bind("<Leave>", lambda e: self.config(bg=self._bg))
        self.bind("<Button-1>", lambda e: self._enabled and self._command())

    def set_enabled(self, enabled: bool, text: str = None):
        self._enabled = enabled
        self.config(fg=self._fg if enabled else C["faint"], cursor="hand2" if enabled else "arrow")
        if text:
            self.config(text=text)


class AssistantGUI:
    def __init__(self, root):
        self.root = root
        self.core = EchoCore()
        self.core.gui_callbacks["clear_chat"] = lambda: self.root.after(0, self.clear_chat)
        self._busy = False
        self._closing = False
        # Входящие реплики хранятся в FIFO-очереди. Пока Эхо отвечает,
        # новые сообщения принимаются и ждут своей очереди, а не отбрасываются.
        self._dialogue_queue = queue.Queue()
        self._dialogue_queue_lock = threading.Lock()
        self._dialogue_worker_active = False
        self._pending_response_callbacks = 0
        self._history, self._hist_pos = [], 0
        self.llm_thread = None
        self.llm_stop_event = threading.Event()
        self._background_threads = set()
        self._background_threads_lock = threading.Lock()
        self._pending_background_callbacks = 0

        self.ui = pick_font(["Segoe UI", "Inter", "Noto Sans", "DejaVu Sans", "Arial"])
        self.mono = pick_font(["Cascadia Mono", "Consolas", "DejaVu Sans Mono"])
        self.f = {
            "body": (self.ui, 11), "small": (self.ui, 9), "bold": (self.ui, 11, "bold"),
            "title": (self.ui, 14, "bold"), "big": (self.ui, 18, "bold"), "badge": (self.ui, 8, "bold"),
        }

        root.title("Эхо")
        root.geometry("1180x760")
        root.minsize(760, 520)
        root.configure(bg=C["bg"])

        self._build_header()
        body = tk.Frame(root, bg=C["bg"])
        body.pack(fill=tk.BOTH, expand=True)
        self.side = tk.Frame(body, bg=C["panel"], width=310)
        self.side.pack(side=tk.RIGHT, fill=tk.Y)
        self.side.pack_propagate(False)
        self._build_side()
        main = tk.Frame(body, bg=C["bg"])
        main.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._build_chat(main)
        self._build_input(main)

        self._welcome()
        # Восстановление запускается уже внутри Tk event loop: worker не
        # обращается к root.after до старта mainloop.
        self.root.after(0, self._recover_dialogue_turns)
        self.refresh_panel()
        self.check_proactive_queue()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        for seq, fn in (("<Control-l>", self.clear_chat), ("<Control-Cyrillic_de>", self.clear_chat),
                        ("<Control-b>", self.toggle_panel), ("<Control-Cyrillic_i>", self.toggle_panel)):
            root.bind(seq, lambda e, fn=fn: (fn(), "break")[1])
        self.entry.focus_set()

    # ─── Построение ──────────────────────────────────────────────
    def _build_header(self):
        bar = tk.Frame(self.root, bg=C["panel"], height=56)
        bar.pack(fill=tk.X)
        bar.pack_propagate(False)
        self.dot = tk.Label(bar, text="●", fg=C["ok"], bg=C["panel"], font=(self.ui, 14))
        self.dot.pack(side=tk.LEFT, padx=(18, 6))
        tk.Label(bar, text="Эхо", fg=C["text"], bg=C["panel"], font=self.f["title"]).pack(side=tk.LEFT)
        self.state_lbl = tk.Label(bar, text="", fg=C["muted"], bg=C["panel"], font=self.f["small"])
        self.state_lbl.pack(side=tk.LEFT, padx=12, pady=(4, 0))
        FlatButton(bar, "☰  Память", self.toggle_panel, bg=C["panel"], hover=C["card"],
                   font=self.f["small"]).pack(side=tk.RIGHT, padx=12)
        tk.Frame(self.root, bg=C["border"], height=1).pack(fill=tk.X)

    def _build_chat(self, parent):
        wrap = tk.Frame(parent, bg=C["bg"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=(18, 8), pady=(12, 0))
        sb = tk.Scrollbar(wrap, troughcolor=C["bg"], bg=C["card"], activebackground=C["card_hi"],
                          bd=0, highlightthickness=0, width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.chat = tk.Text(wrap, wrap=tk.WORD, bg=C["bg"], fg=C["text"], bd=0, highlightthickness=0,
                            font=self.f["body"], padx=6, pady=6, cursor="arrow", yscrollcommand=sb.set,
                            insertwidth=0, selectbackground=C["accent_dim"], spacing1=0, spacing3=0)
        self.chat.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.chat.yview)
        t = self.chat.tag_configure
        t("meta_user", foreground=C["accent"], font=self.f["small"], spacing1=14, lmargin1=120)
        t("user", background=C["user"], foreground=C["text"], lmargin1=120, lmargin2=120,
          rmargin=14, spacing1=8, spacing2=3, spacing3=8)
        t("meta_echo", foreground=C["faint"], font=self.f["small"], spacing1=14, lmargin1=14)
        t("echo", background=C["echo"], foreground=C["text"], lmargin1=18, lmargin2=18, rmargin=170,
          spacing1=8, spacing2=3, spacing3=8)
        try:  # Tk 8.6.6+: поля внутри «пузыря» закрашиваются его цветом — ровные отступы
            t("user", lmargincolor=C["bg"])
            t("echo", lmargincolor=C["echo"])
        except tk.TclError:
            pass
        t("system", foreground=C["faint"], font=self.f["small"], justify=tk.CENTER, spacing1=6, spacing3=6)
        t("thinking", foreground=C["muted"], font=(self.ui, 10, "italic"), lmargin1=14, spacing1=10)
        for label, color in list(BADGES.values()) + [("ответ", C["muted"])]:
            t(f"badge_{label}", foreground=color, font=self.f["badge"])
        self.chat.bind("<Key>", lambda e: None if (e.state & 0x4) else "break")  # только чтение, но копировать можно
        self._setup_clipboard(self.chat, allow_paste=False)
        self._setup_context_menu(self.chat, allow_paste=False)

    def _build_input(self, parent):
        chips = tk.Frame(parent, bg=C["bg"])
        chips.pack(fill=tk.X, padx=18, pady=(10, 6))
        for q in QUICK:
            FlatButton(chips, q.strip(), lambda q=q: self._quick(q), bg=C["card"], hover=C["card_hi"],
                       fg=C["muted"], font=self.f["small"], padx=10, pady=4).pack(side=tk.LEFT, padx=(0, 6))

        box = tk.Frame(parent, bg=C["border"], padx=1, pady=1)
        box.pack(fill=tk.X, padx=18, pady=(0, 16))
        inner = tk.Frame(box, bg=C["card"])
        inner.pack(fill=tk.BOTH, expand=True)
        self.send_btn = FlatButton(inner, "Отправить ➤", self.send_message, bg=C["accent"], hover="#94afff",
                                   fg="#0e1116", font=self.f["bold"], padx=16, pady=8)
        self.send_btn.pack(side=tk.RIGHT, padx=8, pady=8, anchor="s")
        self.entry = tk.Text(inner, height=3, wrap=tk.WORD, bg=C["card"], fg=C["text"], bd=0,
                             highlightthickness=0, insertbackground=C["text"], font=self.f["body"],
                             padx=12, pady=10, selectbackground=C["accent_dim"])
        self.entry.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.entry.bind("<Return>", self._on_enter)
        self.entry.bind("<Shift-Return>", lambda e: (self.entry.insert(tk.INSERT, "\n"), "break")[1])
        self.entry.bind("<Up>", lambda e: self._history_step(-1))
        self.entry.bind("<Down>", lambda e: self._history_step(1))
        self.entry.bind("<Escape>", lambda e: self.entry.delete("1.0", tk.END))
        self.entry.bind("<FocusIn>", lambda e: self._placeholder(False))
        self.entry.bind("<FocusOut>", lambda e: self._placeholder(True))
        self._setup_clipboard(self.entry, allow_paste=True)
        self._setup_context_menu(self.entry, allow_paste=True)

    def _section(self, parent, title):
        tk.Label(parent, text=title.upper(), fg=C["faint"], bg=C["panel"], font=self.f["badge"],
                 anchor="w").pack(fill=tk.X, padx=18, pady=(18, 8))

    def _build_side(self):
        self._section(self.side, "Память")
        grid = tk.Frame(self.side, bg=C["panel"])
        grid.pack(fill=tk.X, padx=14)
        self.stats = {}
        for i, (key, label, color) in enumerate((("today", "сегодня выучено", C["ok"]),
                                                  ("total", "всего от тебя", C["accent"]),
                                                  ("fixed", "исправлено", C["warn"]),
                                                  ("laws", "законов", C["violet"]))):
            card = tk.Frame(grid, bg=C["card"], padx=12, pady=8)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=4, pady=4)
            grid.columnconfigure(i % 2, weight=1)
            val = tk.Label(card, text="—", fg=color, bg=C["card"], font=self.f["big"], anchor="w")
            val.pack(fill=tk.X)
            tk.Label(card, text=label, fg=C["muted"], bg=C["card"], font=self.f["small"], anchor="w").pack(fill=tk.X)
            self.stats[key] = val

        self._section(self.side, "Недавно выучено")
        self.recent = tk.Text(self.side, height=7, wrap=tk.WORD, bg=C["panel"], fg=C["text"], bd=0,
                              highlightthickness=0, font=self.f["small"], padx=18, cursor="arrow")
        self.recent.pack(fill=tk.X)
        self.recent.tag_configure("time", foreground=C["faint"])
        self.recent.tag_configure("neg", foreground=C["warn"])
        self.recent.tag_configure("off", foreground=C["faint"], overstrike=True)
        self.recent.bind("<Key>", lambda e: None if (e.state & 0x4) else "break")

        self._section(self.side, "Уровни памяти")
        self.levels_lbl = tk.Label(self.side, text="—", fg=C["muted"], bg=C["panel"], font=self.f["small"],
                                   justify="left", anchor="w", wraplength=300)
        self.levels_lbl.pack(fill=tk.X, padx=18)

        self._section(self.side, "Разум")
        self.mind_lbl = tk.Label(self.side, text="—", fg=C["muted"], bg=C["panel"], font=self.f["small"],
                                 justify="left", anchor="w", wraplength=300)
        self.mind_lbl.pack(fill=tk.X, padx=18)

        self._section(self.side, "Действия")
        acts = tk.Frame(self.side, bg=C["panel"])
        acts.pack(fill=tk.X, padx=14)

        acts.columnconfigure(0, weight=1, uniform="a")
        acts.columnconfigure(1, weight=1, uniform="a")
        slot = [0]

        def action(text, fn, wide=False, danger=False):
            colors = dict(bg="#3a1c22", fg=C["bad"], hover="#5a2630") if danger else {}
            b = FlatButton(acts, text, fn, font=self.f["small"], anchor="w", padx=8, pady=6, **colors)
            r, c = divmod(slot[0], 2)
            if wide and c:
                r, c = r + 1, 0
            b.grid(row=r, column=c, columnspan=2 if wide else 1, sticky="ew", padx=2, pady=2)
            slot[0] = (r * 2 + c) + (2 if wide else 1)
            return b

        self.llm_button = action("🎓  Класс: Эхо учится у ИИ (LM Studio)", self.open_class, wide=True)
        self.teach_button = action("🎓  Режим «учит другой ИИ»: выкл", self.toggle_teaching_mode, wide=True)
        self.crystal_button = action("💎 Кристаллизация", self.start_file_learning)
        self.sleep_button = action("💤 Сон", self.start_sleep)
        action("🧠 Монолог", lambda: self._send_text("внутренний монолог"))
        action("🧩 Обобщения", lambda: self._send_text("обобщения"))
        action("🔗 Проверка памяти", lambda: self._send_text("проверка памяти"))
        action("🕸 Экспорт графа", lambda: self._send_text("экспорт графа"))
        action("📤 Экспорт JSON", lambda: self._send_text("/экспорт"))
        action("❔ Команды", lambda: self._send_text("/помощь"))
        action("🧽 Очистить чат", self.clear_chat)
        action("⚠  Стереть знания от ИИ…  (опасно)", self.purge_facts, wide=True, danger=True)

    # ─── Чат ─────────────────────────────────────────────────────
    def _welcome(self):
        emb = "эмбеддинги активны" if self.core.embedder.model else "поиск по словам"
        ethics = "ограничения включены" if self.core.safety.ethics.get("enabled", True) else "ограничения ОТКЛЮЧЕНЫ"
        self._system(f"{SYSTEM_VERSION}  ·  {emb}  ·  {ethics}")
        name = self.core.get_self_name() or "Эхо"
        self._echo_msg(f"Привет! Я {name}. Учи меня фактами («Кит — это млекопитающее», «Пингвин не летает»), "
                       "спрашивай — я рассуждаю по цепочкам и помню, откуда что знаю.", "ответ", C["muted"])

    def _stamp(self):
        return datetime.now().strftime("%H:%M")

    def _system(self, text):
        self.chat.insert(tk.END, text + "\n", "system")
        self.chat.see(tk.END)

    def _user_msg(self, text):
        self.chat.insert(tk.END, f"Ты · {self._stamp()}\n", "meta_user")
        self.chat.insert(tk.END, f"   {text}\n", "user")
        self.chat.see(tk.END)

    def _echo_msg(self, body, label, color):
        self.chat.insert(tk.END, f"Эхо · {self._stamp()}   ", "meta_echo")
        self.chat.insert(tk.END, f"{label.upper()}\n", f"badge_{label}")
        self.chat.insert(tk.END, f"{body}\n", "echo")
        self.chat.see(tk.END)

    def append_chat(self, text):
        """Для фоновых процессов (сон, LM Studio): короткие служебные строки."""
        self._schedule_background_callback(self._system, text.strip())

    def clear_chat(self):
        self.chat.delete("1.0", tk.END)
        self._system("Чат очищен — память Эхо осталась на месте.")

    def _placeholder(self, show):
        current = self.entry.get("1.0", "end-1c")
        if show and not current:
            self.entry.insert("1.0", PLACEHOLDER)
            self.entry.config(fg=C["faint"])
        elif not show and current == PLACEHOLDER:
            self.entry.delete("1.0", tk.END)
            self.entry.config(fg=C["text"])

    def _quick(self, q):
        self._placeholder(False)
        self.entry.delete("1.0", tk.END)
        self.entry.insert("1.0", q)
        if q.endswith(" "):
            self.entry.focus_set()  # «Что ты не знаешь про …» — допиши понятие
        else:
            self.send_message()

    def _on_enter(self, event):
        self.send_message()
        return "break"

    def _history_step(self, step):
        if not self._history or "\n" in self.entry.get("1.0", "end-1c"):
            return None
        self._hist_pos = max(0, min(len(self._history), self._hist_pos + step))
        text = self._history[self._hist_pos] if self._hist_pos < len(self._history) else ""
        self.entry.delete("1.0", tk.END)
        self.entry.insert("1.0", text)
        return "break"

    def _send_text(self, text):
        self.entry.delete("1.0", tk.END)
        self.entry.insert("1.0", text)
        self.send_message()

    def send_message(self):
        text = self.entry.get("1.0", tk.END).strip()
        if not text or text == PLACEHOLDER or self._closing:
            return
        if getattr(self, "_in_lesson", False):
            self._system("Эхо сейчас на уроке в Классе — дождись конца урока или останови его.")
            return
        # Режим фиксируется для конкретной реплики в момент отправки.
        teaching_mode = bool(self.core._teaching_by_ai)
        try:
            # Реплика фиксируется в SQLite до очистки поля ввода и до ответа.
            turn_id = self.core.enqueue_dialogue_turn(text, teaching_mode)
        except Exception as exc:
            self._system(f"❌ Не удалось сохранить сообщение; оно осталось в поле ввода: {exc}")
            return
        # После долговечной записи сразу передаём ход worker. Даже если
        # обновление виджетов завершится ошибкой, принятая реплика уже в работе.
        start_worker = False
        with self._dialogue_queue_lock:
            self._dialogue_queue.put((turn_id, text, teaching_mode))
            if not self._dialogue_worker_active:
                self._dialogue_worker_active = True
                start_worker = True
        if start_worker:
            threading.Thread(target=self._process_dialogue_queue, daemon=True).start()
        self.entry.delete("1.0", tk.END)
        self._history.append(text)
        self._hist_pos = len(self._history)
        self._user_msg(text)
        self.chat.insert(tk.END, "Эхо думает…\n", "thinking")
        self.chat.see(tk.END)
        self._set_busy(True)

    def _schedule_dialogue_callback(self, callback, *args):
        """Планирует callback диалога; при ошибке Tk освобождает барьер закрытия."""
        try:
            self.root.after(0, callback, *args)
            return True
        except Exception as exc:
            with self._dialogue_queue_lock:
                self._pending_response_callbacks = max(
                    0, self._pending_response_callbacks - 1
                )
            try:
                self.core.logger.error(
                    f"[Диалог] Не удалось запланировать callback: {exc}",
                    exc_info=True,
                )
            except Exception:
                pass
            return False

    def _process_dialogue_queue(self):
        """Последовательно обрабатывает все принятые сообщения без потери порядка."""
        while True:
            try:
                turn_id, text, teaching_mode = self._dialogue_queue.get_nowait()
            except queue.Empty:
                # Проверка и снятие флага под тем же lock, что и постановка:
                # новая реплика либо попадёт в эту очередь, либо запустит worker.
                with self._dialogue_queue_lock:
                    if self._dialogue_queue.empty():
                        self._dialogue_worker_active = False
                        self._pending_response_callbacks += 1
                        schedule_idle = True
                    else:
                        schedule_idle = False
                if schedule_idle:
                    self._schedule_dialogue_callback(self._deliver_dialogue_idle)
                    return
                continue
            try:
                response = self.core.process_dialogue_turn(turn_id)
            except Exception as exc:
                # Ошибка одного хода не останавливает очередь и не скрывает её
                # от пользователя: для этой реплики показывается явная ошибка.
                response = f"[ОШИБКА] Не удалось обработать эту реплику: {exc}"
            finally:
                self._dialogue_queue.task_done()
            with self._dialogue_queue_lock:
                self._pending_response_callbacks += 1
            self._schedule_dialogue_callback(
                self._deliver_queued_response, response, teaching_mode, turn_id
            )

    def _deliver_queued_response(self, response, teaching_mode, turn_id):
        try:
            self._show_response(response, teaching_mode)
            # Снимаем отметку только после фактического вывода ответа в чат.
            self.core.acknowledge_dialogue_delivery(turn_id)
        except Exception as exc:
            # Ответ остаётся со статусом ready и будет восстановлен при запуске.
            try:
                self.core.logger.error(
                    f"[Диалог] Не удалось доставить ответ {turn_id}: {exc}",
                    exc_info=True,
                )
            except Exception:
                pass
        finally:
            with self._dialogue_queue_lock:
                self._pending_response_callbacks = max(
                    0, self._pending_response_callbacks - 1
                )

    def _recover_dialogue_turns(self):
        """Восстанавливает входящие реплики и готовые ответы после перезапуска."""
        if self._closing:
            return
        try:
            turns = self.core.recover_dialogue_turns()
        except Exception as exc:
            self._system(f"❌ Не удалось восстановить очередь диалога: {exc}")
            return
        if not turns:
            return
        start_worker = False
        for turn in turns:
            self._user_msg(turn["user_text"])
            marker = (
                "Эхо восстанавливает сохранённый ответ…"
                if turn["status"] == "ready"
                else "Эхо продолжает незавершённый ход…"
            )
            self.chat.insert(tk.END, marker + "\n", "thinking")
            with self._dialogue_queue_lock:
                self._dialogue_queue.put((
                    turn["turn_id"], turn["user_text"], turn["teaching_mode"]
                ))
        self.chat.see(tk.END)
        with self._dialogue_queue_lock:
            if not self._dialogue_worker_active:
                self._dialogue_worker_active = True
                start_worker = True
        self._set_busy(True)
        if start_worker:
            threading.Thread(target=self._process_dialogue_queue, daemon=True).start()

    def _deliver_dialogue_idle(self):
        try:
            # Старый idle-callback не должен погасить индикатор, если за это
            # время уже пришла новая реплика и стартовал следующий worker.
            with self._dialogue_queue_lock:
                still_active = (
                    self._dialogue_worker_active or not self._dialogue_queue.empty()
                )
            if not still_active:
                self._set_busy(False)
        finally:
            with self._dialogue_queue_lock:
                self._pending_response_callbacks = max(
                    0, self._pending_response_callbacks - 1
                )

    def _show_response(self, response, teaching_mode=False):
        ranges = self.chat.tag_ranges("thinking")
        if ranges:
            # Ответы выдаются FIFO, поэтому закрываем самый ранний индикатор.
            self.chat.delete(ranges[0], ranges[1])
        if teaching_mode and response in ("ok", ""):
            response = ("[DUL] Приняла факты от ИИ-учителя (с пониженным доверием)." if response == "ok"
                        else "[DUL] В этом тексте я не нашла фактов.")
        label, color, body = split_badge(response or "…")
        self._echo_msg(body, label, color)
        self.refresh_panel()

    def _set_busy(self, busy):
        self._busy = busy
        # Во время обычного ответа отправка остаётся доступной: сообщение
        # будет добавлено в FIFO. Во время урока ввод по-прежнему блокируется.
        self.send_btn.set_enabled(
            not getattr(self, "_in_lesson", False) and not self._closing
        )
        self.dot.config(fg=C["warn"] if busy else C["ok"])

    # ─── Панель памяти ───────────────────────────────────────────
    def refresh_panel(self):
        try:
            db = self.core.db
            start = datetime.combine(datetime.now().date(), datetime.min.time()).timestamp()
            one = lambda sql, p=(): (db.fetchone(sql, p) or [0])[0]
            mine = "AND method NOT IN ('innate','self_formed')"
            self.stats["today"].config(text=one(
                f"SELECT COUNT(*) FROM learning_journal WHERE status='active' AND created>=? {mine}", (start,)))
            self.stats["total"].config(text=one(f"SELECT COUNT(*) FROM learning_journal WHERE status='active' {mine}"))
            self.stats["fixed"].config(text=one("SELECT COUNT(*) FROM learning_journal WHERE status='rejected'"))
            self.stats["laws"].config(text=one("SELECT COUNT(*) FROM survival_matrix"))
            rows = db.fetchall("SELECT subject, relation, object, status, created FROM learning_journal "
                               "WHERE method NOT IN ('innate') ORDER BY created DESC LIMIT 14")
            self.recent.delete("1.0", tk.END)
            if not rows:
                self.recent.insert(tk.END, "Пока пусто. Научи меня чему-нибудь.", "time")
            for subj, rel, obj, status, created in rows:
                text = self.core._fact_to_text({"source": subj, "relation": rel, "target": obj})
                self.recent.insert(tk.END, datetime.fromtimestamp(created).strftime("%H:%M  "), "time")
                tag = "off" if status != "active" else ("neg" if rel.startswith("NOT_") else "")
                self.recent.insert(tk.END, text + "\n", tag)
            lv = getattr(self.core, "levels", None)
            if lv is not None:
                from memory.levels import LEVELS
                c = lv.counts()
                order = ("core", "base", "semantic", "episodic", "procedural", "social", "self", "language", "affective")
                self.levels_lbl.config(text="  ·  ".join(f"{LEVELS[k][0]} {c.get(k, 0)}" for k in order))
            mind = getattr(self.core, "mind", None)
            if mind is not None:
                self.mind_lbl.config(text=mind.summary())
            mode = self.core.state.cognitive.mode
            mood = getattr(self.core.state.personality, "mood", "")
            self.state_lbl.config(text=f"{MODE_RU.get(mode, mode)}  ·  настроение: {MOOD_RU.get(mood, mood)}"
                                       f"  ·  {SYSTEM_VERSION.split('[')[0].strip()}")
        except Exception as e:  # панель не должна ронять окно
            self.state_lbl.config(text=f"панель: {e}")

    def toggle_panel(self):
        if self.side.winfo_ismapped():
            self.side.pack_forget()
        else:
            self.side.pack(side=tk.RIGHT, fill=tk.Y)

    def check_proactive_queue(self):
        if self._closing:
            return
        if not self._busy and not self.core._teaching_by_ai:
            msg = self.core.process_proactive_queue()
            if msg:
                label, color, body = split_badge(msg)
                self._echo_msg(body, "ответ" if label == "ответ" else label, color)
        self.root.after(30000, self.check_proactive_queue)

    # ─── Действия ────────────────────────────────────────────────
    def start_file_learning(self):
        if self._closing:
            return
        crys = self.core.crystallization
        files = crys.inbox_files()
        inbox = os.path.abspath(KNOWLEDGE_INPUT_DIR)
        if not files:
            self.append_chat(f"💎 Папка для кристаллизации пуста. Положи тексты (.txt, .md, .json…) в {inbox} "
                             "и нажми снова — Эхо выделит из них законы через LM Studio.")
            return
        model = crys.pick_model()
        if not model:
            self.append_chat("💎 LM Studio не отвечает. Запусти сервер в LM Studio и загрузи модель — файлы подождут.")
            return
        self.append_chat(f"💎 Кристаллизация: файлов {len(files)}, модель {model}. Это может занять несколько минут…")
        self.crystal_button.set_enabled(False, "💎 Идёт…")

        def run():
            start = time.time()
            try:
                count = self.core.process_knowledge_inbox()
                left = crys.inbox_files()
                self.append_chat(f"✨ Кристаллизация заняла {round(time.time() - start)} с. Новых законов: {count}."
                                 + (" Усвоенные файлы перенесены в knowledge_input\\_усвоено." if count else "")
                                 + (f" Не получилось с файлами: {', '.join(left)} — они остались в папке." if left else ""))
            except Exception as e:
                self.append_chat(f"❌ Ошибка кристаллизации: {e}")
            finally:
                self._schedule_background_callback(self._finish_crystallization_ui)

        self._start_background_worker(run, name="echo-crystallization")

    def start_sleep(self):
        if self._closing:
            return
        self.append_chat("💤 Эхо засыпает: снимок памяти, уборка, проверка, поиск закономерностей…")
        self.sleep_button.set_enabled(False, "💤 Спит…")

        def run():
            try:
                report = self.core.run_sleep_phase()
                self._schedule_background_callback(self._show_report, report)
            except Exception as e:
                self.append_chat(f"❌ Ошибка сна: {e}")
            finally:
                self._schedule_background_callback(self._finish_sleep_ui)

        self._start_background_worker(run, name="echo-sleep")

    def toggle_teaching_mode(self):
        """Режим, в котором Эхо учит другой ИИ: всё, что пишется в чат, разбирается
        как пакет фактов (с пониженным доверием источнику «local_llm_teacher»)."""
        if self._closing:
            return
        on = not self.core._teaching_by_ai
        self.core.set_teaching_mode(on)
        self.teach_button.set_enabled(True, f"🎓  Режим «учит другой ИИ»: {'ВКЛ' if on else 'выкл'}")
        self.append_chat("🎓 Режим обучения от другого ИИ включён: вставляй ответы ИИ в чат, Эхо разберёт их на факты."
                         if on else "🎓 Режим обучения от другого ИИ выключен — обычный разговор.")

    def toggle_llm_learning(self):
        if self._closing:
            return
        if self.llm_thread and self.llm_thread.is_alive():
            self.append_chat("⏹ Останавливаю обучение…")
            self.llm_stop_event.set()
            self.llm_button.set_enabled(False, "⏹  Останавливается…")
            return
        from echo_core.overnight_learning import run_overnight_learning_session
        self.append_chat("🤖 Запуск обучения через LM Studio…")
        self.llm_stop_event.clear()
        self.llm_button.set_enabled(True, "⏹  Остановить обучение")

        def run():
            try:
                run_overnight_learning_session(self.core, max_iterations=500, max_duration_minutes=480,
                                               stop_event=self.llm_stop_event, log_callback=self.append_chat)
            except Exception as e:
                self.append_chat(f"❌ Ошибка в потоке обучения: {e}")
            finally:
                self._schedule_background_callback(self._on_llm_learning_finished)

        self.llm_thread = self._start_background_worker(run, name="echo-llm-teacher")

    def _finish_crystallization_ui(self):
        self.crystal_button.set_enabled(True, "💎 Кристаллизация")
        self.refresh_panel()

    def _finish_sleep_ui(self):
        self.sleep_button.set_enabled(True, "💤 Сон")
        self.refresh_panel()

    def _on_llm_learning_finished(self):
        self.llm_button.set_enabled(True, "🤖  Обучение от ИИ (LM Studio)")
        self.append_chat("✅ Обучение завершено.")
        self.refresh_panel()

    def _show_report(self, report):
        label, color, body = split_badge(report or "…")
        self._echo_msg(body, label, color)

    def purge_facts(self):
        if self._closing:
            return
        if not messagebox.askyesno("Стереть знания от ИИ?",
                                   "Будут удалены все факты, полученные от локальной LLM и кристаллизации,\n"
                                   "в том числе ВСЁ, что Эхо выучила в Классе у ИИ-учителя.\n"
                                   "То, чему Эхо научил ты, останется. Продолжить?",
                                   icon="warning", default="no", parent=self.root):
            return
        if not messagebox.askyesno("Точно стереть?", "Это необратимо (останется только снимок в data\\snapshots).\n"
                                   "Стереть знания от ИИ?", icon="warning", default="no", parent=self.root):
            return
        try:
            self.core.guard.snapshot_learned(reason="before_purge")
        except Exception:
            pass
        count = self.core.purge_llm_facts_gui()
        self.append_chat(f"🧹 Удалено фактов от LLM и кристаллизации: {count}." if count >= 0
                         else "❌ Ошибка при очистке.")
        self.refresh_panel()

    def _start_background_worker(self, target, name="echo-worker"):
        """Учитывает фоновые задачи, которые используют ядро или его SQLite."""
        if self._closing:
            return None

        def run():
            try:
                target()
            finally:
                with self._background_threads_lock:
                    self._background_threads.discard(threading.current_thread())

        worker = threading.Thread(target=run, name=name, daemon=True)
        with self._background_threads_lock:
            if self._closing:
                return None
            self._background_threads.add(worker)
            try:
                worker.start()
            except Exception:
                self._background_threads.discard(worker)
                raise
        return worker

    def _schedule_background_callback(self, callback, *args):
        """Учитывает UI-callback до его выполнения, чтобы не закрыть БД раньше него."""
        with self._background_threads_lock:
            if self._closing:
                return False
            self._pending_background_callbacks += 1

        def invoke():
            try:
                if not self._closing:
                    callback(*args)
            finally:
                with self._background_threads_lock:
                    self._pending_background_callbacks = max(
                        0, self._pending_background_callbacks - 1
                    )

        try:
            self.root.after(0, invoke)
            return True
        except Exception:
            with self._background_threads_lock:
                self._pending_background_callbacks = max(
                    0, self._pending_background_callbacks - 1
                )
            return False

    def _has_active_background_workers(self):
        with self._background_threads_lock:
            return any(worker.is_alive() for worker in self._background_threads)

    def on_close(self):
        """Не закрывает БД, пока принятые сообщения ещё обрабатываются."""
        with self._background_threads_lock:
            if self._closing:
                return
            self._closing = True
        self.send_btn.set_enabled(False)
        try:
            if self.llm_thread and self.llm_thread.is_alive():
                self.llm_stop_event.set()
            class_window = getattr(self, "_class_win", None)
            if class_window and class_window.thread and class_window.thread.is_alive():
                class_window.session.stop_event.set()
        except Exception:
            pass
        self._finish_close_when_idle()

    def _finish_close_when_idle(self):
        # Оставляем Tk event loop активным: worker должен успеть передать
        # каждый ответ в окно, а EchoCore — завершить все ходы до закрытия БД.
        with self._dialogue_queue_lock:
            active = (
                self._dialogue_worker_active
                or not self._dialogue_queue.empty()
                or self._pending_response_callbacks > 0
                or self._has_active_background_workers()
                or self._pending_background_callbacks > 0
            )
        if active:
            self.root.after(100, self._finish_close_when_idle)
            return
        try:
            self.core.shutdown()
        finally:
            self.root.destroy()

    # ─── Буфер обмена (работает и в русской раскладке) ───────────
    def _setup_clipboard(self, widget, allow_paste=True):
        def gen(event_name, allowed=True):
            def handler(event=None):
                if allowed:
                    try:
                        if event_name == "<<Paste>>" and widget is self.entry:
                            self._placeholder(False)
                        widget.event_generate(event_name)
                    except tk.TclError:
                        pass
                return "break"
            return handler

        keys = {
            "<<Copy>>": ("c", "C", "Cyrillic_es", "Cyrillic_ES", True),
            "<<Paste>>": ("v", "V", "Cyrillic_em", "Cyrillic_EM", allow_paste),
            "<<Cut>>": ("x", "X", "Cyrillic_che", "Cyrillic_CHE", allow_paste),
            "<<SelectAll>>": ("a", "A", "Cyrillic_ef", "Cyrillic_EF", True),
        }
        for event_name, (*letters, allowed) in keys.items():
            for letter in letters:
                widget.bind(f"<Control-{letter}>", gen(event_name, allowed))
        widget.bind("<Control-Insert>", gen("<<Copy>>"))
        if allow_paste:
            widget.bind("<Shift-Insert>", gen("<<Paste>>"))
            widget.bind("<Shift-Delete>", gen("<<Cut>>"))

    def _setup_context_menu(self, widget, allow_paste=True):
        menu = tk.Menu(widget, tearoff=0, bg=C["card"], fg=C["text"], activebackground=C["accent_dim"],
                       activeforeground=C["text"], bd=0)
        menu.add_command(label="Копировать", command=lambda: widget.event_generate("<<Copy>>"))
        if allow_paste:
            menu.add_command(label="Вырезать", command=lambda: widget.event_generate("<<Cut>>"))
            menu.add_command(label="Вставить", command=lambda: (self._placeholder(False),
                                                                 widget.event_generate("<<Paste>>")))
        menu.add_command(label="Выделить всё", command=lambda: widget.event_generate("<<SelectAll>>"))

        def popup(event):
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        widget.bind("<Button-3>", popup)


    def open_class(self):
        if self._closing:
            return
        if getattr(self, "_class_win", None) and self._class_win.win.winfo_exists():
            self._class_win.win.lift()
            return
        self._class_win = ClassWindow(self)


class ClassWindow:
    """Класс: диалог Эхо с ИИ-учителем из LM Studio, как у Странника — видно каждый шаг."""

    WHO = {"Учитель": ("teacher", C["violet"]), "Эхо": ("echo", C["ok"]), "Система": ("sys", C["faint"])}

    def __init__(self, app):
        from echo_core.teacher_session import TeacherSession
        self.app, self.core, self.f = app, app.core, app.f
        self.win = tk.Toplevel(app.root)
        self.win.title("Эхо — Класс")
        self.win.geometry("1100x720")
        self.win.configure(bg=C["bg"])
        self.session = TeacherSession(self.core, on_turn=self._on_turn_threadsafe,
                                      on_status=lambda st: self._schedule_window_callback(self._show_status, st),
                                      on_stream=lambda ph, th, tx: self._schedule_window_callback(self._on_stream, ph, th, tx))
        self.thread = None

        top = tk.Frame(self.win, bg=C["panel"], height=58)
        top.pack(fill=tk.X)
        top.pack_propagate(False)
        tk.Label(top, text="🎓 Класс", fg=C["text"], bg=C["panel"], font=self.f["title"]).pack(side=tk.LEFT, padx=16)
        self.teacher_lbl = tk.Label(top, text="учитель: проверяю…", fg=C["muted"], bg=C["panel"], font=self.f["small"])
        self.teacher_lbl.pack(side=tk.LEFT, padx=8)
        self.stop_btn = FlatButton(top, "■ Стоп", self.stop, bg=C["card"], font=self.f["small"])
        self.stop_btn.pack(side=tk.RIGHT, padx=(4, 16))
        self.start_btn = FlatButton(top, "▶ Начать урок", self.start, bg=C["accent"], hover="#94afff",
                                    fg="#0e1116", font=self.f["bold"])
        self.start_btn.pack(side=tk.RIGHT, padx=4)
        self.lessons = tk.Spinbox(top, from_=1, to=50, width=3, font=self.f["body"], bg=C["card"], fg=C["text"],
                                  buttonbackground=C["card"], bd=0, justify=tk.CENTER)
        self.lessons.delete(0, tk.END)
        self.lessons.insert(0, "3")
        self.lessons.pack(side=tk.RIGHT, padx=4)
        tk.Label(top, text="уроков:", fg=C["muted"], bg=C["panel"], font=self.f["small"]).pack(side=tk.RIGHT)
        self.topic = tk.Entry(top, width=22, font=self.f["body"], bg=C["card"], fg=C["text"], bd=0,
                              insertbackground=C["text"])
        self.topic.pack(side=tk.RIGHT, padx=(4, 12), ipady=4)
        tk.Label(top, text="тема (пусто — выберет Эхо):", fg=C["muted"], bg=C["panel"],
                 font=self.f["small"]).pack(side=tk.RIGHT)
        tk.Frame(self.win, bg=C["border"], height=1).pack(fill=tk.X)

        body = tk.Frame(self.win, bg=C["bg"])
        body.pack(fill=tk.BOTH, expand=True)
        side = tk.Frame(body, bg=C["panel"], width=280)
        side.pack(side=tk.RIGHT, fill=tk.Y)
        side.pack_propagate(False)
        self.stat_lbls = {}
        tk.Label(side, text="УРОК", fg=C["faint"], bg=C["panel"], font=self.f["badge"], anchor="w").pack(fill=tk.X, padx=18, pady=(16, 6))
        for key, label in (("topic", "тема"), ("stage", "этап"), ("lessons", "уроков"), ("facts", "фактов выучено"),
                           ("passed", "тем сдано"), ("failed", "на повтор")):
            row = tk.Frame(side, bg=C["panel"])
            row.pack(fill=tk.X, padx=18, pady=2)
            tk.Label(row, text=label, fg=C["muted"], bg=C["panel"], font=self.f["small"]).pack(side=tk.LEFT)
            v = tk.Label(row, text="—", fg=C["text"], bg=C["panel"], font=self.f["bold"])
            v.pack(side=tk.RIGHT)
            self.stat_lbls[key] = v
        tk.Label(side, text="ТЕМЫ", fg=C["faint"], bg=C["panel"], font=self.f["badge"], anchor="w").pack(fill=tk.X, padx=18, pady=(18, 6))
        self.topics = tk.Text(side, bg=C["panel"], fg=C["text"], bd=0, highlightthickness=0, font=self.f["small"],
                              padx=18, cursor="arrow")
        self.topics.pack(fill=tk.BOTH, expand=True)
        self.topics.tag_configure("ok", foreground=C["ok"])
        self.topics.tag_configure("rep", foreground=C["warn"])

        wrap = tk.Frame(body, bg=C["bg"])
        wrap.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(16, 8), pady=12)
        sb = tk.Scrollbar(wrap, bd=0, width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log = tk.Text(wrap, wrap=tk.WORD, bg=C["bg"], fg=C["text"], bd=0, highlightthickness=0,
                           font=self.f["body"], yscrollcommand=sb.set, cursor="arrow", padx=6)
        self.log.pack(fill=tk.BOTH, expand=True)
        sb.config(command=self.log.yview)
        for who, (tag, color) in self.WHO.items():
            self.log.tag_configure(f"name_{tag}", foreground=color, font=self.f["badge"], spacing1=10)
        self.log.tag_configure("teacher", background="#1f1a2e", lmargin1=12, lmargin2=12, rmargin=80, spacing1=4, spacing3=6)
        self.log.tag_configure("echo", background=C["echo"], lmargin1=60, lmargin2=60, rmargin=12, spacing1=4, spacing3=6)
        self.log.tag_configure("sys", foreground=C["faint"], font=self.f["small"], justify=tk.CENTER, spacing1=6, spacing3=4)
        self.log.tag_configure("live", foreground=C["muted"], background="#1a1726", lmargin1=12, lmargin2=12,
                               rmargin=80, spacing1=6, spacing3=6, font=(app.ui, 10, "italic"))
        self.log.tag_configure("good", foreground=C["ok"], font=self.f["small"], justify=tk.CENTER)
        self.log.tag_configure("bad", foreground=C["bad"], font=self.f["small"], justify=tk.CENTER)
        self.log.bind("<Key>", lambda e: None if (e.state & 0x4) else "break")
        app._setup_clipboard(self.log, allow_paste=False)

        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._refresh_topics()
        self._sys("Эхо задаёт вопросы, учитель (модель в LM Studio) отвечает короткими фактами, "
                  "потом экзамен. Всё выученное помечено «от ИИ» и попадает в память Эхо.")
        self.app._start_background_worker(self._probe, name="echo-class-probe")

    def _schedule_window_callback(self, callback, *args):
        if self.app._closing:
            return
        try:
            if self.win.winfo_exists():
                self.win.after(0, callback, *args)
        except tk.TclError:
            pass

    def _probe(self):
        ok, info = self.session.check_teacher()
        self._schedule_window_callback(self._set_teacher_status, ok, info)

    def _set_teacher_status(self, ok, info):
        if self.win.winfo_exists():
            self.teacher_lbl.config(
                text=f"учитель: {info}" if ok else info,
                fg=C["ok"] if ok else C["bad"],
            )

    def _sys(self, text):
        self.log.insert(tk.END, text + "\n", "sys")
        self.log.see(tk.END)

    def _on_turn_threadsafe(self, who, text):
        self._schedule_window_callback(self._on_turn, who, text)

    def _on_turn(self, who, text):
        if not self.win.winfo_exists():
            return
        if who == "Система":
            tag = "good" if text.startswith("✓") else "bad" if text.startswith("✗") else "sys"
            self.log.insert(tk.END, text + "\n", tag)
        else:
            tag, _ = self.WHO.get(who, ("sys", C["muted"]))
            indent = "" if tag == "teacher" else " " * 0
            self.log.insert(tk.END, f"{who.upper()} · {datetime.now():%H:%M:%S}\n", f"name_{tag}")
            self.log.insert(tk.END, f"{indent}{text.strip()}\n", tag)
        self.log.see(tk.END)

    def _on_stream(self, phase, think, text):
        """Живая строка: что учитель делает прямо сейчас (думает / пишет) и текст по мере генерации."""
        if not self.win.winfo_exists():
            return
        ranges = self.log.tag_ranges("live")
        if ranges:
            self.log.delete(ranges[0], ranges[-1])
        if phase == "готово":
            return
        head = (f"учитель думает… {think} токенов размышлений" if phase == "думает"
                else "учитель пишет…")
        body = f"{head}\n{text.strip()}" if text.strip() else head
        self.log.insert(tk.END, body + "\n", "live")
        self.log.see(tk.END)

    def _show_status(self, st):
        if not self.win.winfo_exists():
            return
        for k, v in st.items():
            if k in self.stat_lbls:
                self.stat_lbls[k].config(text=str(v) or "—")
        self._refresh_topics()

    def _refresh_topics(self):
        try:
            rows = self.core.db.fetchall("SELECT topic, best_score, status, lessons FROM teacher_topics "
                                         "ORDER BY updated DESC LIMIT 30")
        except Exception:
            rows = []
        self.topics.delete("1.0", tk.END)
        if not rows:
            self.topics.insert(tk.END, "Пока ни одной темы.")
        for topic, score, status, lessons in rows:
            mark, tag = ("✓", "ok") if status == "mastered" else ("↻", "rep")
            self.topics.insert(tk.END, f"{mark} {topic}  {round((score or 0) * 100)}% · уроков {lessons}\n", tag)

    def start(self):
        if self.app._closing or (self.thread and self.thread.is_alive()):
            return
        try:
            n = max(1, min(50, int(self.lessons.get())))
        except ValueError:
            n = 3
        self.session.stop_event.clear()
        self.app._in_lesson = True
        self.app._set_busy(True)
        self.start_btn.set_enabled(False, "… идёт урок")

        def run():
            try:
                self.session.run(lessons=n, wanted=self.topic.get().strip() or None)
            finally:
                self.app._schedule_background_callback(self._finished)

        self.thread = self.app._start_background_worker(run, name="echo-class-lesson")

    def _finished(self):
        self.app._in_lesson = False
        self.app._set_busy(False)
        self.app.refresh_panel()
        if self.win.winfo_exists():
            self.start_btn.set_enabled(True, "▶ Начать урок")

    def stop(self):
        self.session.stop_event.set()
        self._sys("⏹ Остановлю после текущего шага…")

    def close(self):
        self.stop()
        self.win.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except tk.TclError:
        pass
    app = AssistantGUI(root)
    root.mainloop()
