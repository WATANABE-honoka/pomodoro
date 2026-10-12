# -*- coding: utf-8 -*-
"""
ポモドーロ学習タイマー (Windows / Python 標準ライブラリのみ)
 - 勉強25分 / 休憩5分 x3 + 勉強25分 / 長い休憩20分 の繰り返し
 - 科目ごとに学習時間を記録、Googleカレンダー風に閲覧・編集
 - 日・週・月・年・累計の棒グラフ
拡張子 .pyw なので pythonw.exe で起動するとコマンドプロンプトは出ません。
"""
import os
import sys
import json
import time
import math
import uuid
import zlib
import threading
import calendar as pycal
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox, simpledialog, filedialog
from datetime import datetime, date, timedelta, time as dtime

try:
    import winsound
except ImportError:          # Windows 以外 (動作確認用)
    winsound = None

# ------------------------------------------------------------------ 設定
# テストしたいときは 60 を 1 にすると「1分 = 1秒」で動きます
SECONDS_PER_MINUTE = 60

PHASES = [("study", 25), ("break", 5)] * 3 + [("study", 25), ("long", 20)]
PHASE_NAME = {"study": "勉強", "break": "休憩", "long": "長い休憩"}
PHASE_COLOR = {"study": "#d9534f", "break": "#3c9d8f", "long": "#3d7ab5"}
MIN_RECORD_SECONDS = 10      # これより短い勉強は記録しない

FONT = "Yu Gothic UI"
ISO = "%Y-%m-%dT%H:%M:%S"
BG = "#f6f7f9"
GRID = "#dadce0"
BLUE = "#1a73e8"
PALETTE = ["#039be5", "#d50000", "#33b679", "#8e24aa", "#f4511e",
           "#0b8043", "#3f51b5", "#e67c73", "#616161", "#795548"]


# ------------------------------------------------------------------ 共通関数
def fmt_dur(sec):
    m = int(round(sec / 60.0))
    h, m = divmod(m, 60)
    if h and m:
        return f"{h}時間{m}分"
    if h:
        return f"{h}時間"
    return f"{m}分"


def wd_name(d):
    return "月火水木金土日"[d.weekday()]


def week_start(d):                       # 日曜始まり (Googleカレンダー日本語版と同じ)
    return d - timedelta(days=(d.weekday() + 1) % 7)


def clip_seconds(s, e, a, b):
    s2, e2 = max(s, a), min(e, b)
    return (e2 - s2).total_seconds() if e2 > s2 else 0.0


# ------------------------------------------------------------------ データ保存
class Store:
    def __init__(self):
        base = os.environ.get("APPDATA") or os.path.dirname(os.path.abspath(__file__))
        self.folder = os.path.join(base, "PomodoroStudy")
        os.makedirs(self.folder, exist_ok=True)
        self.path = os.path.join(self.folder, "pomodoro_data.json")
        self.data = {"subjects": [], "records": [], "colors": {}, "deleted": [],
                     "settings": {"mute": False, "auto_next": False, "last_subject": ""}}
        self.load()

    def load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            for k in self.data:
                if k in loaded:
                    self.data[k] = loaded[k]
        except Exception:
            try:
                os.replace(self.path, self.path + ".broken")
            except OSError:
                pass

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # --- 科目
    @property
    def subjects(self):
        return self.data["subjects"]

    def add_subject(self, name):
        if name and name not in self.subjects:
            self.subjects.append(name)
            self.save()

    def remove_subject(self, name):
        if name in self.subjects:
            self.subjects.remove(name)
            self.save()

    def color(self, name):
        colors = self.data["colors"]
        if name not in colors:
            colors[name] = PALETTE[len(colors) % len(PALETTE)]
            self.save()
        return colors[name]

    # --- 記録
    def add_record(self, subject, start, end):
        rec = {"id": uuid.uuid4().hex[:12], "subject": subject,
               "start": start.strftime(ISO), "end": end.strftime(ISO),
               "mod": datetime.now().strftime(ISO)}
        self.data["records"].append(rec)
        self.save()
        return rec

    def update_record(self, rid, subject, start, end):
        for r in self.data["records"]:
            if r["id"] == rid:
                r.update(subject=subject, start=start.strftime(ISO), end=end.strftime(ISO),
                         mod=datetime.now().strftime(ISO))
        self.save()

    def delete_record(self, rid):
        self.data["deleted"].append(rid)
        self.data["records"] = [r for r in self.data["records"] if r["id"] != rid]
        self.save()

    def merge(self, o):
        """他端末のデータを統合 (id一致は mod の新しい方、削除は伝播)"""
        d = self.data
        dele = set(d["deleted"]) | set(o.get("deleted", []))
        d["deleted"] = sorted(dele)
        m = {r["id"]: r for r in d["records"]}
        added = upd = 0
        for r in o.get("records", []):
            if not all(k in r for k in ("id", "start", "end", "subject")) or r["id"] in dele:
                continue
            x = m.get(r["id"])
            if x is None:
                m[r["id"]] = r
                added += 1
            elif r.get("mod", "") > x.get("mod", ""):
                m[r["id"]] = r
                upd += 1
        d["records"] = [r for r in m.values() if r["id"] not in dele]
        for sj in o.get("subjects", []):
            if sj not in d["subjects"]:
                d["subjects"].append(sj)
        for k, v in o.get("colors", {}).items():
            d["colors"].setdefault(k, v)
        self.save()
        return added, upd

    def overlapping(self, a, b):
        out = []
        for r in self.data["records"]:
            try:
                s = datetime.strptime(r["start"], ISO)
                e = datetime.strptime(r["end"], ISO)
            except (ValueError, KeyError):
                continue
            if s < b and e > a:
                out.append((r, s, e))
        out.sort(key=lambda t: (t[1], t[2]))
        return out


# ------------------------------------------------------------------ タイマー画面
class TimerTab(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=BG)
        self.app = app
        self.store = app.store
        self.idx = 0
        self.running = False
        self.deadline = 0.0
        self.remaining = self.phase_seconds(0)
        self.seg_start = None
        self.seg_subject = None
        self.popup = None
        self._last_idx = None
        self.build()
        self.tick()

    @staticmethod
    def phase_seconds(i):
        return PHASES[i][1] * SECONDS_PER_MINUTE

    # ---------- UI
    def build(self):
        st = self.store
        top = tk.Frame(self, bg=BG)
        top.pack(pady=(24, 6))
        tk.Label(top, text="科目", bg=BG, font=(FONT, 12)).pack(side="left", padx=(0, 8))
        self.subject_var = tk.StringVar(value=st.data["settings"].get("last_subject", ""))
        self.combo = ttk.Combobox(top, textvariable=self.subject_var, values=st.subjects,
                                  state="readonly", width=22, font=(FONT, 12))
        self.combo.pack(side="left")
        self.combo.bind("<<ComboboxSelected>>", self.on_subject_selected)
        self.btn_add = ttk.Button(top, text="追加", width=6, takefocus=0, command=self.add_subject)
        self.btn_add.pack(side="left", padx=(8, 2))
        self.btn_del = ttk.Button(top, text="削除", width=6, takefocus=0, command=self.del_subject)
        self.btn_del.pack(side="left")

        self.banner = tk.Label(self, text="勉強", font=(FONT, 16, "bold"), fg="white",
                               width=14, pady=6)
        self.banner.pack(pady=(22, 0))
        self.time_label = tk.Label(self, text="25:00", font=(FONT, 84, "bold"), bg=BG)
        self.time_label.pack(pady=(4, 0))
        self.progress = ttk.Progressbar(self, length=460, maximum=1000)
        self.progress.pack(pady=(0, 10))
        self.next_label = tk.Label(self, text="", bg=BG, fg="#5f6368", font=(FONT, 11))
        self.next_label.pack()

        self.steps = tk.Canvas(self, width=8 * 44 + 7 * 6 + 4, height=34, bg=BG, highlightthickness=0)
        self.steps.pack(pady=10)

        row = tk.Frame(self, bg=BG)
        row.pack(pady=8)
        self.btn_main = tk.Button(row, text="開始 (Space)", width=16, font=(FONT, 14, "bold"),
                                  bg=BLUE, fg="white", activebackground="#1558b8",
                                  activeforeground="white", relief="flat", pady=6,
                                  takefocus=0, command=self.toggle)
        self.btn_main.pack(side="left", padx=6)
        tk.Button(row, text="スキップ", width=9, font=(FONT, 11), takefocus=0,
                  command=self.skip).pack(side="left", padx=6)
        tk.Button(row, text="リセット", width=9, font=(FONT, 11), takefocus=0,
                  command=self.reset).pack(side="left", padx=6)

        opt = tk.Frame(self, bg=BG)
        opt.pack(pady=8)
        self.mute_var = tk.BooleanVar(value=st.data["settings"].get("mute", False))
        self.auto_var = tk.BooleanVar(value=st.data["settings"].get("auto_next", False))
        tk.Checkbutton(opt, text="消音モード (音を鳴らさない)", variable=self.mute_var, bg=BG,
                       font=(FONT, 11), takefocus=0, command=self.save_settings).pack(side="left", padx=10)
        tk.Checkbutton(opt, text="次のタイマーを自動で開始", variable=self.auto_var, bg=BG,
                       font=(FONT, 11), takefocus=0, command=self.save_settings).pack(side="left", padx=10)

        self.today_label = tk.Label(self, text="", bg=BG, font=(FONT, 12, "bold"), fg="#202124")
        self.today_label.pack(pady=(14, 0))
        tk.Label(self, text="スペースキーでも 開始 / 一時停止 できます", bg=BG, fg="#80868b",
                 font=(FONT, 10)).pack(pady=(4, 0))
        self.update_today()

    def save_settings(self):
        s = self.store.data["settings"]
        s["mute"] = self.mute_var.get()
        s["auto_next"] = self.auto_var.get()
        self.store.save()
        self.app.root.focus_set()

    def on_subject_selected(self, _e=None):
        self.store.data["settings"]["last_subject"] = self.subject_var.get()
        self.store.save()
        self.app.root.focus_set()

    def add_subject(self):
        name = simpledialog.askstring("科目を追加", "科目名を入力してください:", parent=self.app.root)
        self.app.root.focus_set()
        if not name or not name.strip():
            return
        name = name.strip()
        self.store.add_subject(name)
        self.combo["values"] = self.store.subjects
        self.subject_var.set(name)
        self.on_subject_selected()

    def del_subject(self):
        name = self.subject_var.get()
        if not name:
            return
        if messagebox.askyesno("科目を削除", f"「{name}」を科目リストから削除しますか?\n"
                               "(過去の記録は残ります)", parent=self.app.root):
            self.store.remove_subject(name)
            self.combo["values"] = self.store.subjects
            self.subject_var.set(self.store.subjects[0] if self.store.subjects else "")
            self.on_subject_selected()
        self.app.root.focus_set()

    # ---------- 操作
    def toggle(self):
        if self.running:
            self.pause()
        else:
            self.start()
        self.app.root.focus_set()

    def start(self):
        if self.running:
            return
        kind = PHASES[self.idx][0]
        if kind == "study":
            subj = self.subject_var.get().strip()
            if not subj:
                messagebox.showinfo("科目を選択", "勉強を始める前に科目を選択(または追加)してください。",
                                    parent=self.app.root)
                return
            self.seg_start = datetime.now()
            self.seg_subject = subj
        self.deadline = time.monotonic() + self.remaining
        self.running = True
        self.set_controls()

    def pause(self):
        if not self.running:
            return
        self.remaining = max(0.0, self.deadline - time.monotonic())
        self.running = False
        self.close_segment()
        self.set_controls()

    def close_segment(self):
        if self.seg_start is not None:
            end = datetime.now()
            if (end - self.seg_start).total_seconds() >= MIN_RECORD_SECONDS:
                self.store.add_record(self.seg_subject, self.seg_start, end)
                self.app.refresh_views()
            self.seg_start = None

    def goto_phase(self, i):
        self.idx = i % len(PHASES)
        self.remaining = self.phase_seconds(self.idx)

    def skip(self):
        if self.running:
            self.running = False
        self.close_segment()
        self.goto_phase(self.idx + 1)
        self.set_controls()
        self.app.root.focus_set()

    def reset(self):
        if self.running or self.idx != 0 or self.remaining < self.phase_seconds(0):
            if not messagebox.askyesno("リセット", "最初の勉強(1/8)に戻しますか?", parent=self.app.root):
                self.app.root.focus_set()
                return
        self.running = False
        self.close_segment()
        self.goto_phase(0)
        self.set_controls()
        self.app.root.focus_set()

    def set_controls(self):
        state = "disabled" if self.running else "readonly"
        self.combo.configure(state=state)
        s2 = "disabled" if self.running else "normal"
        self.btn_add.configure(state=s2)
        self.btn_del.configure(state=s2)
        self.update_display()

    # ---------- 周期処理
    def tick(self):
        if self.running:
            rem = self.deadline - time.monotonic()
            if rem <= 0:
                self.finish_phase()
            else:
                self.remaining = rem
        self.update_display()
        self.after(200, self.tick)

    def finish_phase(self):
        finished = self.idx
        kind = PHASES[finished][0]
        self.running = False
        self.close_segment()
        self.goto_phase(finished + 1)
        self.set_controls()
        self.notify(kind, finished == len(PHASES) - 1)
        if self.auto_var.get():
            self.start()

    # ---------- 通知
    def notify(self, finished_kind, set_done):
        if finished_kind == "study":
            nk, nm = PHASES[self.idx]
            title = "勉強おつかれさま!"
            msg = f"{PHASE_NAME[nk]}の時間です ({nm}分)。"
        elif finished_kind == "break":
            title = "休憩おわり"
            msg = "次の勉強を始めましょう (25分)。"
        else:
            title = "1セット完了!"
            msg = "長い休憩が終わりました。次のセットを始めましょう。"
        if not self.mute_var.get():
            threading.Thread(target=self.play_sound, daemon=True).start()
        self.show_popup(title, msg)

    @staticmethod
    def play_sound():
        if winsound is None:
            return
        try:
            for f, d in ((784, 180), (988, 180), (1175, 400)):
                winsound.Beep(f, d)
        except Exception:
            try:
                winsound.MessageBeep()
            except Exception:
                pass

    def show_popup(self, title, msg):
        try:
            if self.popup is not None and self.popup.winfo_exists():
                self.popup.destroy()
        except tk.TclError:
            pass
        w = tk.Toplevel(self.app.root)
        self.popup = w
        w.title(title)
        w.configure(bg="white")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        tk.Label(w, text=title, font=(FONT, 18, "bold"), bg="white", fg=BLUE).pack(padx=40, pady=(24, 6))
        tk.Label(w, text=msg, font=(FONT, 12), bg="white").pack(padx=40, pady=(0, 16))
        row = tk.Frame(w, bg="white")
        row.pack(pady=(0, 20))
        if not self.running:
            def go():
                w.destroy()
                self.start()
            b = tk.Button(row, text="次を開始", width=12, font=(FONT, 11, "bold"), bg=BLUE,
                          fg="white", relief="flat", command=go)
            b.pack(side="left", padx=6)
            b.focus_set()
        tk.Button(row, text="閉じる", width=10, font=(FONT, 11), command=w.destroy).pack(side="left", padx=6)
        w.update_idletasks()
        x = (w.winfo_screenwidth() - w.winfo_width()) // 2
        y = (w.winfo_screenheight() - w.winfo_height()) // 3
        w.geometry(f"+{x}+{y}")
        w.lift()
        try:
            w.focus_force()
        except tk.TclError:
            pass

    # ---------- 表示更新
    def update_display(self):
        kind, mins = PHASES[self.idx]
        total = self.phase_seconds(self.idx)
        rem = self.remaining if not self.running else max(0.0, self.deadline - time.monotonic())
        shown = int(math.ceil(rem))
        mm, ss = divmod(shown, 60)
        color = PHASE_COLOR[kind]
        self.time_label.configure(text=f"{mm:02d}:{ss:02d}", fg=color)
        self.banner.configure(text=f"{PHASE_NAME[kind]}  ({self.idx + 1}/{len(PHASES)})", bg=color)
        self.progress["value"] = (1 - rem / total) * 1000 if total else 0
        nk, nm = PHASES[(self.idx + 1) % len(PHASES)]
        self.next_label.configure(text=f"次: {PHASE_NAME[nk]} {nm}分")
        if self.running:
            text = "一時停止 (Space)"
        else:
            text = "再開 (Space)" if rem < total - 0.5 else "開始 (Space)"
        self.btn_main.configure(text=text)
        self.app.root.title(f"{mm:02d}:{ss:02d} {PHASE_NAME[kind]} - ポモドーロ学習タイマー")
        if self._last_idx != self.idx:
            self._last_idx = self.idx
            self.draw_steps()

    def draw_steps(self):
        c = self.steps
        c.delete("all")
        bw, gap = 44, 6
        for i, (k, m) in enumerate(PHASES):
            x0 = 2 + i * (bw + gap)
            if i == self.idx:
                fill, fg = PHASE_COLOR[k], "white"
            elif i < self.idx:
                fill, fg = "#b0bec5", "white"
            else:
                fill, fg = "#e8eaed", PHASE_COLOR[k]
            c.create_rectangle(x0, 3, x0 + bw, 31, fill=fill, outline="")
            c.create_text(x0 + bw / 2, 17, text=f"{m}分", fill=fg, font=(FONT, 10, "bold"))

    def update_today(self):
        a = datetime.combine(date.today(), dtime.min)
        b = a + timedelta(days=1)
        sec = sum(clip_seconds(s, e, a, b) for _r, s, e in self.store.overlapping(a, b))
        self.today_label.configure(text=f"今日の勉強時間: {fmt_dur(sec)}")


# ------------------------------------------------------------------ 記録の追加・編集ダイアログ
class RecordDialog(tk.Toplevel):
    def __init__(self, app, rec=None, start=None, end=None):
        super().__init__(app.root)
        self.app = app
        self.rec = rec
        self.title("記録を編集" if rec else "記録を追加")
        self.transient(app.root)
        self.resizable(False, False)
        self.configure(padx=20, pady=16)
        if rec:
            start = datetime.strptime(rec["start"], ISO)
            end = datetime.strptime(rec["end"], ISO)

        tk.Label(self, text="科目", font=(FONT, 10)).grid(row=0, column=0, sticky="e", pady=6)
        self.subject = tk.StringVar(value=rec["subject"] if rec else app.timer.subject_var.get())
        names = list(app.store.subjects)
        if rec and rec["subject"] not in names:
            names.append(rec["subject"])
        ttk.Combobox(self, textvariable=self.subject, values=names, width=22).grid(
            row=0, column=1, columnspan=2, sticky="w", padx=8)

        self.v = {}
        for r, (label, dt, key) in enumerate((("開始", start, "s"), ("終了", end, "e")), start=1):
            tk.Label(self, text=label, font=(FONT, 10)).grid(row=r, column=0, sticky="e", pady=6)
            dv = tk.StringVar(value=dt.strftime("%Y-%m-%d"))
            tv = tk.StringVar(value=dt.strftime("%H:%M"))
            self.v[key] = (dv, tv)
            ttk.Entry(self, textvariable=dv, width=12).grid(row=r, column=1, padx=8)
            ttk.Entry(self, textvariable=tv, width=7).grid(row=r, column=2, padx=(0, 4))
        tk.Label(self, text="日付: 2026-10-10 / 時刻: 09:30 の形式", fg="#80868b",
                 font=(FONT, 9)).grid(row=3, column=0, columnspan=3, pady=(0, 8))

        bar = tk.Frame(self)
        bar.grid(row=4, column=0, columnspan=3, pady=(6, 0))
        ttk.Button(bar, text="保存", command=self.save).pack(side="left", padx=4)
        if rec:
            ttk.Button(bar, text="削除", command=self.delete).pack(side="left", padx=4)
        ttk.Button(bar, text="キャンセル", command=self.destroy).pack(side="left", padx=4)
        self.bind("<Return>", lambda e: self.save())
        self.bind("<Escape>", lambda e: self.destroy())
        self.update_idletasks()
        x = app.root.winfo_rootx() + (app.root.winfo_width() - self.winfo_width()) // 2
        y = app.root.winfo_rooty() + 120
        self.geometry(f"+{x}+{y}")
        self.grab_set()

    def parse(self, key):
        d, t = self.v[key]
        return datetime.strptime(d.get().strip() + " " + t.get().strip(), "%Y-%m-%d %H:%M")

    def save(self):
        subj = self.subject.get().strip()
        if not subj:
            messagebox.showwarning("入力エラー", "科目を入力してください。", parent=self)
            return
        try:
            s, e = self.parse("s"), self.parse("e")
        except ValueError:
            messagebox.showwarning("入力エラー", "日付・時刻の形式が正しくありません。", parent=self)
            return
        if e <= s:
            messagebox.showwarning("入力エラー", "終了は開始より後にしてください。", parent=self)
            return
        st = self.app.store
        if subj not in st.subjects:
            st.add_subject(subj)
            self.app.timer.combo["values"] = st.subjects
        if self.rec:
            st.update_record(self.rec["id"], subj, s, e)
        else:
            st.add_record(subj, s, e)
        self.destroy()
        self.app.refresh_views()

    def delete(self):
        if messagebox.askyesno("削除", "この記録を削除しますか?", parent=self):
            self.app.store.delete_record(self.rec["id"])
            self.destroy()
            self.app.refresh_views()


# ------------------------------------------------------------------ カレンダー画面
class CalendarTab(tk.Frame):
    GUTTER = 56
    HOUR_H = 48
    HEAD_H = 56

    def __init__(self, master, app):
        super().__init__(master, bg="white")
        self.app = app
        self.store = app.store
        self.mode = "week"
        self.cur = date.today()
        self.need_scroll = True
        self.geo = {}
        self.cells = []

        bar = tk.Frame(self, bg="white")
        bar.pack(fill="x", padx=10, pady=8)
        ttk.Button(bar, text="今日", takefocus=0, command=self.goto_today).pack(side="left")
        ttk.Button(bar, text="‹", width=3, takefocus=0, command=lambda: self.navigate(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="›", width=3, takefocus=0, command=lambda: self.navigate(1)).pack(side="left")
        self.title_label = tk.Label(bar, text="", bg="white", font=(FONT, 16))
        self.title_label.pack(side="left", padx=16)
        ttk.Button(bar, text="＋ 記録を追加", takefocus=0, command=self.add_default).pack(side="right")
        self.mode_var = tk.StringVar(value=self.mode)
        for text, val in (("月", "month"), ("週", "week"), ("日", "day")):
            ttk.Radiobutton(bar, text=text, value=val, variable=self.mode_var, style="Toolbutton",
                            takefocus=0, width=4, command=self.set_mode).pack(side="right", padx=1)

        hrow = tk.Frame(self, bg="white")
        hrow.pack(fill="x")
        self.head = tk.Canvas(hrow, height=self.HEAD_H, bg="white", highlightthickness=0)
        self.head.pack(side="left", fill="x", expand=True)
        tk.Frame(hrow, width=17, bg="white").pack(side="right")
        body = tk.Frame(self, bg="white")
        body.pack(fill="both", expand=True)
        self.vsb = ttk.Scrollbar(body, orient="vertical")
        self.vsb.pack(side="right", fill="y")
        self.canvas = tk.Canvas(body, bg="white", highlightthickness=0, yscrollcommand=self.vsb.set,
                                yscrollincrement=24)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.configure(command=self.canvas.yview)

        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<Button-1>", self.on_click)
        self.head.bind("<Button-1>", self.on_head_click)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self.on_wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    # ---------- ナビゲーション
    def on_wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 2, "units")

    def set_mode(self):
        self.mode = self.mode_var.get()
        self.need_scroll = True
        self.redraw()

    def goto_today(self):
        self.cur = date.today()
        self.need_scroll = True
        self.redraw()

    def navigate(self, step):
        if self.mode == "day":
            self.cur += timedelta(days=step)
        elif self.mode == "week":
            self.cur += timedelta(days=7 * step)
        else:
            y, m = self.cur.year, self.cur.month + step
            y += (m - 1) // 12
            m = (m - 1) % 12 + 1
            self.cur = date(y, m, 1)
        self.redraw()

    def days_in_view(self):
        if self.mode == "day":
            return [self.cur]
        ws = week_start(self.cur)
        return [ws + timedelta(days=i) for i in range(7)]

    def title_text(self):
        d = self.cur
        if self.mode == "day":
            return f"{d.year}年{d.month}月{d.day}日({wd_name(d)})"
        if self.mode == "week":
            days = self.days_in_view()
            a, b = days[0], days[-1]
            if a.month == b.month:
                return f"{a.year}年{a.month}月"
            if a.year == b.year:
                return f"{a.year}年{a.month}月～{b.month}月"
            return f"{a.year}年{a.month}月～{b.year}年{b.month}月"
        return f"{d.year}年{d.month}月"

    # ---------- 描画
    def redraw(self):
        c, h = self.canvas, self.head
        w = c.winfo_width()
        if w < 100:
            return
        c.delete("all")
        h.delete("all")
        self.title_label.configure(text=self.title_text())
        if self.mode == "month":
            self.draw_month(w)
        else:
            self.draw_grid(w)

    def draw_grid(self, w):
        c, hd = self.canvas, self.head
        days = self.days_in_view()
        n = len(days)
        G, H = self.GUTTER, self.HOUR_H
        colw = (w - G) / n
        total_h = 24 * H + 10
        c.configure(scrollregion=(0, 0, w, total_h))
        self.geo = {"colw": colw, "days": days}
        today = date.today()

        # ヘッダー (曜日・日付)
        for i, d in enumerate(days):
            x0 = G + i * colw
            xc = x0 + colw / 2
            is_t = d == today
            hd.create_text(xc, 14, text=wd_name(d), fill=BLUE if is_t else "#70757a", font=(FONT, 9))
            if is_t:
                hd.create_oval(xc - 16, 24, xc + 16, 54, fill=BLUE, outline="")
            hd.create_text(xc, 39, text=str(d.day), fill="white" if is_t else "#3c4043", font=(FONT, 14))
            hd.create_line(x0, 4, x0, self.HEAD_H, fill=GRID)
        hd.create_line(0, self.HEAD_H - 1, w, self.HEAD_H - 1, fill=GRID)

        # 今日の列の背景
        for i, d in enumerate(days):
            if d == today:
                c.create_rectangle(G + i * colw, 0, G + (i + 1) * colw, 24 * H, fill="#f3f8ff", outline="")
        # 罫線・時刻
        for hour in range(25):
            y = hour * H
            c.create_line(G - 6, y, w, y, fill=GRID)
            if 0 < hour < 24:
                c.create_text(G - 10, y, text=f"{hour}:00", anchor="e", fill="#70757a", font=(FONT, 8))
        for i in range(n + 1):
            x = G + i * colw
            c.create_line(x, 0, x, 24 * H, fill=GRID)

        # イベント
        for i, d in enumerate(days):
            a = datetime.combine(d, dtime.min)
            b = a + timedelta(days=1)
            segs = []
            for rec, s, e in self.store.overlapping(a, b):
                segs.append((rec, max(s, a), min(e, b), s, e))
            self.draw_day_events(segs, a, G + i * colw, colw)

        # 現在時刻
        if today in days:
            i = days.index(today)
            now = datetime.now()
            y = (now.hour * 60 + now.minute) / 60 * H
            x0 = G + i * colw
            c.create_line(x0, y, x0 + colw, y, fill="#ea4335", width=2)
            c.create_oval(x0 - 5, y - 5, x0 + 5, y + 5, fill="#ea4335", outline="")

        if self.need_scroll:
            self.need_scroll = False
            hour = max(0, datetime.now().hour - 1) if today in days else 7
            c.yview_moveto(min(hour * H, total_h) / total_h)

    def draw_day_events(self, segs, day_start, x0, colw):
        if not segs:
            return
        c, H = self.canvas, self.HOUR_H
        segs.sort(key=lambda t: (t[1], t[2]))
        clusters, cur, cur_end = [], [], None
        for sg in segs:
            if cur and sg[1] >= cur_end:
                clusters.append(cur)
                cur, cur_end = [], None
            cur.append(sg)
            cur_end = sg[2] if cur_end is None else max(cur_end, sg[2])
        if cur:
            clusters.append(cur)
        for cl in clusters:
            lanes, placed = [], []
            for sg in cl:
                for li, le in enumerate(lanes):
                    if sg[1] >= le:
                        lanes[li] = sg[2]
                        placed.append((sg, li))
                        break
                else:
                    lanes.append(sg[2])
                    placed.append((sg, len(lanes) - 1))
            nl = len(lanes)
            lw = (colw - 6) / nl
            for (rec, s2, e2, s, e), li in placed:
                y0 = (s2 - day_start).total_seconds() / 3600 * H
                y1 = (e2 - day_start).total_seconds() / 3600 * H
                y1 = max(y1, y0 + 16)
                xa = x0 + 2 + li * lw
                xb = xa + lw - 2
                tag = "rec:" + rec["id"]
                col = self.store.color(rec["subject"])
                c.create_rectangle(xa, y0, xb, y1, fill=col, outline="white", tags=(tag,))
                if y1 - y0 >= 34:
                    txt = f"{rec['subject']}\n{s:%H:%M}–{e:%H:%M}"
                else:
                    txt = f"{rec['subject']} {s:%H:%M}"
                c.create_text(xa + 4, y0 + 2, anchor="nw", text=txt, fill="white",
                              width=max(20, lw - 10), font=(FONT, 9), tags=(tag,))

    def draw_month(self, w):
        c, hd = self.canvas, self.head
        d = self.cur
        first = date(d.year, d.month, 1)
        last = date(d.year, d.month, pycal.monthrange(d.year, d.month)[1])
        start = week_start(first)
        rows = (last - start).days // 7 + 1
        h = max(c.winfo_height(), 300)
        cw, ch = w / 7, h / rows
        c.configure(scrollregion=(0, 0, w, h))
        c.yview_moveto(0)
        self.cells = []
        for col in range(7):
            wd = "日月火水木金土"[col]
            hd.create_text(col * cw + cw / 2, self.HEAD_H - 16, text=wd, fill="#70757a", font=(FONT, 10))
        hd.create_line(0, self.HEAD_H - 1, w, self.HEAD_H - 1, fill=GRID)
        today = date.today()
        for r in range(rows):
            for col in range(7):
                day = start + timedelta(days=r * 7 + col)
                x0, y0 = col * cw, r * ch
                c.create_rectangle(x0, y0, x0 + cw, y0 + ch, outline=GRID, fill="white")
                self.cells.append((x0, y0, cw, ch, day))
                other = day.month != d.month
                label = f"{day.month}月{day.day}日" if day.day == 1 else str(day.day)
                if day == today:
                    c.create_oval(x0 + 4, y0 + 3, x0 + 28, y0 + 27, fill=BLUE, outline="")
                    c.create_text(x0 + 16, y0 + 15, text=label, fill="white", font=(FONT, 10))
                else:
                    c.create_text(x0 + 16, y0 + 15, text=label, fill="#9aa0a6" if other else "#3c4043",
                                  font=(FONT, 10))
                a = datetime.combine(day, dtime.min)
                b = a + timedelta(days=1)
                items = self.store.overlapping(a, b)
                avail = max(0, int((ch - 32) // 17))
                shown = items if len(items) <= avail else items[:max(0, avail - 1)]
                y = y0 + 30
                for rec, s, e in shown:
                    tag = "rec:" + rec["id"]
                    c.create_rectangle(x0 + 3, y, x0 + cw - 3, y + 15, fill=self.store.color(rec["subject"]),
                                       outline="", tags=(tag,))
                    c.create_text(x0 + 7, y + 7, anchor="w", text=f"{max(s, a):%H:%M} {rec['subject']}",
                                  fill="white", font=(FONT, 8), tags=(tag,))
                    y += 17
                if len(items) > len(shown):
                    c.create_text(x0 + 7, y + 7, anchor="w", text=f"他 {len(items) - len(shown)} 件",
                                  fill="#5f6368", font=(FONT, 8))

    # ---------- クリック
    def on_head_click(self, e):
        if self.mode != "week" or not self.geo:
            return
        col = int((e.x - self.GUTTER) // self.geo["colw"])
        if 0 <= col < len(self.geo["days"]):
            self.cur = self.geo["days"][col]
            self.mode = "day"
            self.mode_var.set("day")
            self.need_scroll = True
            self.redraw()

    def on_click(self, e):
        c = self.canvas
        cx, cy = c.canvasx(e.x), c.canvasy(e.y)
        for it in reversed(c.find_overlapping(cx, cy, cx, cy)):
            for t in c.gettags(it):
                if t.startswith("rec:"):
                    rid = t[4:]
                    for r in self.store.data["records"]:
                        if r["id"] == rid:
                            RecordDialog(self.app, rec=r)
                            return
        if self.mode == "month":
            for x0, y0, cw, ch, day in self.cells:
                if x0 <= cx < x0 + cw and y0 <= cy < y0 + ch:
                    if cy - y0 < 28:
                        self.cur = day
                        self.mode = "day"
                        self.mode_var.set("day")
                        self.need_scroll = True
                        self.redraw()
                    else:
                        s = datetime.combine(day, dtime(9, 0))
                        RecordDialog(self.app, start=s, end=s + timedelta(hours=1))
                    return
        elif self.geo:
            col = int((cx - self.GUTTER) // self.geo["colw"])
            days = self.geo["days"]
            if 0 <= col < len(days):
                minutes = int(cy / self.HOUR_H * 60) // 30 * 30
                s = datetime.combine(days[col], dtime.min) + timedelta(minutes=minutes)
                e2 = min(s + timedelta(hours=1), datetime.combine(days[col], dtime(23, 59)))
                RecordDialog(self.app, start=s, end=e2)

    def add_default(self):
        now = datetime.now().replace(second=0, microsecond=0)
        RecordDialog(self.app, start=now - timedelta(hours=1), end=now)


# ------------------------------------------------------------------ グラフ画面
class StatsTab(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg="white")
        self.app = app
        self.store = app.store
        self.mode = "day"
        self.cur = date.today()

        bar = tk.Frame(self, bg="white")
        bar.pack(fill="x", padx=10, pady=8)
        self.mode_var = tk.StringVar(value=self.mode)
        for text, val in (("日間", "day"), ("週間", "week"), ("月間", "month"), ("年間", "year"), ("累計", "all")):
            ttk.Radiobutton(bar, text=text, value=val, variable=self.mode_var, style="Toolbutton",
                            takefocus=0, width=6, command=self.set_mode).pack(side="left", padx=1)
        self.btn_prev = ttk.Button(bar, text="‹", width=3, takefocus=0, command=lambda: self.navigate(-1))
        self.btn_prev.pack(side="left", padx=(20, 0))
        self.btn_next = ttk.Button(bar, text="›", width=3, takefocus=0, command=lambda: self.navigate(1))
        self.btn_next.pack(side="left")
        self.btn_today = ttk.Button(bar, text="今日", takefocus=0, command=self.goto_today)
        self.btn_today.pack(side="left", padx=8)
        self.label = tk.Label(bar, text="", bg="white", font=(FONT, 14))
        self.label.pack(side="left", padx=10)

        self.canvas = tk.Canvas(self, bg="white", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.redraw())

    def set_mode(self):
        self.mode = self.mode_var.get()
        self.redraw()

    def goto_today(self):
        self.cur = date.today()
        self.redraw()

    def navigate(self, step):
        d = self.cur
        if self.mode == "day":
            self.cur = d + timedelta(days=step)
        elif self.mode == "week":
            self.cur = d + timedelta(days=7 * step)
        elif self.mode == "month":
            y, m = d.year, d.month + step
            y += (m - 1) // 12
            m = (m - 1) % 12 + 1
            self.cur = date(y, m, 1)
        elif self.mode == "year":
            self.cur = date(d.year + step, 1, 1)
        self.redraw()

    def period(self):
        d = self.cur
        if self.mode == "day":
            a = datetime.combine(d, dtime.min)
            return a, a + timedelta(days=1), f"{d.year}年{d.month}月{d.day}日({wd_name(d)})"
        if self.mode == "week":
            ws = week_start(d)
            a = datetime.combine(ws, dtime.min)
            we = ws + timedelta(days=6)
            return a, a + timedelta(days=7), f"{ws.year}/{ws.month}/{ws.day} ～ {we.year}/{we.month}/{we.day}"
        if self.mode == "month":
            a = datetime(d.year, d.month, 1)
            b = datetime(d.year + (d.month // 12), d.month % 12 + 1, 1)
            return a, b, f"{d.year}年{d.month}月"
        if self.mode == "year":
            return datetime(d.year, 1, 1), datetime(d.year + 1, 1, 1), f"{d.year}年"
        return datetime(1900, 1, 1), datetime(3000, 1, 1), "今までの累計"

    @staticmethod
    def nice_step(mx):
        cands = [m * 60 for m in (5, 10, 15, 30)] + [h * 3600 for h in (1, 2, 3, 6, 12, 24, 50, 100, 200, 500, 1000, 5000)]
        for s in cands:
            if mx / s <= 6:
                return s
        return cands[-1]

    def redraw(self):
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete("all")
        a, b, label = self.period()
        self.label.configure(text=label)
        st = "disabled" if self.mode == "all" else "normal"
        for btn in (self.btn_prev, self.btn_next, self.btn_today):
            btn.configure(state=st)

        totals = {}
        for rec, s, e in self.store.overlapping(a, b):
            sec = clip_seconds(s, e, a, b)
            totals[rec["subject"]] = totals.get(rec["subject"], 0.0) + sec
        items = sorted(((k, v) for k, v in totals.items() if v > 0), key=lambda kv: -kv[1])
        total = sum(v for _k, v in items)
        c.create_text(24, 22, anchor="w", text=f"合計  {fmt_dur(total)}", font=(FONT, 15, "bold"), fill="#202124")
        if not items:
            c.create_text(w / 2, h / 2, text="この期間の記録はありません", fill="#80868b", font=(FONT, 13))
            return

        L, R, T, B = 90, 30, 56, 80
        pw, ph = w - L - R, h - T - B
        if pw < 50 or ph < 50:
            return
        mx = max(v for _k, v in items)
        step = self.nice_step(mx)
        top = math.ceil(mx / step) * step
        for k in range(int(round(top / step)) + 1):
            y = T + ph - (k * step / top) * ph
            c.create_line(L, y, w - R, y, fill=GRID)
            c.create_text(L - 8, y, anchor="e", text=fmt_dur(k * step) if k else "0", fill="#70757a", font=(FONT, 9))
        n = len(items)
        slot = pw / n
        bw = min(90, slot * 0.6)
        for i, (name, sec) in enumerate(items):
            xc = L + slot * i + slot / 2
            y = T + ph - sec / top * ph
            c.create_rectangle(xc - bw / 2, y, xc + bw / 2, T + ph, fill=self.store.color(name), outline="")
            c.create_text(xc, y - 8, text=fmt_dur(sec), font=(FONT, 10, "bold"), fill="#3c4043")
            c.create_text(xc, T + ph + 10, anchor="n", text=name, width=max(40, slot - 10),
                          font=(FONT, 10), fill="#3c4043", justify="center")
        c.create_line(L, T + ph, w - R, T + ph, fill="#80868b")


# ------------------------------------------------------------------ アプリ本体
class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("ポモドーロ学習タイマー")
        self.root.geometry("1000x740")
        self.root.minsize(860, 640)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkFixedFont"):
            try:
                tkfont.nametofont(name).configure(family=FONT, size=10)
            except tk.TclError:
                pass
        self.store = Store()

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True)
        self.timer = TimerTab(self.nb, self)
        self.cal = CalendarTab(self.nb, self)
        self.stats = StatsTab(self.nb, self)
        self.nb.add(self.timer, text="  タイマー  ")
        self.nb.add(self.cal, text="  カレンダー  ")
        self.nb.add(self.stats, text="  グラフ  ")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self.refresh_views())

        menu = tk.Menu(self.root)
        dm = tk.Menu(menu, tearoff=0)
        dm.add_command(label="データをエクスポート...", command=self.export_data)
        dm.add_command(label="データをインポート(統合)...", command=self.import_data)
        menu.add_cascade(label="データ", menu=dm)
        self.root.config(menu=menu)
        self.root.bind_all("<space>", self.on_space)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.focus_set()

    def refresh_views(self):
        self.cal.redraw()
        self.stats.redraw()
        self.timer.update_today()

    def on_space(self, event):
        try:
            if event.widget.winfo_toplevel() is not self.root:
                return              # ダイアログ内ではスペースを通常入力に
            w = event.widget
            if isinstance(w, ttk.Combobox):
                if str(w.cget("state")) != "readonly":
                    return
            elif isinstance(w, (tk.Entry, ttk.Entry, tk.Text)):
                return
        except Exception:
            return
        self.timer.toggle()
        return "break"

    def export_data(self):
        p = filedialog.asksaveasfilename(parent=self.root, defaultextension=".json",
                                         initialfile="pomodoro_data.json", filetypes=[("JSON", "*.json")])
        if p:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(self.store.data, f, ensure_ascii=False, indent=1)
            messagebox.showinfo("エクスポート", "保存しました。", parent=self.root)

    def import_data(self):
        p = filedialog.askopenfilename(parent=self.root, filetypes=[("JSON", "*.json"), ("すべて", "*.*")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                added, upd = self.store.merge(json.load(f))
        except Exception as e:
            messagebox.showerror("インポート失敗", f"読み込めませんでした。\n{e}", parent=self.root)
            return
        self.timer.combo["values"] = self.store.subjects
        self.refresh_views()
        messagebox.showinfo("インポート完了", f"追加 {added} 件 / 更新 {upd} 件", parent=self.root)

    def on_close(self):
        try:
            self.timer.pause() if self.timer.running else self.timer.close_segment()
        finally:
            self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
