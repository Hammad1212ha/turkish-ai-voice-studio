import customtkinter as ctk
import asyncio
import edge_tts
import threading
import os
import json
import pygame
from tkinter import filedialog, messagebox
from datetime import datetime

APP_NAME = "Turkish AI Voice Studio"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
HISTORY_FILE = os.path.join(BASE_DIR, "database", "history.json")

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def fmt_pct(val: float) -> str:
    n = int(round(val))
    return f"{n:+d}%"


def fmt_hz(val: float) -> str:
    n = int(round(val))
    return f"{n:+d}Hz"


class TurkishVoiceStudio(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1100x750")
        self.minsize(900, 650)

        self.voices = []
        self.current_file = None

        try:
            pygame.mixer.init()
        except Exception as e:
            print("Audio initialization:", e)

        self.create_interface()
        threading.Thread(target=self.load_voices, daemon=True).start()

    def create_interface(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=230, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        ctk.CTkLabel(self.sidebar, text="TURKISH AI", font=("Arial", 26, "bold"), text_color="#38BDF8").pack(pady=(35, 5))
        ctk.CTkLabel(self.sidebar, text="VOICE STUDIO", font=("Arial", 14)).pack(pady=(0, 30))

        ctk.CTkButton(self.sidebar, text="New Project", command=self.clear_text).pack(fill="x", padx=18, pady=8)
        ctk.CTkButton(self.sidebar, text="Import TXT", command=self.import_text).pack(fill="x", padx=18, pady=8)
        ctk.CTkButton(self.sidebar, text="Open Output Folder", command=self.open_output).pack(fill="x", padx=18, pady=8)
        ctk.CTkButton(self.sidebar, text="Audio History", command=self.show_history).pack(fill="x", padx=18, pady=8)

        ctk.CTkLabel(self.sidebar, text="ONLINE AI ENGINE\nMicrosoft Edge TTS", font=("Arial", 11), text_color="gray").pack(side="bottom", pady=25)

        self.main = ctk.CTkFrame(self, corner_radius=0)
        self.main.grid(row=0, column=1, sticky="nsew")
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(self.main, text="Turkish Text to Speech", font=("Arial", 27, "bold")).grid(row=0, column=0, sticky="w", padx=30, pady=(25, 5))
        ctk.CTkLabel(self.main, text="Convert Turkish scripts into natural AI voice audio.", text_color="gray").grid(row=1, column=0, sticky="w", padx=30)

        self.editor = ctk.CTkTextbox(self.main, font=("Arial", 17), corner_radius=12, border_width=1)
        self.editor.grid(row=2, column=0, sticky="nsew", padx=30, pady=20)
        self.editor.insert("1.0", "Merhaba! Türkçe yapay zeka ses stüdyosuna hoş geldiniz.")

        controls = ctk.CTkFrame(self.main)
        controls.grid(row=3, column=0, sticky="ew", padx=30, pady=10)
        controls.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkLabel(controls, text="Turkish Voice").grid(row=0, column=0, sticky="w", padx=15, pady=8)
        self.voice_menu = ctk.CTkComboBox(controls, values=["Loading voices..."], width=300)
        self.voice_menu.grid(row=1, column=0, padx=15, pady=5, sticky="w")

        ctk.CTkLabel(controls, text="Speech Speed (%)").grid(row=0, column=1, sticky="w", padx=15, pady=8)
        self.speed = ctk.CTkSlider(controls, from_=-50, to=50)
        self.speed.set(0)
        self.speed.grid(row=1, column=1, padx=15, pady=5, sticky="ew")

        ctk.CTkLabel(controls, text="Pitch (Hz)").grid(row=2, column=0, sticky="w", padx=15, pady=8)
        self.pitch = ctk.CTkSlider(controls, from_=-50, to=50)
        self.pitch.set(0)
        self.pitch.grid(row=3, column=0, padx=15, pady=5, sticky="ew")

        ctk.CTkLabel(controls, text="Volume Delta (%)").grid(row=2, column=1, sticky="w", padx=15, pady=8)
        self.volume = ctk.CTkSlider(controls, from_=-50, to=50)
        self.volume.set(0)
        self.volume.grid(row=3, column=1, padx=15, pady=5, sticky="ew")

        self.generate_button = ctk.CTkButton(self.main, text="GENERATE MP3 AUDIO", height=48, font=("Arial", 16, "bold"), command=self.generate_audio)
        self.generate_button.grid(row=4, column=0, sticky="ew", padx=30, pady=10)

        player = ctk.CTkFrame(self.main)
        player.grid(row=5, column=0, sticky="ew", padx=30, pady=10)
        for i in range(4):
            player.grid_columnconfigure(i, weight=1)

        ctk.CTkButton(player, text="PLAY", command=self.play_audio).grid(row=0, column=0, padx=5, pady=12)
        ctk.CTkButton(player, text="PAUSE", command=self.pause_audio).grid(row=0, column=1, padx=5, pady=12)
        ctk.CTkButton(player, text="RESUME", command=self.resume_audio).grid(row=0, column=2, padx=5, pady=12)
        ctk.CTkButton(player, text="STOP", command=self.stop_audio).grid(row=0, column=3, padx=5, pady=12)

        self.status = ctk.CTkLabel(self.main, text="Ready", text_color="#38BDF8")
        self.status.grid(row=6, column=0, pady=15)

    def load_voices(self):
        async def fetch():
            return await edge_tts.list_voices()

        try:
            voices = asyncio.run(fetch())
            self.voices = [v for v in voices if v.get("Locale") == "tr-TR"]
            names = [v["ShortName"] for v in self.voices]
            self.after(0, lambda: self.voice_menu.configure(values=names))
            if names:
                self.after(0, lambda: self.voice_menu.set(names[0]))
        except Exception as e:
            self.after(0, lambda: self.status.configure(text=f"Voice loading failed: {e}"))

    def generate_audio(self):
        text = self.editor.get("1.0", "end").strip()
        if not text:
            messagebox.showwarning("Empty Text", "Please enter Turkish text.")
            return

        voice = self.voice_menu.get()
        if voice in ("Loading voices...", ""):
            messagebox.showwarning("Voice", "Please wait for voices to load.")
            return

        filename = filedialog.asksaveasfilename(
            initialdir=OUTPUT_DIR,
            initialfile="Turkish_Test.mp3",
            defaultextension=".mp3",
            filetypes=[("MP3 Audio", "*.mp3")]
        )
        if not filename:
            return

        self.generate_button.configure(state="disabled", text="GENERATING...")
        self.status.configure(text="Generating audio...")

        threading.Thread(target=self.generate_worker, args=(text, voice, filename), daemon=True).start()

    def generate_worker(self, text, voice, filename):
        try:
            rate = fmt_pct(self.speed.get())
            pitch = fmt_hz(self.pitch.get())
            volume = fmt_pct(self.volume.get())

            async def create():
                communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume)
                await communicate.save(filename)

            asyncio.run(create())
            self.current_file = filename
            self.save_history(filename, voice)
            self.after(0, lambda: self.status.configure(text="Audio generated successfully!"))
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("Generation Error", str(e)))
        finally:
            self.after(0, lambda: self.generate_button.configure(state="normal", text="GENERATE MP3 AUDIO"))

    def save_history(self, filename, voice):
        history = []
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    history = json.load(f)
            except Exception:
                history = []
        history.append({"file": filename, "voice": voice, "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=4, ensure_ascii=False)

    def play_audio(self):
        if not self.current_file or not os.path.exists(self.current_file):
            messagebox.showwarning("Audio", "Generate audio first.")
            return
        pygame.mixer.music.load(self.current_file)
        pygame.mixer.music.play()

    def pause_audio(self):
        pygame.mixer.music.pause()

    def resume_audio(self):
        pygame.mixer.music.unpause()

    def stop_audio(self):
        pygame.mixer.music.stop()

    def import_text(self):
        path = filedialog.askopenfilename(filetypes=[("Text Files", "*.txt")])
        if path:
            with open(path, "r", encoding="utf-8-sig") as f:
                self.editor.delete("1.0", "end")
                self.editor.insert("1.0", f.read())

    def clear_text(self):
        self.editor.delete("1.0", "end")

    def open_output(self):
        os.startfile(OUTPUT_DIR)

    def show_history(self):
        if not os.path.exists(HISTORY_FILE):
            messagebox.showinfo("History", "No audio history yet.")
            return
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            history = json.load(f)
        details = "\n\n".join(f"{i['date']}\n{i['voice']}\n{i['file']}" for i in history[-15:])
        messagebox.showinfo("Recent Audio History", details or "No history.")


if __name__ == "__main__":
    TurkishVoiceStudio().mainloop()
