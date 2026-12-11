"""SteamOS 字幕視窗，使用系統 GTK、Gamescope 外部圖層和空的輸入區域。"""
import json
import os
import subprocess

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk, Pango, PangoCairo

from deck_layout import load_layout, settings_file


def watch_layout(changed):
    path = settings_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    monitor = Gio.File.new_for_path(str(path.parent)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)

    def on_change(_monitor, source, destination, _event):
        if any(f and f.get_basename() == path.name for f in (source, destination)):
            changed(load_layout())

    monitor.connect("changed", on_change)
    return monitor


def draw_lines(cr, width, height, state, placement):
    current = state.get("current", [])
    rows = [(s, .82, 1) for s in state.get("previous", [])]
    rows += [(s, .90 if i == 0 and state.get("original") else 1,
              2 if len(current) < 3 else 1) for i, s in enumerate(current)]
    if not rows:
        return
    units = sum(ratio * count * 1.38 for _, ratio, count in rows)
    base = min(height * .89 / units, state.get("size", 23) * height / 800 * placement["scale"] / 100)
    left, available = width * .09, width * .82
    upper = height * .05 + base * units
    bottom = upper + (height * .95 - upper) * placement["y"] / 100
    for text, ratio, max_lines in reversed(rows):
        size = base * ratio
        layout = PangoCairo.create_layout(cr)
        font = Pango.FontDescription.from_string("Sans Bold")
        font.set_absolute_size(size * Pango.SCALE)
        layout.set_font_description(font)
        layout.set_width(int(available * Pango.SCALE))
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_text(text, -1)
        line_height = size * 1.38
        for i, line in enumerate(reversed(layout.get_lines_readonly()[-max_lines:])):
            _, bounds = line.get_pixel_extents()
            x = left + max(0, available - bounds.width) * placement["x"] / 100 - bounds.x
            cr.move_to(x, bottom - i * line_height)
            PangoCairo.layout_line_path(cr, line)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.set_line_width(max(height / 400, size / 7))
            cr.set_source_rgba(0, 0, 0, .95)
            cr.stroke_preserve()
            cr.set_source_rgb(1, 1, 1)
            cr.fill()
        bottom -= line_height * max_lines


def show():
    if not Gtk.init_check()[0]:
        raise RuntimeError("無法連接 Steam Deck 的顯示工作階段。")
    window = Gtk.Window(type=Gtk.WindowType.POPUP)
    window.set_title("Being Bridge · Deck 字幕")
    window.set_accept_focus(False)
    window.set_focus_on_map(False)
    window.set_skip_taskbar_hint(True)
    window.set_skip_pager_hint(True)
    window.set_keep_above(True)
    window.set_app_paintable(True)
    screen = window.get_screen()
    visual = screen.get_rgba_visual()
    if not visual:
        raise RuntimeError("此顯示器沒有透明字幕所需的圖層。")
    window.set_visual(visual)
    monitor = screen.get_display().get_primary_monitor() or screen.get_display().get_monitor(0)
    rect = monitor.get_geometry()
    width, height = rect.width, rect.height
    window.set_default_size(width, height)
    window.move(rect.x, rect.y)
    state = {}
    placement = load_layout()

    def reposition(layout):
        nonlocal placement
        placement = layout
        window.queue_draw()

    monitor_changes = watch_layout(reposition)


    def draw(_window, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        draw_lines(cr, width, height, state, placement)
        return True

    window.connect("draw", draw)
    window.realize()
    native = window.get_window()
    native.set_pass_through(True)
    native.input_shape_combine_region(cairo.Region(), 0, 0)
    xid = GdkX11.X11Window.get_xid(native)
    subprocess.run(["xprop", "-id", str(xid), "-f", "GAMESCOPE_EXTERNAL_OVERLAY",
                    "32c", "-set", "GAMESCOPE_EXTERNAL_OVERLAY", "1"], check=True)
    first_frame = True
    connection_timer = None

    def clear_connection_notice():
        nonlocal connection_timer
        connection_timer = None
        state.clear()
        window.get_accessible().set_description("")
        window.hide()
        return GLib.SOURCE_REMOVE

    buf = bytearray()
    def receive(_fd, condition):
        nonlocal first_frame, connection_timer
        chunk = os.read(0, 65536)
        if not chunk:
            Gtk.main_quit()
            return False
        buf.extend(chunk)
        if len(buf) > 262144:
            Gtk.main_quit()
            return False
        *records, tail = buf.split(b"\n")
        buf[:] = tail
        if records:
            try:
                msg = json.loads(records[-1])
                if not all(isinstance(msg[k], list) and len(msg[k]) <= 3 and
                           all(isinstance(x, str) for x in msg[k]) for k in ("current", "previous")):
                    raise ValueError("字幕格式錯誤")
            except (ValueError, KeyError, TypeError):
                Gtk.main_quit()
                return False
            has_text = any(msg["previous"] + msg["current"])
            if first_frame and not has_text:
                msg = {"current": ["Deck 字幕已連線"], "previous": [], "size": msg.get("size", 23)}
                connection_timer = GLib.timeout_add(4000, clear_connection_notice)
            elif connection_timer is not None:
                if not has_text:
                    return True
                GLib.source_remove(connection_timer)
                connection_timer = None
            first_frame = False
            state.clear()
            state.update(msg)
            text = "\n".join(x for x in state["previous"] + state["current"] if x)
            window.get_accessible().set_description(text)
            if text:
                window.show()
                window.queue_draw()
            else:
                window.hide()
        return True
    GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, receive)
    Gtk.main()
    monitor_changes.cancel()
    window.destroy()
    return 0
