"""觸控與方向鍵都能操作的掌機字幕設定。"""
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from deck_layout import DEFAULTS, load_layout, save_layout
from deck_overlay import draw_lines
from travel_languages import ui_text


def settings_dialog(parent=None):
    dialog = Gtk.Dialog(title=ui_text("Being Bridge · 字幕設定"), transient_for=parent)
    dialog.add_button(ui_text("完成"), Gtk.ResponseType.CLOSE)
    box = dialog.get_content_area()
    box.set_border_width(16)
    box.set_spacing(8)
    box.set_orientation(Gtk.Orientation.VERTICAL)
    placement = load_layout()
    sample = {"current": ["Where is the station?", ui_text("車站在哪裡？")], "original": True, "size": 30}
    preview = Gtk.DrawingArea()
    preview.set_size_request(480, 260)
    preview.get_accessible().set_name(ui_text("字幕位置預覽"))

    def paint(area, cr):
        cr.set_source_rgb(.08, .11, .15)
        cr.paint()
        draw_lines(cr, area.get_allocated_width(), area.get_allocated_height(), sample, placement)
        return True

    preview.connect("draw", paint)
    box.pack_start(preview, True, True, 0)
    box.add(Gtk.Label(label=ui_text("點選或拖動預覽，可移動字幕。")))
    grid = Gtk.Grid(column_spacing=14, row_spacing=5)
    box.add(grid)
    sliders = {}
    pending = None
    error = Gtk.Label()
    box.add(error)

    def save():
        nonlocal pending
        pending = None
        try:
            save_layout(placement)
            error.set_text("")
        except OSError:
            error.set_text(ui_text("無法儲存掌機字幕設定。"))
        return GLib.SOURCE_REMOVE

    def change(slider, key):
        nonlocal pending
        placement[key] = round(slider.get_value())
        preview.queue_draw()
        if pending is not None:
            GLib.source_remove(pending)
        pending = GLib.timeout_add(100, save)

    for row, (key, title, low, high) in enumerate((
        ("scale", "字體大小", 60, 180), ("x", "水平位置", 0, 100), ("y", "垂直位置", 0, 100)
    )):
        title = ui_text(title)
        grid.attach(Gtk.Label(label=title, xalign=0), 0, row, 1, 1)
        slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 1)
        slider.set_value_pos(Gtk.PositionType.RIGHT)
        slider.set_digits(0)
        slider.set_size_request(-1, 40)
        slider.set_hexpand(True)
        slider.set_value(placement[key])
        slider.get_accessible().set_name(title)
        slider.connect("format-value", lambda _s, value: f"{value:.0f}%")
        slider.connect("value-changed", change, key)
        grid.attach(slider, 1, row, 1, 1)
        sliders[key] = slider

    def place(area, event):
        if event.type == Gdk.EventType.MOTION_NOTIFY and not event.state & Gdk.ModifierType.BUTTON1_MASK:
            return False
        for key, coordinate, extent in (("x", event.x, area.get_allocated_width()),
                                        ("y", event.y, area.get_allocated_height())):
            sliders[key].set_value(round(100 * coordinate / extent))
        return True

    preview.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON1_MOTION_MASK)
    preview.connect("button-press-event", place)
    preview.connect("motion-notify-event", place)
    reset = Gtk.Button(label=ui_text("還原預設"))

    def reset_layout(_button):
        for key, slider in sliders.items():
            slider.set_value(DEFAULTS[key])

    reset.connect("clicked", reset_layout)
    box.add(reset)
    dialog.show_all()
    dialog.run()
    if pending is not None:
        GLib.source_remove(pending)
        save()
    dialog.destroy()
