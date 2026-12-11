"""兩種語言共用一支麥克風的掌機旅行口譯。"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from deck_layout import load_layout, save_preference, settings_file
from deck_overlay import watch_layout
from deck_settings import settings_dialog
from travel_captions import CaptionFlow
from travel_languages import LANGUAGES, MANDARIN, ui_text
from travel_models import ASR_NAME, ATOMIC, MODEL_NAMES, SMALL, Performance, installed


NAMES = {code: native for code, (_, native, _) in LANGUAGES.items()}


def load_pair():
    try:
        pair = json.loads(settings_file().with_name("languages.json").read_text())
        if isinstance(pair, list) and len(pair) == 2 and pair[0] != pair[1] and all(
            isinstance(code, str) and code in LANGUAGES for code in pair
        ):
            return tuple(pair)
    except (ValueError, OSError):
        pass
    return "zh", "en"


def load_model():
    try:
        model = json.loads(settings_file().with_name("model.json").read_text())
        if isinstance(model, str) and model in MODEL_NAMES and installed(model):
            return model
    except (ValueError, OSError):
        pass
    return SMALL


def styled(widget, name):
    widget.get_style_context().add_class(name)
    return widget


def icon(name, pixels=20):
    image = Gtk.Image.new_from_icon_name(name + "-symbolic", Gtk.IconSize.BUTTON)
    image.set_pixel_size(pixels)
    return image


def action_button(title, symbol, style, callback, icon_only=False):
    title = ui_text(title)
    button = styled(Gtk.Button(), style)
    button.set_image(icon(symbol))
    if icon_only:
        button.set_tooltip_text(title)
    else:
        button.set_label(title)
        button.set_always_show_image(True)
    button.get_accessible().set_name(title)
    button.connect("clicked", callback)
    return button


class TravelWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=ui_text("Being Bridge · 旅行口譯"))
        self.set_default_size(960, 620)
        self.set_name("travel")
        self.worker = self.speech = None
        self.phase = "paused"
        self.wanted = False
        self.generation = 0
        self.pair = load_pair()
        self.selected_model = load_model()
        self.loaded_asr = self.loaded_mt = None
        self.changing_model = self.speaking = self.resetting_voice = False
        self.system_load = Performance()
        self.flow = CaptionFlow()
        self.translation = self.spoken_language = ""
        self.build()
        self.apply_layout(load_layout())
        self.monitor = watch_layout(self.apply_layout)
        self.animation = GLib.timeout_add(38, self.paint_captions)
        self.metrics_timer = GLib.timeout_add(1000, self.refresh_metrics)
        self.connect("destroy", self.close_session)

    def build(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        root.set_margin_start(36)
        root.set_margin_end(36)
        root.set_margin_top(23)
        root.set_margin_bottom(23)
        self.add(root)
        head = Gtk.Box(spacing=14)
        root.pack_start(head, False, False, 0)
        mark = styled(Gtk.Box(), "mark")
        mark.set_size_request(52, 52)
        mark.set_valign(Gtk.Align.CENTER)
        mark.pack_start(icon("audio-input-microphone", 28), True, True, 0)
        head.pack_start(mark, False, False, 0)
        name = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        name.pack_start(styled(Gtk.Label(label="Being Bridge", xalign=0), "brand"), False, False, 0)
        name.pack_start(styled(Gtk.Label(label=ui_text("旅行口譯"), xalign=0), "title"), False, False, 0)
        head.pack_start(name, False, False, 0)
        for title, symbol, callback in (("關閉", "window-close", lambda _b: self.close()),
                                        ("字幕設定", "preferences-system", lambda _b: settings_dialog(self))):
            button = action_button(title, symbol, "utility", callback, icon_only=True)
            button.set_valign(Gtk.Align.CENTER)
            head.pack_end(button, False, False, 0)

        toolbar = Gtk.Box(spacing=14)
        root.pack_start(toolbar, False, False, 0)
        self.selectors = []
        for i, code in enumerate(self.pair):
            if i:
                swap = styled(Gtk.Button(label="⇄"), "arrow")
                swap.set_tooltip_text(ui_text("交換兩種語言"))
                swap.get_accessible().set_name(ui_text("交換兩種語言"))
                swap.connect("clicked", lambda _b: self.selectors[0].set_active_id(self.pair[1]))
                toolbar.pack_start(swap, False, False, 0)
            menu = Gtk.ComboBoxText()
            menu.set_size_request(152, -1)
            for lang, native in NAMES.items():
                menu.append(lang, native)
            menu.set_active_id(code)
            menu.get_accessible().set_name(ui_text(("第一種語言", "第二種語言")[i]))
            self.selectors.append(menu)
            toolbar.pack_start(menu, False, False, 0)
        for i, menu in enumerate(self.selectors):
            menu.connect("changed", self.change_pair, i)
        self.status = styled(Gtk.Label(xalign=1), "state")
        self.status.set_line_wrap(True)
        self.status.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.lamp = styled(Gtk.Label(label="●"), "lamp")
        toolbar.pack_end(self.status, False, True, 0)
        toolbar.pack_end(self.lamp, False, False, 0)

        panel = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True), "panel")
        root.pack_start(panel, True, True, 0)
        self.lines, self.tags, self.areas = [], [], []
        for title, role in (("原文", "source-row"), ("譯文", "target-row")):
            title = ui_text(title)
            row = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5), role)
            panel.add(row)
            heading = Gtk.Box(spacing=10)
            heading.set_margin_start(23)
            heading.set_margin_top(15)
            row.pack_start(heading, False, False, 0)
            rule = styled(Gtk.Box(), "row-rule")
            rule.set_size_request(4, 16)
            rule.set_valign(Gtk.Align.CENTER)
            heading.add(rule)
            heading.add(styled(Gtk.Label(label=title), "role"))
            tag = styled(Gtk.Label(), "tag")
            heading.add(tag)
            self.tags.append(tag)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.set_margin_start(24)
            scroll.set_margin_end(24)
            scroll.set_margin_bottom(19)
            row.pack_start(scroll, True, True, 0)
            area = Gtk.Alignment.new(0, .5, .90, 0)
            scroll.add(area)
            line = styled(Gtk.Label(xalign=0), "words")
            line.set_line_wrap(True)
            line.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            line.set_max_width_chars(1)  # 固定欄寬由視窗分配，避免長句把視窗撐寬。
            line.get_accessible().set_name(title)
            area.add(line)
            self.lines.append(line)
            self.areas.append(area)
        footer = Gtk.Box(spacing=12)
        root.pack_start(footer, False, False, 0)
        self.toggle = action_button("開始收音", "microphone-sensitivity-high", "primary", self.toggle_mic)
        footer.pack_start(self.toggle, False, False, 0)
        voice_label = Gtk.Label(label=ui_text("語音同傳"))
        self.voice_switch = Gtk.Switch()
        self.voice_switch.set_valign(Gtk.Align.CENTER)
        self.voice_switch.get_accessible().set_name(ui_text("語音同傳"))
        self.voice_switch.set_tooltip_text(ui_text("開啟後自動朗讀每句定稿，麥克風繼續收音"))
        self.voice_switch.connect("notify::active", self.change_voice)
        footer.pack_start(voice_label, False, False, 8)
        footer.pack_start(self.voice_switch, False, False, 0)
        self.replay = action_button("朗讀譯文", "audio-volume-high", "replay", self.read_aloud)
        self.replay.set_tooltip_text(ui_text("暫停收音後，朗讀最後一句譯文"))
        footer.pack_end(self.replay, False, False, 0)
        info = Gtk.Box(spacing=12)
        root.pack_start(info, False, False, 0)
        self.model_button = action_button("模型", "system-run", "model-picker", self.show_models)
        self.model_button.get_accessible().set_name(ui_text("查看及切換口譯模型"))
        info.pack_start(self.model_button, False, False, 0)
        self.metrics = styled(Gtk.Label(xalign=1), "metrics")
        self.metrics.set_tooltip_text(ui_text("全機 CPU、GPU 使用率與已用／總記憶體"))
        info.pack_end(self.metrics, False, False, 0)
        self.refresh_models()
        self.refresh_metrics()
        self.set_phase("paused", "已暫停收音")
        self.paint_captions()

    def refresh_metrics(self):
        self.metrics.set_text(self.system_load.sample().label())
        return GLib.SOURCE_CONTINUE

    def refresh_models(self):
        if self.changing_model:
            status = "模型切換中"
        elif self.loaded_mt and self.loaded_asr:
            status = f"{self.loaded_asr}  →  {MODEL_NAMES[self.loaded_mt]}"
        elif self.loaded_asr:
            status = f"{self.loaded_asr}  ·  正在載入 {MODEL_NAMES[self.selected_model]}"
        else:
            status = "待載入 · " + MODEL_NAMES[self.selected_model]
        self.model_button.set_label(ui_text(status))
        self.model_button.set_tooltip_text(ui_text("查看及切換口譯模型"))

    def show_models(self, _button):
        dialog = Gtk.Dialog(title=ui_text("口譯模型"), transient_for=self, modal=True)
        dialog.add_button(ui_text("取消"), Gtk.ResponseType.CANCEL)
        dialog.add_button(ui_text("套用"), Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(18)
        box.set_spacing(12)
        box.add(Gtk.Label(label=ui_text("語音辨識　" + (self.loaded_asr or ASR_NAME + "（待載入）")), xalign=0))
        box.add(Gtk.Label(label=ui_text("文字翻譯"), xalign=0))
        choices = Gtk.ComboBoxText()
        choices.get_accessible().set_name(ui_text("文字翻譯模型"))
        for key, hint in ((SMALL, "快速"), (ATOMIC, "35B，首句較慢")):
            if installed(key):
                choices.append(key, MODEL_NAMES[key] + "  ·  " + ui_text(hint))
        choices.set_active_id(self.selected_model)
        box.add(choices)
        box.add(Gtk.Label(label=ui_text("譯音合成　eSpeak NG（離線）"), xalign=0))
        dialog.show_all()
        response = dialog.run()
        model = choices.get_active_id()
        dialog.destroy()
        if response == Gtk.ResponseType.OK and model and model != self.selected_model:
            self.change_model(model)

    def change_model(self, model):
        if not installed(model):
            self.status.set_text(ui_text("所選模型未安裝"))
            return
        self.selected_model = model
        try:
            save_preference(settings_file().with_name("model.json"), model)
        except OSError:
            self.status.set_text(ui_text("無法儲存模型選擇"))
        self.stop_speech()
        self.speaking = False
        self.flow.abandon_drafts()
        if self.worker:
            self.changing_model = True
            self.set_phase("switching", "正在切換模型")
            if self.worker.poll() is None:
                self.worker.terminate()
        elif self.wanted:
            self.start_listening()
        self.refresh_models()

    def change_voice(self, _switch, _property):
        if self.resetting_voice:
            return
        self.stop_speech()
        self.speaking = False
        if self.phase in ("loading", "listening"):
            self.stop_listening("正在切換語音模式")

    def listening_message(self):
        if self.speaking:
            return ui_text("收音中 · 朗讀譯文")
        if set(self.pair) == MANDARIN:
            return ui_text("收音中 · 下排為目標語言")
        return "收音中"

    def apply_layout(self, layout):
        for area in self.areas:
            area.set(layout["x"] / 100, layout["y"] / 100, .90, 0)
        for line, size in zip(self.lines, (32, 42)):
            font = Pango.FontDescription.from_string("Noto Sans CJK TC Medium")
            font.set_absolute_size(size * layout["scale"] / 100 * Pango.SCALE)
            line.override_font(font)

    def paint_captions(self):
        before = self.flow.previous
        self.flow.tick(time.monotonic())
        for i, (line, value) in enumerate(zip(self.lines, self.flow.lines)):
            text = value or ui_text(("等待語音…", "等待譯文…")[i])
            if line.get_text() != text:
                line.set_text(text)
                style = line.get_style_context()
                (style.remove_class if value else style.add_class)("empty")
            tag = NAMES.get(self.flow.direction[i], "")
            if self.tags[i].get_text() != tag:
                self.tags[i].set_text(tag)
        if self.flow.previous is not before and self.flow.previous:
            _, (_, self.translation), (_, self.spoken_language) = self.flow.previous
            self.replay.set_sensitive(self.phase == "paused" and bool(self.translation))
        return GLib.SOURCE_CONTINUE

    def set_phase(self, phase, message):
        self.phase = phase
        self.status.set_text(ui_text(message))
        style = self.lamp.get_style_context()
        for key, enabled in (("live", phase == "listening"), ("notice", phase == "error")):
            (style.add_class if enabled else style.remove_class)(key)
        active = phase in ("loading", "listening")
        title = ui_text("暫停收音" if active else "繼續收音")
        self.toggle.set_label(title)
        self.toggle.get_accessible().set_name(title)
        self.toggle.set_image(icon("media-playback-pause" if active else "audio-input-microphone"))
        self.toggle.set_sensitive(phase not in ("stopping", "switching"))
        self.replay.set_sensitive(phase == "paused" and bool(self.translation))

    def stop_speech(self):
        if self.speech and self.speech.poll() is None:
            try:
                os.killpg(self.speech.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            self.speech.wait()
        self.speech = None

    def read_aloud(self, _button):
        if self.phase != "paused" or not self.translation:
            return
        self.stop_speech()
        try:
            self.speech = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("travel_speech.py")),
                                            self.spoken_language], stdin=subprocess.PIPE, start_new_session=True)
            self.speech.stdin.write(self.translation.encode())
            self.speech.stdin.close()
        except OSError:
            self.status.set_text(ui_text("掌機朗讀暫時無法使用"))

    def change_pair(self, menu, side):
        selected = menu.get_active_id()
        if not selected or selected == self.pair[side]:
            return
        pair = list(self.pair)
        if selected == pair[1 - side]:
            pair.reverse()
        else:
            pair[side] = selected
        self.pair = tuple(pair)
        for widget, code in zip(self.selectors, pair):
            widget.set_active_id(code)
        self.stop_speech()
        self.flow = CaptionFlow()
        self.translation = ""
        self.replay.set_sensitive(False)
        if self.phase in ("listening", "loading"):
            self.stop_listening("正在切換語言")
        try:
            save_preference(settings_file().with_name("languages.json"), pair)
        except OSError:
            self.status.set_text(ui_text("語言已選取，設定無法儲存"))

    def toggle_mic(self, _button):
        if self.phase in ("listening", "loading"):
            self.wanted = False
            self.stop_listening("正在完成最後一句")
        elif self.phase not in ("stopping", "switching"):
            self.start_listening()

    def write_command(self, command):
        if self.worker and self.worker.poll() is None:
            try:
                self.worker.stdin.write(command + "\n")
                self.worker.stdin.flush()
                return True
            except (BrokenPipeError, ValueError):
                pass
        return False

    def stop_listening(self, message):
        if self.write_command("stop"):
            self.set_phase("stopping", message)

    def start_listening(self):
        self.stop_speech()
        self.wanted = True
        # 舊程序中斷時可能永遠等不到最後一份定稿。
        self.flow.abandon_drafts()
        self.generation += 1
        self.session_pair = self.pair
        self.voice_failure = ""
        self.set_phase("loading", "正在準備麥克風")
        voice = self.voice_switch.get_active()
        if self.write_command("start " + " ".join(self.pair) + (" voice" if voice else "")):
            return
        try:
            command = [sys.executable, "-B", str(Path(__file__).with_name("travel_engine.py")),
                       "--session", "--model", self.selected_model, *self.pair]
            if voice:
                command.append("--voice")
            worker = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        except OSError:
            self.wanted = False
            self.set_phase("error", "無法啟動掌機口譯")
            return
        self.worker = worker

        def receive():
            try:
                for line in worker.stdout:
                    GLib.idle_add(self.update, worker, json.loads(line))
            finally:
                worker.stdout.close()
                code = worker.wait()
                worker.stdin.close()
                GLib.idle_add(self.update, worker, {"event": "exit", "code": code})
        threading.Thread(target=receive, daemon=True).start()

    def update(self, worker, event):
        if worker is not self.worker:
            return
        kind = event["event"]
        text = event.get("text", "")
        if self.changing_model and kind != "exit":
            return
        if kind == "exit":
            self.flow.abandon_drafts()
            self.worker = None
            self.loaded_asr = self.loaded_mt = None
            switching, self.changing_model = self.changing_model, False
            self.refresh_models()
            if switching:
                self.set_phase("paused", "已切換模型")
                if self.wanted:
                    self.start_listening()
                return
            self.wanted = False
            if self.phase != "error":
                self.set_phase("error", "麥克風或口譯服務已中斷")
        elif kind == "models":
            self.loaded_asr, self.loaded_mt = event["asr"], event["mt"]
            self.refresh_models()
        elif kind == "voice_unavailable":
            self.resetting_voice = True
            self.voice_switch.set_active(False)
            self.resetting_voice = False
            self.voice_failure = text
            self.status.set_text(ui_text(text))
        elif kind == "voice_notice":
            self.status.set_text(ui_text(text))
        elif kind in ("spoken", "speaking"):
            self.speaking = kind == "speaking" and self.voice_switch.get_active()
            if self.phase == "listening":
                self.status.set_text(self.listening_message())
        elif kind == "idle":
            self.speaking = False
            self.set_phase("paused", text)
            if self.wanted:
                self.start_listening()
        elif kind == "error":
            self.flow.abandon_drafts()
            self.wanted = False
            self.set_phase("error", text)
        elif kind == "warning":
            self.wanted = False
            self.set_phase("stopping", text)
        elif kind == "listening" and self.phase == "loading":
            self.set_phase("listening", self.voice_failure or self.listening_message())
        elif kind == "status" and self.phase == "loading":
            self.status.set_text(ui_text(text))
        elif kind in ("discard", "caption", "untranslated") and self.session_pair == self.pair:
            key = self.generation, event["id"]
            if kind == "discard":
                self.flow.discard(key)
                if self.phase == "listening":
                    self.status.set_text(ui_text(text))
            else:
                if kind == "untranslated":
                    self.status.set_text(ui_text(text))
                    event = dict(event, text="", final=True)
                elif self.phase == "listening" and self.status.get_text() != self.listening_message():
                    self.status.set_text(self.listening_message())
                self.flow.submit(key, event)

    def close_session(self, _window):
        GLib.source_remove(self.animation)
        GLib.source_remove(self.metrics_timer)
        self.monitor.cancel()
        self.stop_speech()
        worker, self.worker = self.worker, None
        if worker and worker.poll() is None:
            try:
                os.killpg(worker.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def run():
    app = Gtk.Application(application_id="local.beingbridge.Travel", flags=Gio.ApplicationFlags.FLAGS_NONE)

    def activate(application):
        window = application.get_active_window()
        if window is None:
            theme = Gtk.CssProvider()
            theme.load_from_path(str(Path(__file__).with_name("travel.css")))
            Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), theme,
                                                     Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window = TravelWindow(application)
            window.fullscreen()
            window.show_all()
            window.start_listening()
        window.present()
    app.connect("activate", activate)
    return app.run(["being-bridge-travel"])
