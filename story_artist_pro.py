import asyncio
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime
from tkinter import filedialog, messagebox
import customtkinter as ctk
import edge_tts
import pygame

from core.studio_pro_engine import (
    DEFAULT_PROFILES,
    EXPRESSIONS,
    PAUSE_RE,
    SLOTS,
    SLOT_RE,
    EXPR_RE,
    get_audio_duration,
    load_profiles,
    load_project_json,
    render_story_audio,
    save_profiles,
    save_project_json,
    write_srt,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
PROJECTS_DIR = os.path.join(BASE_DIR, "projects")
PROFILES_FILE = os.path.join(BASE_DIR, "config", "character_profiles.json")
HISTORY_FILE = os.path.join(BASE_DIR, "database", "history.json")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(PROJECTS_DIR, exist_ok=True)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

LANGUAGES = {
    "Turkish (tr-TR)": "tr-TR",
    "Russian (ru-RU)": "ru-RU",
    "Vietnamese (vi-VN)": "vi-VN",
}


def fmt_mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


class StoryArtistPro(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Story Artist Pro — Multi-Voice, Ducking, SRT & Profiles")
        self.geometry("1460x960")
        self.minsize(1140, 780)

        self.ffmpeg = shutil.which("ffmpeg")
        self.all_voices = []
        self.profiles = load_profiles(PROFILES_FILE)
        self.profile_widgets = {}
        self.rows = []

        self.current_file = None
        self.last_srt_entries = []
        self.duration_sec = 0.0
        self.play_offset = 0.0
        self.is_playing = False
        self.is_paused = False
        self.seeking = False
        self.audio_ready = False

        try:
            pygame.mixer.pre_init(frequency=24000, size=-16, channels=2, buffer=2048)
            pygame.mixer.init()
            self.audio_ready = True
        except Exception as e:
            self.audio_ready = False
            print("Audio init error:", e)

        self.build_ui()
        self.load_sample_rows("tr-TR")
        self.auto_load_latest_mp3()
        threading.Thread(target=self.fetch_voices, daemon=True).start()
        self.after(250, self.poll_player)

    def auto_load_latest_mp3(self):
        try:
            mp3s = [
                os.path.join(OUTPUT_DIR, f)
                for f in os.listdir(OUTPUT_DIR)
                if f.lower().endswith(".mp3")
            ]
            if mp3s:
                latest = max(mp3s, key=os.path.getmtime)
                self.current_file = latest
                self.duration_sec = get_audio_duration(self.ffmpeg, latest)
                self.scrubber.configure(to=max(1.0, self.duration_sec))
                self.time_lbl.configure(text=f"00:00 / {fmt_mmss(self.duration_sec)}")
                self.status_lbl.configure(text=f"Ready: {os.path.basename(latest)}")
        except Exception:
            pass

    def build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        top = ctk.CTkFrame(self)
        top.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        engine_lbl = "FFmpeg: OK" if self.ffmpeg else "FFmpeg: MISSING"
        ctk.CTkLabel(top, text=f"Story Artist Pro ({engine_lbl})", font=("Arial", 20, "bold"), text_color="#38BDF8").pack(side="left", padx=12, pady=8)

        self.lang_cb = ctk.CTkComboBox(top, values=list(LANGUAGES.keys()), width=190, command=self.on_lang_change)
        self.lang_cb.set("Turkish (tr-TR)")
        self.lang_cb.pack(side="left", padx=6)

        ctk.CTkButton(top, text="Sample", width=80, command=lambda: self.load_sample_rows(LANGUAGES[self.lang_cb.get()])).pack(side="left", padx=4)
        ctk.CTkButton(top, text="Open MP3", width=90, command=self.open_existing_mp3).pack(side="right", padx=4)
        ctk.CTkButton(top, text="Save JSON", width=95, command=self.save_project).pack(side="right", padx=4)
        ctk.CTkButton(top, text="Load JSON", width=95, command=self.load_project).pack(side="right", padx=4)
        ctk.CTkButton(top, text="Export SRT", width=95, command=self.export_srt).pack(side="right", padx=4)
        ctk.CTkButton(top, text="Output", width=80, command=lambda: os.startfile(OUTPUT_DIR)).pack(side="right", padx=4)

        prof_frame = ctk.CTkFrame(self)
        prof_frame.grid(row=1, column=0, sticky="ew", padx=18, pady=6)
        for i, slot in enumerate(SLOTS):
            prof_frame.grid_columnconfigure(i, weight=1)
            card = ctk.CTkFrame(prof_frame)
            card.grid(row=0, column=i, sticky="ew", padx=6, pady=6)
            ctk.CTkLabel(card, text=f"{slot} Profile", font=("Arial", 13, "bold")).pack(anchor="w", padx=8, pady=(6, 2))

            v_cb = ctk.CTkComboBox(card, values=["Loading..."])
            v_cb.set(self.profiles[slot]["voice"])
            v_cb.pack(fill="x", padx=8, pady=3)

            r_sl = ctk.CTkSlider(card, from_=-25, to=25)
            r_sl.set(self.profiles[slot]["rate"])
            r_sl.pack(fill="x", padx=8, pady=2)
            ctk.CTkLabel(card, text="Rate Offset", font=("Arial", 10), text_color="gray").pack(anchor="w", padx=8)

            p_sl = ctk.CTkSlider(card, from_=-30, to=30)
            p_sl.set(self.profiles[slot]["pitch"])
            p_sl.pack(fill="x", padx=8, pady=2)
            ctk.CTkLabel(card, text="Pitch Offset", font=("Arial", 10), text_color="gray").pack(anchor="w", padx=8)

            vol_sl = ctk.CTkSlider(card, from_=-20, to=20)
            vol_sl.set(self.profiles[slot]["volume"])
            vol_sl.pack(fill="x", padx=8, pady=(2, 6))

            self.profile_widgets[slot] = (v_cb, r_sl, p_sl, vol_sl)

        row_toolbar = ctk.CTkFrame(self)
        row_toolbar.grid(row=2, column=0, sticky="nsew", padx=18, pady=6)
        row_toolbar.grid_columnconfigure(0, weight=1)
        row_toolbar.grid_rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(row_toolbar, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=6, pady=(4, 2))
        ctk.CTkLabel(bar, text="Lines (Tick | Slot | Expr | Pause(s) | Text | Preview)").pack(side="left")
        ctk.CTkButton(bar, text="+ Line", width=75, command=lambda: self.add_row()).pack(side="right", padx=3)
        ctk.CTkButton(bar, text="+ Pause", width=85, command=lambda: self.add_row(kind="pause", pause=0.8)).pack(side="right", padx=3)
        ctk.CTkButton(bar, text="Select All", width=85, command=lambda: self.set_all(True)).pack(side="right", padx=3)
        ctk.CTkButton(bar, text="Unselect All", width=95, command=lambda: self.set_all(False)).pack(side="right", padx=3)

        self.scroll = ctk.CTkScrollableFrame(row_toolbar)
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=4)
        self.scroll.grid_columnconfigure(4, weight=1)

        mix = ctk.CTkFrame(self)
        mix.grid(row=3, column=0, sticky="ew", padx=18, pady=6)
        mix.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(mix, text="Select BGM MP3", width=130, command=self.pick_bgm).grid(row=0, column=0, padx=8, pady=8)
        self.bgm_entry = ctk.CTkEntry(mix, placeholder_text="Optional background music file...")
        self.bgm_entry.grid(row=0, column=1, sticky="ew", padx=6, pady=8)

        ctk.CTkLabel(mix, text="BGM Duck Vol").grid(row=0, column=2, padx=(10, 4))
        self.bgm_vol = ctk.CTkSlider(mix, from_=0.05, to=0.60, width=120)
        self.bgm_vol.set(0.22)
        self.bgm_vol.grid(row=0, column=3, padx=6)

        ctk.CTkLabel(mix, text="Pause (s)").grid(row=0, column=4, padx=(10, 4))
        self.default_pause = ctk.CTkEntry(mix, width=60)
        self.default_pause.insert(0, "0.6")
        self.default_pause.grid(row=0, column=5, padx=6)

        self.loudnorm_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(mix, text="Loudnorm (-16 LUFS)", variable=self.loudnorm_var).grid(row=0, column=6, padx=10)

        player = ctk.CTkFrame(self)
        player.grid(row=4, column=0, sticky="ew", padx=18, pady=(4, 14))
        player.grid_columnconfigure(4, weight=1)

        self.gen_btn = ctk.CTkButton(player, text="GENERATE PRO MP3", height=40, font=("Arial", 14, "bold"), command=self.start_generate)
        self.gen_btn.grid(row=0, column=0, padx=6, pady=8)
        ctk.CTkButton(player, text="PLAY", width=75, height=40, command=self.play_from_slider).grid(row=0, column=1, padx=4)
        ctk.CTkButton(player, text="PAUSE/RESUME", width=115, height=40, command=self.toggle_pause).grid(row=0, column=2, padx=4)
        ctk.CTkButton(player, text="STOP", width=75, height=40, command=self.stop_audio).grid(row=0, column=3, padx=4)

        self.scrubber = ctk.CTkSlider(player, from_=0, to=100, command=self.on_scrub)
        self.scrubber.set(0)
        self.scrubber.grid(row=0, column=4, sticky="ew", padx=10)

        self.time_lbl = ctk.CTkLabel(player, text="00:00 / 00:00", width=115)
        self.time_lbl.grid(row=0, column=5, padx=6)

        self.status_lbl = ctk.CTkLabel(player, text="Ready", text_color="#38BDF8", width=210, anchor="e")
        self.status_lbl.grid(row=0, column=6, padx=8)

    def open_existing_mp3(self):
        p = filedialog.askopenfilename(initialdir=OUTPUT_DIR, filetypes=[("MP3 Audio", "*.mp3")])
        if p:
            self.load_and_play(p)

    def pick_bgm(self):
        p = filedialog.askopenfilename(filetypes=[("Audio Files", "*.mp3 *.wav *.m4a *.ogg")])
        if p:
            self.bgm_entry.delete(0, "end")
            self.bgm_entry.insert(0, p)

    def collect_profiles(self):
        for slot, (v_cb, r_sl, p_sl, vol_sl) in self.profile_widgets.items():
            self.profiles[slot] = {
                "voice": v_cb.get(),
                "rate": int(round(r_sl.get())),
                "pitch": int(round(p_sl.get())),
                "volume": int(round(vol_sl.get())),
            }
        save_profiles(PROFILES_FILE, self.profiles)
        return self.profiles

    def fetch_voices(self):
        try:
            self.all_voices = asyncio.run(edge_tts.list_voices())
            self.after(0, lambda: self.apply_locale_voices(LANGUAGES[self.lang_cb.get()]))
        except Exception as e:
            self.after(0, lambda: self.status_lbl.configure(text=f"Voice fetch error: {e}"))

    def on_lang_change(self, _val=None):
        self.apply_locale_voices(LANGUAGES[self.lang_cb.get()])

    def apply_locale_voices(self, locale: str):
        filtered = [v for v in self.all_voices if v.get("Locale") == locale]
        males = [v["ShortName"] for v in filtered if v.get("Gender") == "Male"]
        females = [v["ShortName"] for v in filtered if v.get("Gender") == "Female"]
        fallbacks = {
            "ru-RU": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"],
            "vi-VN": ["vi-VN-NamMinhNeural", "vi-VN-HoaiMyNeural"],
            "tr-TR": ["tr-TR-AhmetNeural", "tr-TR-EmelNeural"],
        }
        names = [v["ShortName"] for v in filtered] or fallbacks.get(locale, ["tr-TR-AhmetNeural"])
        defaults = {
            "Male1": (males + names)[0],
            "Male2": (males[1:] + males + names)[0],
            "Female1": (females + names)[0],
            "Female2": (females[1:] + females + names)[0],
        }
        for slot, (v_cb, *_rest) in self.profile_widgets.items():
            v_cb.configure(values=names)
            v_cb.set(defaults[slot])
        self.status_lbl.configure(text=f"Loaded {len(names)} ({locale})")

    def clear_rows(self):
        for r in self.rows:
            for w in r["widgets"]:
                w.destroy()
        self.rows.clear()

    def load_sample_rows(self, locale: str):
        self.clear_rows()
        if locale == "ru-RU":
            sample = [
                ("line", "Male1", "neutral", 0.5, "В Москве начался дождливый вечер.", True),
                ("pause", "Male1", "neutral", 0.8, "", True),
                ("line", "Female1", "sad", 0.6, "Я посмотрела в окно и никого не увидела.", True),
                ("line", "Male2", "angry", 0.5, "Кто стучит в дверь? Откройте немедленно!", True),
                ("line", "Female2", "whisper", 0.4, "Тише, письмо всё ещё лежит на столе.", True),
            ]
        elif locale == "vi-VN":
            sample = [
                ("line", "Male1", "neutral", 0.5, "Một buổi chiều mưa bắt đầu ở Hà Nội.", True),
                ("pause", "Male1", "neutral", 0.8, "", True),
                ("line", "Female1", "sad", 0.6, "Tôi nhìn ra cửa sổ nhưng không thấy ai cả.", True),
                ("line", "Male2", "angry", 0.5, "Ai đang gõ cửa thế? Mở ra ngay!", True),
                ("line", "Female2", "whisper", 0.4, "Khẽ thôi, bức thư vẫn còn trên bàn.", True),
            ]
        else:
            sample = [
                ("line", "Male1", "neutral", 0.5, "İstanbul'da yağmurlu bir akşam başladı.", True),
                ("pause", "Male1", "neutral", 0.8, "", True),
                ("line", "Female1", "sad", 0.6, "Pencereden dışarı baktım ve kimseyi göremedim.", True),
                ("line", "Male2", "angry", 0.5, "Kapıyı kim çalıyor, hemen aç!", True),
                ("line", "Female2", "whisper", 0.4, "Sessiz ol, mektup hâlâ masada.", True),
            ]
        for item in sample:
            self.add_row(*item)

    def add_row(self, kind="line", slot="Male1", expr="neutral", pause=0.5, text="", checked=True):
        idx = len(self.rows)
        var = ctk.BooleanVar(value=checked)
        chk = ctk.CTkCheckBox(self.scroll, text="", width=28, variable=var)
        chk.grid(row=idx, column=0, padx=(4, 2), pady=4)

        kind_cb = ctk.CTkComboBox(self.scroll, values=["line", "pause"], width=82)
        kind_cb.set(kind)
        kind_cb.grid(row=idx, column=1, padx=3, pady=4)

        slot_cb = ctk.CTkComboBox(self.scroll, values=SLOTS, width=102)
        slot_cb.set(slot)
        slot_cb.grid(row=idx, column=2, padx=3, pady=4)

        expr_cb = ctk.CTkComboBox(self.scroll, values=list(EXPRESSIONS.keys()), width=108)
        expr_cb.set(expr)
        expr_cb.grid(row=idx, column=3, padx=3, pady=4)

        entry = ctk.CTkEntry(self.scroll, font=("Arial", 13), placeholder_text="Pause seconds (e.g. 0.8)" if kind == "pause" else "Script line...")
        entry.insert(0, str(pause) if kind == "pause" else text)
        entry.grid(row=idx, column=4, sticky="ew", padx=5, pady=4)

        row_obj = {"var": var, "kind": kind_cb, "slot": slot_cb, "expr": expr_cb, "entry": entry, "widgets": []}
        prev_btn = ctk.CTkButton(self.scroll, text="Preview", width=70, command=lambda r=row_obj: self.preview_row(r))
        prev_btn.grid(row=idx, column=5, padx=3, pady=4)
        del_btn = ctk.CTkButton(self.scroll, text="X", width=34, fg_color="#7F1D1D", hover_color="#991B1B", command=lambda r=row_obj: self.delete_row(r))
        del_btn.grid(row=idx, column=6, padx=(3, 6), pady=4)
        row_obj["widgets"] = [chk, kind_cb, slot_cb, expr_cb, entry, prev_btn, del_btn]
        self.rows.append(row_obj)

    def delete_row(self, row_obj):
        for w in row_obj["widgets"]:
            w.destroy()
        self.rows = [r for r in self.rows if r is not row_obj]

    def set_all(self, state: bool):
        for r in self.rows:
            r["var"].set(state)

    def collect_segments(self):
        segs = []
        for r in self.rows:
            if not r["var"].get():
                continue
            kind = r["kind"].get()
            raw = r["entry"].get().strip()
            if kind == "pause":
                try:
                    p = float(raw or "0.6")
                    segs.append({"kind": "pause", "pause": p})
                    continue
                except ValueError:
                    kind = "line"
                    r["kind"].set("line")
            if not raw:
                continue
            pm = PAUSE_RE.search(raw)
            pause_after = float(pm.group(1)) if pm else None
            clean = PAUSE_RE.sub("", raw)
            sm = SLOT_RE.search(clean)
            slot = sm.group(1).capitalize() if sm else r["slot"].get()
            if slot not in SLOTS:
                slot = r["slot"].get()
            clean = SLOT_RE.sub("", clean)
            em = EXPR_RE.search(clean)
            expr = em.group(1).lower() if em else r["expr"].get()
            clean = EXPR_RE.sub("", clean).strip()
            seg = {"kind": "line", "slot": slot, "expr": expr, "text": clean}
            if pause_after is not None:
                seg["pause"] = pause_after
            segs.append(seg)
        return segs

    def preview_row(self, row_obj):
        if row_obj["kind"].get() == "pause":
            return
        text = row_obj["entry"].get().strip()
        if not text:
            return
        profs = self.collect_profiles()
        segs = [{"kind": "line", "slot": row_obj["slot"].get(), "expr": row_obj["expr"].get(), "text": text, "pause": 0.0}]
        prev_out = os.path.join(tempfile.gettempdir(), "story_pro_preview.mp3")
        self.status_lbl.configure(text="Rendering preview...")

        def work():
            try:
                render_story_audio(segs, profs, 0.0, prev_out, use_loudnorm=False)
                self.after(0, lambda: self.load_and_play(prev_out))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Preview Error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def start_generate(self):
        segs = self.collect_segments()
        if not any(s.get("kind") == "line" for s in segs):
            messagebox.showwarning("Empty", "Kam az kam aik selected line likhein.")
            return
        out_path = filedialog.asksaveasfilename(
            initialdir=OUTPUT_DIR,
            initialfile="Story_Pro.mp3",
            defaultextension=".mp3",
            filetypes=[("MP3 Audio", "*.mp3")]
        )
        if not out_path:
            return

        profs = self.collect_profiles()
        bgm = self.bgm_entry.get().strip()
        bgm_vol = float(self.bgm_vol.get())
        loud = bool(self.loudnorm_var.get())
        try:
            d_pause = float(self.default_pause.get().strip() or "0.6")
        except ValueError:
            d_pause = 0.6

        self.gen_btn.configure(state="disabled", text="GENERATING...")

        def work():
            try:
                entries = render_story_audio(
                    segs, profs, d_pause, out_path,
                    bgm_path=bgm, bgm_volume=bgm_vol, use_loudnorm=loud,
                    on_status=lambda msg: self.after(0, lambda m=msg: self.status_lbl.configure(text=m))
                )
                self.last_srt_entries = entries
                hist = []
                if os.path.exists(HISTORY_FILE):
                    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                        hist = json.load(f)
                hist.append({"file": out_path, "locale": LANGUAGES[self.lang_cb.get()], "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
                with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(hist, f, indent=2, ensure_ascii=False)
                self.after(0, lambda: (self.status_lbl.configure(text=f"Saved: {os.path.basename(out_path)}"), self.load_and_play(out_path)))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Error", str(e)))
            finally:
                self.after(0, lambda: self.gen_btn.configure(state="normal", text="GENERATE PRO MP3"))

        threading.Thread(target=work, daemon=True).start()

    def save_project(self):
        p = filedialog.asksaveasfilename(initialdir=PROJECTS_DIR, defaultextension=".json", filetypes=[("JSON Project", "*.json")])
        if not p:
            return
        payload = {
            "locale": LANGUAGES[self.lang_cb.get()],
            "profiles": self.collect_profiles(),
            "bgm_path": self.bgm_entry.get().strip(),
            "rows": [
                {
                    "checked": r["var"].get(),
                    "kind": r["kind"].get(),
                    "slot": r["slot"].get(),
                    "expr": r["expr"].get(),
                    "text": r["entry"].get(),
                }
                for r in self.rows
            ],
        }
        save_project_json(p, payload)
        self.status_lbl.configure(text=f"Saved project: {os.path.basename(p)}")

    def load_project(self):
        p = filedialog.askopenfilename(initialdir=PROJECTS_DIR, filetypes=[("JSON Project", "*.json")])
        if not p:
            return
        data = load_project_json(p)
        self.clear_rows()
        for r in data.get("rows", []):
            self.add_row(
                kind=r.get("kind", "line"),
                slot=r.get("slot", "Male1"),
                expr=r.get("expr", "neutral"),
                pause=float(r.get("text", "0.6") or 0.6) if r.get("kind") == "pause" else 0.5,
                text="" if r.get("kind") == "pause" else r.get("text", ""),
                checked=bool(r.get("checked", True)),
            )
        if data.get("bgm_path"):
            self.bgm_entry.delete(0, "end")
            self.bgm_entry.insert(0, data["bgm_path"])
        self.status_lbl.configure(text=f"Loaded: {os.path.basename(p)}")

    def export_srt(self):
        if not self.last_srt_entries:
            messagebox.showwarning("No Timestamps", "Pehle MP3 generate karein.")
            return
        p = filedialog.asksaveasfilename(initialdir=OUTPUT_DIR, initialfile="Story_Pro.srt", defaultextension=".srt", filetypes=[("SRT Subtitle", "*.srt")])
        if p:
            write_srt(self.last_srt_entries, p)
            self.status_lbl.configure(text=f"SRT saved: {os.path.basename(p)}")

    def ensure_mixer(self):
        if self.audio_ready and pygame.mixer.get_init():
            return True
        try:
            pygame.mixer.init()
            self.audio_ready = True
            return True
        except Exception as e:
            self.status_lbl.configure(text=f"Audio init failed: {e}")
            return False

    def load_and_play(self, path: str):
        if not path or not os.path.exists(path) or os.path.getsize(path) == 0:
            messagebox.showwarning("Audio Missing", "Audio file empty ya missing hai.")
            return
        self.current_file = path
        self.duration_sec = get_audio_duration(self.ffmpeg, path)
        self.scrubber.configure(to=max(1.0, self.duration_sec))
        self.play_from_offset(0.0)

    def play_from_offset(self, sec: float):
        if not self.ensure_mixer():
            return
        if not self.current_file or not os.path.exists(self.current_file):
            messagebox.showwarning("No File", "Pehle MP3 generate karein ya Open MP3 se file chunein.")
            return
        self.play_offset = max(0.0, min(sec, self.duration_sec if self.duration_sec > 0 else sec))
        try:
            pygame.mixer.music.stop()
            try:
                pygame.mixer.music.unload()
            except Exception:
                pass
            pygame.mixer.music.load(self.current_file)
            pygame.mixer.music.set_volume(1.0)
            try:
                pygame.mixer.music.play(start=self.play_offset)
            except Exception:
                pygame.mixer.music.play()
                self.play_offset = 0.0
            self.is_playing = True
            self.is_paused = False
            self.status_lbl.configure(text=f"Playing: {os.path.basename(self.current_file)}")
        except Exception as e:
            self.is_playing = False
            messagebox.showerror("Playback Error", f"Audio play nahi ho saki:\n{e}")

    def play_from_slider(self):
        if not self.current_file:
            self.auto_load_latest_mp3()
        self.play_from_offset(float(self.scrubber.get()))

    def toggle_pause(self):
        if not self.ensure_mixer() or not self.is_playing:
            return
        if not self.is_paused:
            pygame.mixer.music.pause()
            self.is_paused = True
            self.status_lbl.configure(text="Paused")
        else:
            pygame.mixer.music.unpause()
            self.is_paused = False
            self.status_lbl.configure(text="Playing")

    def stop_audio(self):
        if self.ensure_mixer():
            try:
                pygame.mixer.music.stop()
            except Exception:
                pass
        self.is_playing = False
        self.is_paused = False
        self.play_offset = 0.0
        self.scrubber.set(0)
        self.time_lbl.configure(text=f"00:00 / {fmt_mmss(self.duration_sec)}")

    def on_scrub(self, val):
        self.seeking = True
        self.time_lbl.configure(text=f"{fmt_mmss(float(val))} / {fmt_mmss(self.duration_sec)}")
        self.after(120, lambda: setattr(self, "seeking", False))

    def poll_player(self):
        if self.is_playing and not self.is_paused and not self.seeking and pygame.mixer.get_init():
            if not pygame.mixer.music.get_busy():
                self.stop_audio()
            else:
                pos_ms = pygame.mixer.music.get_pos()
                if pos_ms >= 0:
                    cur = self.play_offset + (pos_ms / 1000.0)
                    if self.duration_sec > 0 and cur >= self.duration_sec:
                        self.stop_audio()
                    else:
                        self.scrubber.set(cur)
                        self.time_lbl.configure(text=f"{fmt_mmss(cur)} / {fmt_mmss(self.duration_sec)}")
        self.after(250, self.poll_player)


if __name__ == "__main__":
    StoryArtistPro().mainloop()
