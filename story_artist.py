import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime
from tkinter import filedialog, messagebox
import customtkinter as ctk
import edge_tts
import pygame

APP_NAME = "AI Voice Studio - Story Artist (TR / RU / VI)"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
HISTORY_FILE = os.path.join(BASE_DIR, "database", "history.json")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

LANGUAGES = {
    "Turkish (tr-TR)": "tr-TR",
    "Russian (ru-RU)": "ru-RU",
    "Vietnamese (vi-VN)": "vi-VN",
}

SLOTS = ["Male1", "Male2", "Female1", "Female2"]

EXPRESSIONS = {
    "neutral": (0, 0, 0, "anull"),
    "happy":   (22, 35, 12, "treble=g=4:f=3000,volume=1.15"),
    "sad":     (-24, -35, -12, "lowpass=f=3200,bass=g=3:f=180,volume=0.82"),
    "angry":   (28, 18, 22, "acompressor=threshold=-16dB:ratio=4:attack=5:release=60,treble=g=5:f=2600,volume=1.30"),
    "whisper": (-25, -15, -30, "highpass=f=350,lowpass=f=3600,volume=0.45"),
    "excited": (34, 50, 18, "treble=g=6:f=3400,volume=1.22"),
}

SLOT_RE = re.compile(r"\[(Male1|Male2|Female1|Female2)\]", re.IGNORECASE)
EXPR_RE = re.compile(r"\[(neutral|happy|sad|angry|whisper|excited)\]", re.IGNORECASE)


def clamp_int(val: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(val))))


def build_prosody(base_speed: float, base_pitch: float, base_vol: float, expr: str):
    ds, dp, dv, dsp = EXPRESSIONS.get(expr.lower(), (0, 0, 0, "anull"))
    rate = clamp_int(base_speed + ds, -60, 60)
    pitch = clamp_int(base_pitch + dp, -80, 80)
    vol = clamp_int(base_vol + dv, -50, 50)
    return f"{rate:+d}%", f"{pitch:+d}Hz", f"{vol:+d}%", dsp


class StoryArtistStudio(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1380x920")
        self.minsize(1080, 740)

        self.slot_combos = {}
        self.line_rows = []
        self.all_voices = []
        self.current_file = None
        self.preview_file = os.path.join(tempfile.gettempdir(), "story_line_preview.mp3")
        self.ffmpeg = shutil.which("ffmpeg")

        try:
            pygame.mixer.init()
        except Exception as e:
            print("Audio init:", e)

        self.build_ui()
        self.load_rows_from_text(self.default_sample("tr-TR"))
        threading.Thread(target=self.fetch_voices, daemon=True).start()

    def default_sample(self, locale: str) -> str:
        if locale == "ru-RU":
            return (
                "[Male1] [neutral] В Москве начался дождливый вечер.\n"
                "[Female1] [sad] Я посмотрела в окно и никого не увидела.\n"
                "[Male2] [angry] Кто стучит в дверь? Откройте немедленно!\n"
                "[Female2] [whisper] Тише, письмо всё ещё лежит на столе."
            )
        if locale == "vi-VN":
            return (
                "[Male1] [neutral] Một buổi chiều mưa bắt đầu ở Hà Nội.\n"
                "[Female1] [sad] Tôi nhìn ra cửa sổ nhưng không thấy ai cả.\n"
                "[Male2] [angry] Ai đang gõ cửa thế? Mở ra ngay!\n"
                "[Female2] [whisper] Khẽ thôi, bức thư vẫn còn trên bàn."
            )
        return (
            "[Male1] [neutral] İstanbul'da yağmurlu bir akşam başladı.\n"
            "[Female1] [sad] Pencereden dışarı baktım ve kimseyi göremedim.\n"
            "[Male2] [angry] Kapıyı kim çalıyor, hemen aç!\n"
            "[Female2] [whisper] Sessiz ol, mektup hâlâ masada."
        )

    def build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self)
        header.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        dsp_status = "FFmpeg DSP: ON" if self.ffmpeg else "FFmpeg DSP: OFF"
        ctk.CTkLabel(header, text=f"Story Artist — {dsp_status}", font=("Arial", 21, "bold"), text_color="#38BDF8").pack(side="left", padx=14, pady=10)

        self.lang_menu = ctk.CTkComboBox(header, values=list(LANGUAGES.keys()), width=200, command=self.on_language_change)
        self.lang_menu.set("Turkish (tr-TR)")
        self.lang_menu.pack(side="left", padx=8)

        ctk.CTkButton(header, text="Sample", width=85, command=self.insert_lang_sample).pack(side="left", padx=4)
        ctk.CTkButton(header, text="+ Add Line", width=100, command=self.add_empty_row).pack(side="right", padx=6)
        ctk.CTkButton(header, text="Select All", width=95, command=lambda: self.set_all_checked(True)).pack(side="right", padx=6)
        ctk.CTkButton(header, text="Unselect All", width=105, command=lambda: self.set_all_checked(False)).pack(side="right", padx=6)
        ctk.CTkButton(header, text="Open Output", width=115, command=lambda: os.startfile(OUTPUT_DIR)).pack(side="right", padx=6)

        slots = ctk.CTkFrame(self)
        slots.grid(row=1, column=0, sticky="ew", padx=20, pady=6)
        for i, slot in enumerate(SLOTS):
            slots.grid_columnconfigure(i, weight=1)
            ctk.CTkLabel(slots, text=f"{slot} Voice").grid(row=0, column=i, sticky="w", padx=10, pady=(6, 0))
            combo = ctk.CTkComboBox(slots, values=["Loading..."])
            combo.grid(row=1, column=i, sticky="ew", padx=10, pady=(2, 8))
            self.slot_combos[slot] = combo

        self.scroll_rows = ctk.CTkScrollableFrame(self, label_text="Script Lines (Tick | Voice | Expression | Text | Preview)")
        self.scroll_rows.grid(row=2, column=0, sticky="nsew", padx=20, pady=8)
        self.scroll_rows.grid_columnconfigure(3, weight=1)

        params = ctk.CTkFrame(self)
        params.grid(row=3, column=0, sticky="ew", padx=20, pady=6)
        params.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkLabel(params, text="Base Speed (%)").grid(row=0, column=0, padx=10, pady=(4, 0))
        self.speed = ctk.CTkSlider(params, from_=-30, to=30)
        self.speed.set(0)
        self.speed.grid(row=1, column=0, sticky="ew", padx=10, pady=4)

        ctk.CTkLabel(params, text="Base Pitch (Hz)").grid(row=0, column=1, padx=10, pady=(4, 0))
        self.pitch = ctk.CTkSlider(params, from_=-30, to=30)
        self.pitch.set(0)
        self.pitch.grid(row=1, column=1, sticky="ew", padx=10, pady=4)

        ctk.CTkLabel(params, text="Base Volume (%)").grid(row=0, column=2, padx=10, pady=(4, 0))
        self.volume = ctk.CTkSlider(params, from_=-25, to=25)
        self.volume.set(0)
        self.volume.grid(row=1, column=2, sticky="ew", padx=10, pady=4)

        actions = ctk.CTkFrame(self)
        actions.grid(row=4, column=0, sticky="ew", padx=20, pady=8)
        actions.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self.gen_btn = ctk.CTkButton(actions, text="GENERATE SELECTED MP3", height=44, font=("Arial", 15, "bold"), command=self.start_generate)
        self.gen_btn.grid(row=0, column=0, padx=6, pady=8, sticky="ew")
        ctk.CTkButton(actions, text="PLAY", height=44, command=self.play_audio).grid(row=0, column=1, padx=6, pady=8, sticky="ew")
        ctk.CTkButton(actions, text="PAUSE / RESUME", height=44, command=self.toggle_pause).grid(row=0, column=2, padx=6, pady=8, sticky="ew")
        ctk.CTkButton(actions, text="STOP", height=44, command=self.stop_audio).grid(row=0, column=3, padx=6, pady=8, sticky="ew")

        self.status = ctk.CTkLabel(self, text="Ready", text_color="#38BDF8")
        self.status.grid(row=5, column=0, pady=(0, 12))

    def current_locale(self) -> str:
        return LANGUAGES.get(self.lang_menu.get(), "tr-TR")

    def on_language_change(self, _choice=None):
        self.apply_locale_voices(self.current_locale())

    def insert_lang_sample(self):
        for r in list(self.line_rows):
            self.delete_row(r)
        self.load_rows_from_text(self.default_sample(self.current_locale()))

    def add_row(self, slot="Male1", expr="neutral", text="", checked=True):
        row_idx = len(self.line_rows)
        var = ctk.BooleanVar(value=checked)

        chk = ctk.CTkCheckBox(self.scroll_rows, text="", width=28, variable=var)
        chk.grid(row=row_idx, column=0, padx=(6, 2), pady=5)

        slot_cb = ctk.CTkComboBox(self.scroll_rows, values=SLOTS, width=110)
        slot_cb.set(slot if slot in SLOTS else "Male1")
        slot_cb.grid(row=row_idx, column=1, padx=4, pady=5)

        expr_cb = ctk.CTkComboBox(self.scroll_rows, values=list(EXPRESSIONS.keys()), width=115)
        expr_cb.set(expr if expr in EXPRESSIONS else "neutral")
        expr_cb.grid(row=row_idx, column=2, padx=4, pady=5)

        entry = ctk.CTkEntry(self.scroll_rows, font=("Arial", 14))
        entry.insert(0, text)
        entry.grid(row=row_idx, column=3, sticky="ew", padx=6, pady=5)

        row_obj = {"var": var, "slot": slot_cb, "expr": expr_cb, "entry": entry, "widgets": []}

        prev_btn = ctk.CTkButton(self.scroll_rows, text="Preview", width=75, command=lambda r=row_obj: self.preview_row(r))
        prev_btn.grid(row=row_idx, column=4, padx=4, pady=5)

        del_btn = ctk.CTkButton(self.scroll_rows, text="X", width=38, fg_color="#7F1D1D", hover_color="#991B1B", command=lambda r=row_obj: self.delete_row(r))
        del_btn.grid(row=row_idx, column=5, padx=(4, 6), pady=5)

        row_obj["widgets"] = [chk, slot_cb, expr_cb, entry, prev_btn, del_btn]
        self.line_rows.append(row_obj)

    def add_empty_row(self):
        self.add_row("Male1", "neutral", "", True)

    def delete_row(self, row_obj):
        for w in row_obj["widgets"]:
            w.destroy()
        self.line_rows = [r for r in self.line_rows if r is not row_obj]

    def set_all_checked(self, state: bool):
        for r in self.line_rows:
            r["var"].set(state)

    def load_rows_from_text(self, raw: str):
        current_slot = "Male1"
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            sm = SLOT_RE.search(s)
            if sm:
                slot_map = {"male1": "Male1", "male2": "Male2", "female1": "Female1", "female2": "Female2"}
                current_slot = slot_map[sm.group(1).lower()]
                s = SLOT_RE.sub("", s, count=1).strip()
            em = EXPR_RE.search(s)
            expr = em.group(1).lower() if em else "neutral"
            clean_text = EXPR_RE.sub("", s).strip()
            self.add_row(current_slot, expr, clean_text, True)

    def fetch_voices(self):
        try:
            self.all_voices = asyncio.run(edge_tts.list_voices())
            self.after(0, lambda: self.apply_locale_voices(self.current_locale()))
        except Exception as e:
            self.after(0, lambda: self.status.configure(text=f"Voice load error: {e}"))

    def apply_locale_voices(self, locale: str):
        filtered = [v for v in self.all_voices if v.get("Locale") == locale]
        males = [v["ShortName"] for v in filtered if v.get("Gender") == "Male"]
        females = [v["ShortName"] for v in filtered if v.get("Gender") == "Female"]
        fallbacks = {
            "ru-RU": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"],
            "vi-VN": ["vi-VN-NamMinhNeural", "vi-VN-HoaiMyNeural"],
            "tr-TR": ["tr-TR-AhmetNeural", "tr-TR-EmelNeural"],
        }
        all_names = [v["ShortName"] for v in filtered] or fallbacks.get(locale, ["tr-TR-AhmetNeural"])

        defaults = {
            "Male1": (males + all_names)[0],
            "Male2": (males[1:] + males + all_names)[0],
            "Female1": (females + all_names)[0],
            "Female2": (females[1:] + females + all_names)[0],
        }
        for slot, combo in self.slot_combos.items():
            combo.configure(values=all_names)
            combo.set(defaults[slot])
        self.status.configure(text=f"Loaded {len(all_names)} voices for {locale}")

    def synth_chunk(self, text, voice, rate, pitch, vol, dsp_filter, out_file):
        raw_file = out_file + ".raw.mp3"

        async def run_edge():
            comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=vol)
            await comm.save(raw_file)

        asyncio.run(run_edge())

        if self.ffmpeg and dsp_filter != "anull":
            subprocess.run(
                [self.ffmpeg, "-y", "-i", raw_file, "-af", dsp_filter, "-q:a", "2", out_file],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            os.remove(raw_file)
        else:
            os.replace(raw_file, out_file)

    def preview_row(self, row_obj):
        text = row_obj["entry"].get().strip()
        if not text:
            messagebox.showwarning("Empty Line", "Is line mein text likhein.")
            return
        expr = row_obj["expr"].get()
        voice = self.slot_combos[row_obj["slot"].get()].get()
        rate, pitch, vol, dsp = build_prosody(self.speed.get(), self.pitch.get(), self.volume.get(), expr)
        self.status.configure(text=f"Preview [{expr}] {voice}")

        def worker():
            try:
                self.synth_chunk(text, voice, rate, pitch, vol, dsp, self.preview_file)
                self.after(0, lambda: (pygame.mixer.music.load(self.preview_file), pygame.mixer.music.play()))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Preview Error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def start_generate(self):
        selected = [
            (r["slot"].get(), r["expr"].get(), r["entry"].get().strip())
            for r in self.line_rows
            if r["var"].get() and r["entry"].get().strip()
        ]
        if not selected:
            messagebox.showwarning("Nothing Selected", "Kam az kam aik line tick karein aur text likhein.")
            return

        locale = self.current_locale()
        prefix_map = {"ru-RU": "Russian", "vi-VN": "Vietnamese", "tr-TR": "Turkish"}
        prefix = prefix_map.get(locale, "Story")
        out_path = filedialog.asksaveasfilename(
            initialdir=OUTPUT_DIR,
            initialfile=f"{prefix}_Story.mp3",
            defaultextension=".mp3",
            filetypes=[("MP3 Audio", "*.mp3")]
        )
        if not out_path:
            return

        slot_voices = {k: v.get() for k, v in self.slot_combos.items()}
        bs, bp, bv = self.speed.get(), self.pitch.get(), self.volume.get()

        self.gen_btn.configure(state="disabled", text="GENERATING...")
        threading.Thread(target=self.generate_worker, args=(selected, slot_voices, bs, bp, bv, out_path, locale), daemon=True).start()

    def generate_worker(self, selected, slot_voices, bs, bp, bv, out_path, locale):
        tmp_dir = tempfile.mkdtemp(prefix="story_lang_")
        part_files = []
        try:
            for idx, (slot, expr, text) in enumerate(selected):
                voice = slot_voices.get(slot)
                rate, pitch, vol, dsp = build_prosody(bs, bp, bv, expr)
                part = os.path.join(tmp_dir, f"part_{idx:03d}.mp3")
                self.after(0, lambda i=idx+1, n=len(selected), e=expr: self.status.configure(text=f"Line {i}/{n} [{e}]..."))
                self.synth_chunk(text, voice, rate, pitch, vol, dsp, part)
                part_files.append(part)

            if self.ffmpeg and len(part_files) > 1:
                list_file = os.path.join(tmp_dir, "list.txt")
                with open(list_file, "w", encoding="utf-8") as f:
                    for p in part_files:
                        f.write(f"file '{p.replace(chr(92), '/')}'\n")
                subprocess.run([self.ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", out_path], check=True)
            else:
                with open(out_path, "wb") as dst:
                    for p in part_files:
                        with open(p, "rb") as src:
                            dst.write(src.read())

            self.current_file = out_path
            history = []
            if os.path.exists(HISTORY_FILE):
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    history = json.load(f)
            history.append({"file": out_path, "locale": locale, "lines": len(selected), "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, indent=4, ensure_ascii=False)

            self.after(0, lambda: self.status.configure(text=f"Saved: {os.path.basename(out_path)}"))
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("Generation Error", str(e)))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            self.after(0, lambda: self.gen_btn.configure(state="normal", text="GENERATE SELECTED MP3"))

    def play_audio(self):
        if self.current_file and os.path.exists(self.current_file):
            pygame.mixer.music.load(self.current_file)
            pygame.mixer.music.play()

    def toggle_pause(self):
        if pygame.mixer.music.get_busy():
            pygame.mixer.music.pause()
        else:
            pygame.mixer.music.unpause()

    def stop_audio(self):
        pygame.mixer.music.stop()


if __name__ == "__main__":
    StoryArtistStudio().mainloop()
