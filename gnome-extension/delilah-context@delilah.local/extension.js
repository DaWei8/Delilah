// Exposes focused window metadata, notification clearing and "bring this app forward" on the
// session bus for Delilah. (On Wayland only the shell may focus another app's window.)
import Gio from 'gi://Gio';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const IFACE = `<node>
  <interface name="org.delilah.Context">
    <method name="FocusedWindow"><arg type="s" direction="out" name="json"/></method>
    <method name="ClearNotifications"><arg type="u" direction="out" name="count"/></method>
    <method name="DismissBanner"><arg type="b" direction="out" name="hidden"/></method>
    <method name="ActivateNotification">
      <arg type="s" direction="in" name="app"/>
      <arg type="s" direction="in" name="summary"/>
      <arg type="s" direction="in" name="body"/>
      <arg type="b" direction="out" name="activated"/>
    </method>
    <method name="ActivateWindow">
      <arg type="u" direction="in" name="pid"/>
      <arg type="s" direction="in" name="app"/>
      <arg type="s" direction="in" name="title_hint"/>
      <arg type="s" direction="out" name="title"/>
    </method>
  </interface>
</node>`;

export default class DelilahContextExtension extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
        this._dbus.export(Gio.DBus.session, '/org/delilah/Context');
        this._owner = Gio.bus_own_name_on_connection(
            Gio.DBus.session, 'org.delilah.Context', Gio.BusNameOwnerFlags.NONE, null, null);
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
        if (this._owner)
            Gio.bus_unown_name(this._owner);
        this._owner = 0;
    }

    FocusedWindow() {
        const w = global.display.get_focus_window();
        if (!w)
            return '{}';
        return JSON.stringify({
            title: w.get_title() ?? '',
            wm_class: w.get_wm_class() ?? '',
            app_id: w.get_gtk_application_id() ?? '',
            pid: w.get_pid(),
        });
    }

    ClearNotifications() {
        let cleared = 0;
        const sources = Main.messageTray?.getSources?.() ?? [];
        for (const source of [...sources]) {
            const notifs = source.notifications ? [...source.notifications] : [];
            cleared += notifs.length;
            for (const n of notifs)
                n.destroy();
            source.destroy();
        }
        return cleared;
    }

    DismissBanner() {
        try {
            if (Main.messageTray?._banner) {
                Main.messageTray._hideNotification?.(true);
                return true;
            }
        } catch (_e) {}
        return false;
    }

    ActivateNotification(app, summary, body) {
        try {
            const wantApp = (app || '').toLowerCase();
            const wantSum = (summary || '').toLowerCase();
            const wantBody = (body || '').toLowerCase().slice(0, 60);
            const sources = Main.messageTray?.getSources?.() ?? [];
            let best = null;
            let bestScore = 0;
            for (const src of sources) {
                const sTitle = (src.title ?? '').toLowerCase();
                for (const n of (src.notifications ?? [])) {
                    const nTitle = (n.title ?? '').toLowerCase();
                    const nBody = (n.bannerBodyText ?? n.body ?? '').toLowerCase();
                    let sc = 0;
                    if (wantSum && (nTitle === wantSum || sTitle === wantSum))
                        sc += 4;
                    else if (wantSum && (nTitle.includes(wantSum) || sTitle.includes(wantSum)))
                        sc += 2;
                    if (wantBody && nBody.includes(wantBody))
                        sc += 4;
                    if (wantApp && sTitle.includes(wantApp))
                        sc += 2;
                    if (sc > bestScore) {
                        bestScore = sc;
                        best = n;
                    }
                }
            }
            if (best && bestScore >= 3) {
                best.activate();
                return true;
            }
        } catch (_e) {}
        return false;
    }

    // Bring forward the window of a process (pid) or app (wm_class / app id contains `app`),
    // preferring the one whose title contains `title_hint` (e.g. the song or video playing).
    // Returns the activated window's title, or '' if none matched.
    ActivateWindow(pid, app, titleHint) {
        const want = (app || '').toLowerCase();
        const hint = (titleHint || '').toLowerCase().slice(0, 40);
        const wins = global.display.list_all_windows().filter(w => {
            if (w.skip_taskbar || w.get_window_type() !== 0)   // 0 = NORMAL
                return false;
            if (pid && w.get_pid() === pid)
                return true;
            const ids = `${w.get_wm_class() ?? ''} ${w.get_gtk_application_id() ?? ''} ${w.get_sandboxed_app_id?.() ?? ''}`.toLowerCase();
            return want && ids.includes(want);
        });
        if (!wins.length)
            return '';
        const score = w => (hint && (w.get_title() ?? '').toLowerCase().includes(hint) ? 2 : 0) + (w.minimized ? 0 : 1);
        wins.sort((a, b) => score(b) - score(a) || b.get_user_time() - a.get_user_time());
        const w = wins[0];
        Main.activateWindow(w, global.get_current_time());
        return w.get_title() ?? '';
    }
}
