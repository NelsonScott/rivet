/* QA only (app/qa-e2e.sh loads it into its nested headless shell, nothing installs it): what a person does to
 * the window from the outside. The mouse is a virtual device of the compositor, so its events take the path of a
 * real one (shell, Wayland, GTK, WebKit). Driven by app/qa/hands.py over the private session bus. */
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const IFACE = `<node><interface name="xyz.scottnelson.RivetHands">
  <method name="Frame"><arg type="s" direction="out"/></method>
  <method name="Pointer"><arg type="d" direction="in"/><arg type="d" direction="in"/></method>
  <method name="Button"><arg type="b" direction="in"/></method>
  <method name="Wheel"><arg type="i" direction="in"/></method>
  <method name="Window"><arg type="s" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Watch"><arg type="d" direction="in"/><arg type="d" direction="in"/><arg type="i" direction="in"/><arg type="s" direction="out"/></method>
  <method name="Snap"><arg type="s" direction="in"/><arg type="b" direction="out"/></method>
</interface></node>`;

const wait = (ms) => new Promise(r => GLib.timeout_add(GLib.PRIORITY_HIGH, ms, () => { r(); return GLib.SOURCE_REMOVE; }));

export default class extends Extension {
    enable() {
        const backend = global.stage.get_context?.().get_backend() ?? Clutter.get_default_backend();      // GNOME 48+ has it on the stage
        this._mouse = backend.get_default_seat().create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, '/xyz/scottnelson/RivetHands');
        Main.sessionMode.hasOverview = false;            // the shell would start in the overview, over the window
        Main.layoutManager.connectObject('startup-complete', () => { Main.overview.hide(); console.log('[hands] ready'); }, this);
    }

    disable() {
        Main.layoutManager.disconnectObject(this);
        this._dbus.unexport();
        this._dbus = this._mouse = null;
    }

    // Rivet's own window (a dialog of it has a parent), also while it is hidden or unmapped: null then
    _win() {
        return global.get_window_actors().map(a => a.meta_window)
            .filter(w => w.get_window_type() === Meta.WindowType.NORMAL && !w.get_transient_for()).pop() ?? null;
    }

    Frame() {
        const w = this._win();
        if (!w) return '{}';
        const r = w.get_frame_rect();
        return JSON.stringify({x: r.x, y: r.y, w: r.width, h: r.height, max: w.is_maximized?.() ?? w.get_maximized() === 3, focus: w.has_focus()});
    }

    // in small steps, as a hand does it: one big jump sets off the hot corner
    async PointerAsync([x, y], invocation) {
        for (let i = 12; i > 0; i--) {
            const [px, py] = global.get_pointer();
            this._mouse.notify_relative_motion(GLib.get_monotonic_time(), (x - px) / i, (y - py) / i);
            await wait(6);
        }
        // on a busy computer the motions arrive later than they are sent: wait until it stands still, then correct
        let at = [-1, -1];
        for (let i = 0; i < 60; i++) {
            const was = at;
            await wait(15);
            at = global.get_pointer().slice(0, 2);
            if (at[0] !== was[0] || at[1] !== was[1]) continue;
            if (Math.abs(at[0] - x) < 2 && Math.abs(at[1] - y) < 2) { invocation.return_value(null); return; }
            this._mouse.notify_relative_motion(GLib.get_monotonic_time(), x - at[0], y - at[1]);
            await wait(15);
            at = [-1, -1];
        }
        invocation.return_error_literal(Gio.DBusError.quark(), Gio.DBusError.FAILED, `the pointer is at ${at}, not ${x},${y}`);
    }

    Button(down) {
        this._mouse.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, down ? Clutter.ButtonState.PRESSED : Clutter.ButtonState.RELEASED);
    }

    Wheel(n) {
        for (let i = 0; i < Math.abs(n); i++)
            this._mouse.notify_discrete_scroll(GLib.get_monotonic_time(), n > 0 ? Clutter.ScrollDirection.DOWN : Clutter.ScrollDirection.UP, Clutter.ScrollSource.WHEEL);
    }

    Window(what, w, h) {
        const win = this._win();
        if (!win) return;
        if (what === 'resize') win.move_resize_frame(true, 40, 50, w, h);
        else if (what === 'move') win.move_frame(true, w, h);
        else if (what === 'maximize') win.maximize();
        else if (what === 'unmaximize') win.unmaximize();
        else if (what === 'close') win.delete(global.get_current_time());
        else if (what === 'focus') win.activate(global.get_current_time());
    }

    // The colour of one pixel of the screen, now; then how long until it is another one. On the glass, not in the page.
    async WatchAsync([x, y, ms], invocation) {
        const shot = new Shell.Screenshot(), t0 = GLib.get_monotonic_time();
        const pick = async () => { const [c] = await shot.pick_color(x, y); return c.to_string(); };
        let first = null, now = null;
        if (x < 0 || y < 0 || x >= global.stage.width || y >= global.stage.height) {      // the shell would crash
            invocation.return_error_literal(Gio.DBusError.quark(), Gio.DBusError.INVALID_ARGS, `${x},${y} is not on the screen`);
            return;
        }
        try {
            first = await pick();
            invocation.return_value(new GLib.Variant('(s)', [first]));       // the caller presses now
            if (ms <= 0) return;                 // only asked for the colour: nothing to report later
            for (;;) {
                now = await pick();
                const t = (GLib.get_monotonic_time() - t0) / 1000;
                if (now !== first || t > ms) { this._seen = {at: GLib.get_monotonic_time(), first, now, changed: now !== first}; break; }
                await wait(8);
            }
        } catch (e) {
            console.error('[hands] watch: ' + e);
            this._seen = {at: 0, first, now, changed: false, error: String(e)};
        }
        console.log('[hands] watched ' + JSON.stringify(this._seen));
    }

    async SnapAsync([path], invocation) {
        let ok = false;
        try {
            const out = Gio.File.new_for_path(path).replace(null, false, Gio.FileCreateFlags.NONE, null);
            await new Shell.Screenshot().screenshot(false, out);
            out.close(null);
            ok = true;
        } catch (e) { console.error('[hands] snap: ' + e); }
        invocation.return_value(new GLib.Variant('(b)', [ok]));
    }
}
