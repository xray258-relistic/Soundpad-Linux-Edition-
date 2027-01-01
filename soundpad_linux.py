import os
import sys
import json
import time
import threading
import subprocess
from tkinter import filedialog
import customtkinter as ctk
import pygame
from pynput import keyboard

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

BG_MAIN = "#12151c"
BG_SIDEBAR = "#181c26"
BG_ROW = "#1e2433"
BG_ROW_HOVER = "#272f42"
ACCENT = "#3b82f6"
GREEN = "#10b981"
RED = "#ef4444"

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "soundpad_config.json")
VIRTUAL_SINK_NAME = "PySoundpad_Sink"
VIRTUAL_MIC_NAME = "PySoundpad_Mic"


class LinuxAudioRouter:
    """Управляет виртуальным микрофоном PipeWire/PulseAudio через pactl без прав root."""

    def __init__(self):
        self.modules = []
        self.active = False
        self.mic_source = self.get_default_source()

    def run_pactl(self, *args):
        try:
            res = subprocess.run(
                ["pactl", *args],
                capture_output=True,
                text=True,
                check=False
            )
            return res.returncode == 0, res.stdout.strip()
        except FileNotFoundError:
            return False, "pactl not found"

    def get_default_source(self):
        ok, out = self.run_pactl("get-default-source")
        if ok and out and VIRTUAL_MIC_NAME not in out:
            return out
        return "@DEFAULT_SOURCE@"

    def enable_virtual_mic(self):
        if self.active:
            return True, "Виртуальный микрофон уже активен"

        self.cleanup_stale_modules()
        self.mic_source = self.get_default_source()

        ok1, mod1 = self.run_pactl(
            "load-module", "module-null-sink",
            f"sink_name={VIRTUAL_SINK_NAME}",
            f"sink_properties=device.description={VIRTUAL_SINK_NAME}"
        )
        if not ok1:
            return False, f"Ошибка pactl (нужен pipewire-pulse / pulseaudio): {mod1}"

        ok2, mod2 = self.run_pactl(
            "load-module", "module-remap-source",
            f"master={VIRTUAL_SINK_NAME}.monitor",
            f"source_name={VIRTUAL_MIC_NAME}",
            f"source_properties=device.description=Soundpad_Virtual_Mic"
        )

        ok3, mod3 = self.run_pactl(
            "load-module", "module-loopback",
            f"source={self.mic_source}",
            f"sink={VIRTUAL_SINK_NAME}",
            "latency_msec=15"
        )

        ok4, mod4 = self.run_pactl(
            "load-module", "module-loopback",
            f"source={VIRTUAL_SINK_NAME}.monitor",
            "sink=@DEFAULT_SINK@",
            "latency_msec=15"
        )

        for ok, m in ((ok1, mod1), (ok2, mod2), (ok3, mod3), (ok4, mod4)):
            if ok and m.isdigit():
                self.modules.append(m)

        self.active = True
        return True, "Готово! Выберите 'Soundpad_Virtual_Mic' в мессенджере или игре."

    def disable_virtual_mic(self):
        for mod_id in reversed(self.modules):
            self.run_pactl("unload-module", mod_id)
        self.modules.clear()
        self.cleanup_stale_modules()
        self.active = False

    def cleanup_stale_modules(self):
        ok, out = self.run_pactl("list", "short", "modules")
        if not ok:
            return
        for line in out.splitlines():
            if VIRTUAL_SINK_NAME in line or VIRTUAL_MIC_NAME in line:
                mod_id = line.split()[0]
                if mod_id.isdigit():
                    self.run_pactl("unload-module", mod_id)


class SoundpadLinuxApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Soundpad Linux • PipeWire / PulseAudio")
        self.geometry("860x580")
        self.configure(fg_color=BG_MAIN)

        self.router = LinuxAudioRouter()
        self.sounds = []
        self.volume = 0.85
        self.ptt_enabled = False
        self.ptt_key = "v"
        self.binding_index = None
        self.binding_ptt = False

        self.load_config()
        self.init_audio_engine(use_virtual_sink=False)
        self.build_ui()

        self.kb_listener = keyboard.Listener(on_press=self.on_global_key_press)
        self.kb_listener.daemon = True
        self.kb_listener.start()

        self.protocol("WM_DELETE_WINDOW", self.on_closing)

    def init_audio_engine(self, use_virtual_sink=False):
        try:
            if pygame.mixer.get_init():
                pygame.mixer.quit()
            if use_virtual_sink:
                os.environ["PULSE_SINK"] = VIRTUAL_SINK_NAME
            else:
                os.environ.pop("PULSE_SINK", None)
            pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=512)
            pygame.mixer.music.set_volume(self.volume)
        except Exception as e:
            print(f"Audio init error: {e}")

    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.sounds = data.get("sounds", [])
                    self.volume = data.get("volume", 0.85)
                    self.ptt_enabled = data.get("ptt_enabled", False)
                    self.ptt_key = data.get("ptt_key", "v")
            except Exception:
                pass

    def save_config(self):
        data = {
            "sounds": self.sounds,
            "volume": self.volume,
            "ptt_enabled": self.ptt_enabled,
            "ptt_key": self.ptt_key
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    def build_ui(self):
        toolbar = ctk.CTkFrame(self, height=58, fg_color=BG_SIDEBAR, corner_radius=0)
        toolbar.pack(fill="x")
        toolbar.pack_propagate(False)

        ctk.CTkButton(toolbar, text="+ Добавить звуки", width=140, height=34, fg_color=ACCENT, font=("Arial", 13, "bold"), command=self.add_sounds).pack(side="left", padx=(14, 6), pady=12)
        ctk.CTkButton(toolbar, text="⏹ Стоп (Esc)", width=110, height=34, fg_color=RED, hover_color="#dc2626", font=("Arial", 13, "bold"), command=self.stop_sound).pack(side="left", padx=6, pady=12)

        ctk.CTkLabel(toolbar, text="🔊", font=("Arial", 15)).pack(side="left", padx=(18, 4))
        self.vol_slider = ctk.CTkSlider(toolbar, from_=0.0, to=1.0, width=130, command=self.on_volume_change)
        self.vol_slider.set(self.volume)
        self.vol_slider.pack(side="left", padx=4)

        self.vmic_btn = ctk.CTkButton(
            toolbar,
            text="🎙 Вкл. микрофон для игр/звонков",
            width=235,
            height=34,
            fg_color="#2a3245",
            hover_color="#364159",
            font=("Arial", 12, "bold"),
            command=self.toggle_virtual_mic
        )
        self.vmic_btn.pack(side="right", padx=14, pady=12)

        ptt_bar = ctk.CTkFrame(self, height=40, fg_color="#151922", corner_radius=0)
        ptt_bar.pack(fill="x")
        ptt_bar.pack_propagate(False)

        self.ptt_var = ctk.BooleanVar(value=self.ptt_enabled)
        ctk.CTkCheckBox(
            ptt_bar,
            text="Авто-нажатие клавиши рации (Push-to-Talk) во время звука:",
            variable=self.ptt_var,
            font=("Arial", 12),
            command=self.on_ptt_toggle
        ).pack(side="left", padx=16)

        self.ptt_key_btn = ctk.CTkButton(
            ptt_bar,
            text=f"Клавиша: [{self.ptt_key.upper()}]",
            width=120,
            height=26,
            fg_color="#242b3d",
            font=("Arial", 12),
            command=self.start_bind_ptt
        )
        self.ptt_key_btn.pack(side="left", padx=6)

        head = ctk.CTkFrame(self, height=32, fg_color="#1a1f2c", corner_radius=0)
        head.pack(fill="x", padx=12, pady=(10, 2))
        ctk.CTkLabel(head, text="Название трека", font=("Arial", 12, "bold"), text_color="#94a3b8").pack(side="left", padx=15)
        ctk.CTkLabel(head, text="Действия", font=("Arial", 12, "bold"), text_color="#94a3b8").pack(side="right", padx=35)
        ctk.CTkLabel(head, text="Горячая клавиша", font=("Arial", 12, "bold"), text_color="#94a3b8").pack(side="right", padx=45)

        self.list_frame = ctk.CTkScrollableFrame(self, fg_color=BG_MAIN)
        self.list_frame.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        self.status_bar = ctk.CTkLabel(
            self,
            text="Режим: локальное прослушивание. Нажмите 'Вкл. микрофон' сверху, чтобы транслировать звуки в звонки и игры.",
            font=("Arial", 11),
            text_color="#94a3b8",
            anchor="w"
        )
        self.status_bar.pack(fill="x", padx=16, pady=(0, 8))

        self.refresh_list()

    def refresh_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()

        if not self.sounds:
            ctk.CTkLabel(
                self.list_frame,
                text="Список пуст. Нажмите «+ Добавить звуки» (поддерживаются MP3, WAV, OGG).",
                font=("Arial", 13),
                text_color="#64748b"
            ).pack(pady=60)
            return

        for idx, item in enumerate(self.sounds):
            row = ctk.CTkFrame(self.list_frame, fg_color=BG_ROW, corner_radius=8, height=44)
            row.pack(fill="x", pady=3)
            row.pack_propagate(False)

            ctk.CTkButton(
                row, text="▶", width=34, height=30, fg_color=GREEN, hover_color="#059669",
                command=lambda i=idx: self.play_sound(i)
            ).pack(side="left", padx=(8, 10))

            name_lbl = ctk.CTkLabel(row, text=item["name"], font=("Arial", 13), anchor="w")
            name_lbl.pack(side="left", fill="x", expand=True)
            name_lbl.bind("<Double-Button-1>", lambda e, i=idx: self.play_sound(i))

            hk_text = item["hotkey"].upper() if item.get("hotkey") else "Назначить"
            if self.binding_index == idx:
                hk_text = "Нажмите клавишу..."

            ctk.CTkButton(
                row, text=hk_text, width=130, height=28,
                fg_color=ACCENT if self.binding_index == idx else "#2a3245",
                font=("Arial", 12),
                command=lambda i=idx: self.start_bind_sound(i)
            ).pack(side="right", padx=12)

            ctk.CTkButton(
                row, text="✕", width=30, height=28, fg_color="#3b232a", hover_color=RED,
                command=lambda i=idx: self.remove_sound(i)
            ).pack(side="right", padx=(0, 6))

    def add_sounds(self):
        paths = filedialog.askopenfilenames(
            title="Выберите аудиофайлы",
            filetypes=[("Аудиофайлы", "*.mp3 *.wav *.ogg *.flac"), ("Все файлы", "*.*")]
        )
        if not paths:
            return
        for p in paths:
            base = os.path.splitext(os.path.basename(p))[0]
            self.sounds.append({"name": base, "path": p, "hotkey": ""})
        self.save_config()
        self.refresh_list()

    def remove_sound(self, idx):
        if 0 <= idx < len(self.sounds):
            self.sounds.pop(idx)
            self.save_config()
            self.refresh_list()

    def play_sound(self, idx):
        if not (0 <= idx < len(self.sounds)):
            return
        item = self.sounds[idx]
        path = item["path"]
        if not os.path.exists(path):
            self.status_bar.configure(text=f"Файл не найден: {path}", text_color=RED)
            return
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self.volume)
            pygame.mixer.music.play()
            self.status_bar.configure(text=f"▶ Играет: {item['name']}", text_color="#34d399")
            if self.ptt_enabled:
                threading.Thread(target=self.hold_ptt_while_playing, daemon=True).start()
        except Exception as e:
            self.status_bar.configure(text=f"Ошибка воспроизведения: {e}", text_color=RED)

    def stop_sound(self):
        try:
            pygame.mixer.music.stop()
            self.status_bar.configure(text="⏹ Воспроизведение остановлено", text_color="#94a3b8")
        except Exception:
            pass

    def on_volume_change(self, val):
        self.volume = float(val)
        try:
            pygame.mixer.music.set_volume(self.volume)
        except Exception:
            pass
        self.save_config()

    def toggle_virtual_mic(self):
        if not self.router.active:
            ok, msg = self.router.enable_virtual_mic()
            if ok:
                self.init_audio_engine(use_virtual_sink=True)
                self.vmic_btn.configure(text="🟢 Микрофон активен (Выкл)", fg_color=GREEN)
                self.status_bar.configure(text=msg, text_color="#34d399")
            else:
                self.status_bar.configure(text=msg, text_color=RED)
        else:
            self.stop_sound()
            self.router.disable_virtual_mic()
            self.init_audio_engine(use_virtual_sink=False)
            self.vmic_btn.configure(text="🎙 Вкл. микрофон для игр/звонков", fg_color="#2a3245")
            self.status_bar.configure(text="Виртуальный микрофон отключён.", text_color="#94a3b8")

    def start_bind_sound(self, idx):
        self.binding_ptt = False
        self.binding_index = idx
        self.refresh_list()

    def start_bind_ptt(self):
        self.binding_index = None
        self.binding_ptt = True
        self.ptt_key_btn.configure(text="Нажмите...", fg_color=ACCENT)

    def on_ptt_toggle(self):
        self.ptt_enabled = self.ptt_var.get()
        self.save_config()

    def format_key(self, key):
        try:
            if key.char:
                return key.char.lower()
        except AttributeError:
            pass
        name = str(key).replace("Key.", "")
        return name.lower()

    def on_global_key_press(self, key):
        k_str = self.format_key(key)

        if self.binding_index is not None:
            idx = self.binding_index
            self.binding_index = None
            self.sounds[idx]["hotkey"] = "" if k_str == "esc" else k_str
            self.save_config()
            self.after(0, self.refresh_list)
            return

        if self.binding_ptt:
            self.binding_ptt = False
            if k_str != "esc":
                self.ptt_key = k_str
                self.save_config()
            self.after(0, lambda: self.ptt_key_btn.configure(text=f"Клавиша: [{self.ptt_key.upper()}]", fg_color="#242b3d"))
            return

        if k_str == "esc":
            self.after(0, self.stop_sound)
            return

        for idx, item in enumerate(self.sounds):
            if item.get("hotkey") and item["hotkey"] == k_str:
                self.after(0, self.play_sound, idx)
                break

    def hold_ptt_while_playing(self):
        ctrl = keyboard.Controller()
        target_key = getattr(keyboard.Key, self.ptt_key, self.ptt_key)
        try:
            ctrl.press(target_key)
            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        except Exception:
            pass
        finally:
            try:
                ctrl.release(target_key)
            except Exception:
                pass

    def on_closing(self):
        self.stop_sound()
        if self.router.active:
            self.router.disable_virtual_mic()
        try:
            pygame.mixer.quit()
        except Exception:
            pass
        self.destroy()


if __name__ == "__main__":
    app = SoundpadLinuxApp()
    app.mainloop()
