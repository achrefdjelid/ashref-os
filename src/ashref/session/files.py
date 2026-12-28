"""Answers the desktop portal when a program wants a file chosen or a place to save named (org.freedesktop.impl.portal.FileChooser).

The portal asks for this service as soon as the desktop starts, and does without it for the whole session where it doesn't come. So it is
small and there at once; the window itself (ashref.apps.picker) and the toolkit are loaded when the first program asks for one.
"""
from __future__ import annotations

import logging
import sys

from gi.repository import Gio, GLib

NAME, PATH, IFACE = "org.freedesktop.impl.portal.desktop.ashref", "/org/freedesktop/portal/desktop", "org.freedesktop.impl.portal.FileChooser"
ASK = "".join(f'<method name="{m}"><arg type="o" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/>'
              '<arg type="a{sv}" direction="in"/><arg type="u" direction="out"/><arg type="a{sv}" direction="out"/></method>' for m in ("OpenFile", "SaveFile", "SaveFiles"))
XML = f'<node><interface name="{IFACE}">{ASK}</interface></node>'
REQUEST = '<node><interface name="org.freedesktop.impl.portal.Request"><method name="Close"/></interface></node>'
IDLE = 90           # seconds after the last window until it ends by itself; the bus starts it again when it is needed


class Door:
    def __init__(self):
        self.loop, self.windows, self.open, self.timer = GLib.MainLoop(), None, 0, 0
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.bus.register_object(PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self.called, None, None)
        Gio.bus_own_name_on_connection(self.bus, NAME, Gio.BusNameOwnerFlags.NONE, None, lambda *_: self.loop.quit())
        self.rest()

    def rest(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add_seconds(IDLE, lambda: self.loop.quit() or False) if not self.open else 0

    def called(self, bus, _sender, _path, _iface, method, args, call):
        handle, _app, parent, title, options = args.unpack()
        door = []

        def answer(code, out):
            for d in door:
                bus.unregister_object(d)
            self.open -= 1
            self.rest()
            call.return_value(GLib.Variant("(ua{sv})", (code, out)))

        self.open += 1
        self.rest()
        try:
            if not self.windows:
                from ..apps.picker import Windows
                self.windows = Windows()
                self.windows.register(None)
            close = self.windows.ask(method, parent, title, options, answer)
        except Exception as e:                           # the program gets its answer, and the next one a fresh start
            logging.exception("no window for files")
            call.return_dbus_error("org.freedesktop.portal.Error.Failed", str(e) or type(e).__name__)
            GLib.timeout_add(200, lambda: self.loop.quit() or False)
            return

        def closed(_bus, _sender, _path, _iface, _method, _args, reply):
            reply.return_value(None)
            close()
        door.append(bus.register_object(handle, Gio.DBusNodeInfo.new_for_xml(REQUEST).interfaces[0], closed, None, None))


def main() -> int:
    Door().loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
