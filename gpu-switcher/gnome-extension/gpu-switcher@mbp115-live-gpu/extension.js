/* SPDX-License-Identifier: GPL-2.0-only */
/* extension.js — Minimal Live Dual-GPU Quick Settings Switcher (GNOME 50/51)
 *
 * Tested on MacBookPro11,5 with apple-gmux-mbp115 DKMS (true zero-reboot switching):
 *   - Auto  (auto):       Intel idle (dGPU Off 0W) · wakes dGPU live on demand
 *   - Intel (integrated): Forces dGPU Off (0W) · max battery
 *   - dGPU  (discrete):   Wakes dGPU live + DRI_PRIME default for new apps
 */

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as QuickSettings from 'resource:///org/gnome/shell/ui/quickSettings.js';

const QuickSettingsMenu = Main.panel.statusArea.quickSettings;

const RUN_DIR = `${GLib.get_user_runtime_dir()}/mbp-gpu`;
const STATUS_PATH = `${RUN_DIR}/status.json`;
const SOCK_PATH = `${RUN_DIR}/ctl.sock`;
const INSTALL_SCRIPT = `${GLib.get_home_dir()}/.local/share/gpu-switcher/install.sh`;

const MODE_ORDER = ['auto', 'integrated', 'discrete'];
const MODE_META = {
    auto:       {title: 'Auto',  short: 'Auto',  hint: 'Hybrid'},
    integrated: {title: 'Intel', short: 'Intel', hint: '0W'},
    discrete:   {title: 'dGPU',  short: 'AMD',   hint: '3D'},
};

const TERMINAL_CANDIDATES = [
    ['ptyxis', '--', 'bash', '-lc'],
    ['gnome-terminal', '--', 'bash', '-lc'],
    ['ghostty', '-e', 'bash', '-lc'],
    ['alacritty', '-e', 'bash', '-lc'],
    ['kitty', 'bash', '-lc'],
    ['konsole', '-e', 'bash', '-lc'],
];

function createModeItem(mode, onActivate) {
    const meta = MODE_META[mode];
    const item = new PopupMenu.PopupBaseMenuItem({activate: true});

    const title = new St.Label({
        text: meta.title,
        x_expand: true,
        y_align: Clutter.ActorAlign.CENTER,
    });
    const hint = new St.Label({
        text: meta.hint,
        style_class: 'gpu-mode-hint',
        y_align: Clutter.ActorAlign.CENTER,
    });
    const check = new St.Icon({
        icon_name: 'object-select-symbolic',
        style_class: 'system-status-icon',
        visible: false,
    });

    item.add_child(title);
    item.add_child(hint);
    item.add_child(check);
    item.connect('activate', () => onActivate(mode));
    return {item, title, check, hint};
}

const GpuMenuToggle = GObject.registerClass(
class GpuMenuToggle extends QuickSettings.QuickMenuToggle {
    _init(icon) {
        super._init({
            title: 'GPU',
            subtitle: 'Auto',
            gicon: icon,
            toggleMode: false,
            menuEnabled: true,
        });

        this._icon = icon;
        this._status = null;
        this._busy = false;
        this._pollId = 0;
        this._monitor = null;
        this._statusFile = Gio.File.new_for_path(STATUS_PATH);

        this.menu.setHeader(this._icon, 'GPU', 'Intel iGPU');

        this._modeItems = {};
        for (const mode of MODE_ORDER) {
            const entry = createModeItem(mode, m => this._selectMode(m, false));
            this._modeItems[mode] = entry;
            this.menu.addMenuItem(entry.item);
        }

        // Single compact status line
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._statusItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
            style_class: 'gpu-status-line',
        });
        this._statusLabel = new St.Label({
            text: 'dGPU Off · 0W',
            x_expand: true,
        });
        this._statusItem.add_child(this._statusLabel);
        this.menu.addMenuItem(this._statusItem);

        // Force power off (shown ONLY if a switch was blocked by busy app / display)
        this._forceOffItem = new PopupMenu.PopupMenuItem('Force Power Off dGPU');
        this._forceOffItem.visible = false;
        this._forceOffItem.connect('activate', () => {
            this._setBusy(true, 'Stopping…');
            this._sendCommand({cmd: 'dgpu-off', force: true}, () => {
                this._setBusy(false);
                this._forceOffItem.visible = false;
            });
        });
        this.menu.addMenuItem(this._forceOffItem);

        // Install helper item (hidden once installed)
        this._installItem = new PopupMenu.PopupMenuItem('Install Root Helper…');
        this._installItem.visible = false;
        this._installItem.connect('activate', () => this._openInstaller());
        this.menu.addMenuItem(this._installItem);

        // Collapsed "Options" submenu
        this._optionsSub = new PopupMenu.PopupSubMenuMenuItem('Options', false, {});
        this._suppressSwitches = false;

        this._swWakeAcPerf = new PopupMenu.PopupSwitchMenuItem('Wake on AC + Performance', false);
        this._swWakeAcPerf.activate = function () { this.toggle(); };
        this._swWakeAcPerf.connect('toggled', item => {
            if (this._suppressSwitches)
                return;
            this._sendCommand({cmd: 'set-option', key: 'auto_wake_on_ac_performance', value: item.state});
        });
        this._optionsSub.menu.addMenuItem(this._swWakeAcPerf);

        this._swDpmHighAc = new PopupMenu.PopupSwitchMenuItem('High DPM on AC', false);
        this._swDpmHighAc.activate = function () { this.toggle(); };
        this._swDpmHighAc.connect('toggled', item => {
            if (this._suppressSwitches)
                return;
            this._sendCommand({cmd: 'set-option', key: 'dpm_high_on_ac', value: item.state});
        });
        this._optionsSub.menu.addMenuItem(this._swDpmHighAc);

        const checkDispItem = new PopupMenu.PopupMenuItem('Check External Displays');
        checkDispItem.connect('activate', () => {
            this._setBusy(true, 'Checking…');
            this._sendCommand({cmd: 'check-displays'}, resp => {
                this._setBusy(false);
                if (!resp)
                    return;
                const ext = Array.isArray(resp.external_displays) ? resp.external_displays : [];
                if (ext.length)
                    Main.notify('External Display Found', ext.join(', '));
                else
                    Main.notify('External Displays', 'No displays detected on external outputs.');
            });
        });
        this._optionsSub.menu.addMenuItem(checkDispItem);

        this.menu.addMenuItem(this._optionsSub);

        // Left-click pill cycles Auto -> Intel -> dGPU -> Auto live (~1 s)
        this.connect('clicked', () => {
            if (!this._status?.helper_installed) {
                this.menu.open();
                return;
            }
            const cur = MODE_META[this._status?.mode] ? this._status.mode : 'auto';
            const next = MODE_ORDER[(MODE_ORDER.indexOf(cur) + 1) % MODE_ORDER.length];
            this._selectMode(next, false);
        });

        // Zero timers when closed; local-only refresh while open AND dGPU is in D0
        this.menu.connect('open-state-changed', (_menu, isOpen) => {
            if (isOpen) {
                this._readStatusFile();
                this._startOpenPoll();
            } else {
                this._stopOpenPoll();
            }
        });

        this._setupMonitor();
        this._readStatusFile();
    }

    _setupMonitor() {
        try {
            GLib.mkdir_with_parents(RUN_DIR, 0o700);
            this._monitor = this._statusFile.monitor_file(Gio.FileMonitorFlags.NONE, null);
            this._monitor.connect('changed', (_m, _f, _o, ev) => {
                if (ev === Gio.FileMonitorEvent.CHANGES_DONE_HINT ||
                    ev === Gio.FileMonitorEvent.CREATED ||
                    ev === Gio.FileMonitorEvent.MOVED_IN) {
                    this._readStatusFile();
                }
            });
        } catch (_e) {
            this._monitor = null;
        }
    }

    _startOpenPoll() {
        this._stopOpenPoll();
        this._pollId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 2, () => {
            if (!this.menu?.isOpen) {
                this._pollId = 0;
                return GLib.SOURCE_REMOVE;
            }
            if (this._status?.dgpu_power === 'on')
                this._sendCommand({cmd: 'refresh'});
            return GLib.SOURCE_CONTINUE;
        });
    }

    _stopOpenPoll() {
        if (this._pollId) {
            GLib.Source.remove(this._pollId);
            this._pollId = 0;
        }
    }

    _setBusy(busy, label = '…') {
        this._busy = busy;
        if (busy)
            this.subtitle = label;
        else if (this._status)
            this._applyStatus(this._status);
    }

    _selectMode(mode, force) {
        if (!this._status?.helper_installed) {
            Main.notify('GPU Switcher', 'Click "Install Root Helper…" once to enable switching.');
            return;
        }
        if (this._busy)
            return;

        this._setBusy(true, mode === 'discrete' ? 'Waking…' : 'Switching…');
        this._sendCommand({cmd: 'set-mode', mode, force}, resp => {
            this._setBusy(false);
            if (!resp)
                return;
            if (resp.error && resp.error.startsWith('busy:')) {
                this._forceOffItem.visible = true;
                Main.notify('dGPU Busy', resp.error.slice(5));
            } else if (resp.error && resp.error.startsWith('external_display:')) {
                this._forceOffItem.visible = true;
                Main.notify('External Display Active', resp.error.slice(17));
            } else if (resp.error) {
                Main.notify('GPU Switch Failed', resp.error);
            } else {
                this._forceOffItem.visible = false;
            }
        });
    }

    _openInstaller() {
        this.menu.close();
        const cmd = `sudo bash "${INSTALL_SCRIPT}" --root-only; echo ""; read -r -p "Press Enter to close…" _`;
        for (const args of TERMINAL_CANDIDATES) {
            if (GLib.find_program_in_path(args[0])) {
                try {
                    Gio.Subprocess.new([...args, cmd], Gio.SubprocessFlags.NONE);
                    return;
                } catch (_e) {
                    // try next terminal
                }
            }
        }
        Main.notify('GPU Switcher', `Run: sudo bash ${INSTALL_SCRIPT}`);
    }

    _readStatusFile() {
        this._statusFile.load_contents_async(null, (file, res) => {
            try {
                const [ok, bytes] = file.load_contents_finish(res);
                if (!ok)
                    return;
                const data = JSON.parse(new TextDecoder().decode(bytes));
                this._applyStatus(data);
            } catch (_e) {
                this._applyStatus({mode: 'auto', dgpu_power: 'off', pci_state: 'D3hot', helper_installed: false});
            }
        });
    }

    _sendCommand(payload, callback = null) {
        const addr = Gio.UnixSocketAddress.new(SOCK_PATH);
        const client = new Gio.SocketClient();
        client.set_timeout(20);

        client.connect_async(addr, null, (c, res) => {
            let conn;
            try {
                conn = c.connect_finish(res);
            } catch (_e) {
                callback?.(null);
                return;
            }
            const msg = new TextEncoder().encode(`${JSON.stringify(payload)}\n`);
            conn.get_output_stream().write_bytes_async(
                GLib.Bytes.new(msg), GLib.PRIORITY_DEFAULT, null, (s, wres) => {
                    try {
                        s.write_bytes_finish(wres);
                    } catch (_e) {
                        conn.close(null);
                        callback?.(null);
                        return;
                    }
                    const dis = new Gio.DataInputStream({base_stream: conn.get_input_stream()});
                    dis.read_line_async(GLib.PRIORITY_DEFAULT, null, (stream, rres) => {
                        let resp = null;
                        try {
                            const [line] = stream.read_line_finish_utf8(rres);
                            if (line)
                                resp = JSON.parse(line);
                        } catch (_e) {
                            resp = null;
                        } finally {
                            try { conn.close(null); } catch (_e2) {}
                        }
                        if (resp && typeof resp === 'object' && 'mode' in resp)
                            this._applyStatus(resp);
                        callback?.(resp);
                    });
                });
        });
    }

    _applyStatus(st) {
        this._status = st;
        const mode = MODE_META[st.mode] ? st.mode : 'auto';
        const dgpuOn = (st.dgpu_power === 'on');
        const installed = Boolean(st.helper_installed);
        const dgpuLabel = (typeof st.dgpu_label === 'string' && st.dgpu_label.trim())
            ? st.dgpu_label.trim()
            : 'AMD dGPU';
        const shortVendor = dgpuLabel.split(/\s+/)[0] || 'dGPU';

        this._modeItems.discrete.title.text = shortVendor;
        this.checked = dgpuOn;

        if (!this._busy) {
            if (!installed)
                this.subtitle = 'Setup';
            else if (mode === 'auto')
                this.subtitle = dgpuOn ? `Auto · ${shortVendor}` : 'Auto';
            else if (mode === 'discrete')
                this.subtitle = shortVendor;
            else
                this.subtitle = MODE_META[mode].short;
        }

        const tel = st.telemetry || {};
        let headerSub = 'Intel Iris Pro';
        if (dgpuOn) {
            const p = [dgpuLabel];
            if (typeof tel.temp_c === 'number')
                p.push(`${Math.round(tel.temp_c)}°C`);
            headerSub = p.join(' · ');
        }
        this.menu.setHeader(this._icon, 'GPU', headerSub);

        for (const m of MODE_ORDER)
            this._modeItems[m].check.visible = (m === mode);

        const ext = Array.isArray(st.external_displays) ? st.external_displays : [];
        const busy = Array.isArray(st.busy_pids) ? st.busy_pids : [];
        if (dgpuOn) {
            const parts = [];
            if (typeof tel.vram_used_mb === 'number' && typeof tel.vram_total_mb === 'number')
                parts.push(`${tel.vram_used_mb}/${tel.vram_total_mb} MB`);
            if (typeof tel.sclk_mhz === 'number')
                parts.push(`${tel.sclk_mhz} MHz`);
            parts.push(st.dpm_level || 'auto');
            if (ext.length)
                parts.push(ext.join(', '));
            if (busy.length)
                parts.push(`${busy.length} app`);
            if (typeof st.pending_off_in_sec === 'number' && st.pending_off_in_sec > 0)
                parts.push(`off ${st.pending_off_in_sec}s`);
            this._statusLabel.text = parts.join(' · ');
        } else {
            this._statusLabel.text = `${shortVendor} Off · 0W`;
        }

        this._installItem.visible = !installed;

        this._suppressSwitches = true;
        this._swWakeAcPerf.setToggleState(Boolean(st.auto_wake_on_ac_performance));
        this._swDpmHighAc.setToggleState(Boolean(st.dpm_high_on_ac));
        this._suppressSwitches = false;
    }

    destroy() {
        this._stopOpenPoll();
        if (this._monitor) {
            this._monitor.cancel();
            this._monitor = null;
        }
        super.destroy();
    }
});

const GpuIndicator = GObject.registerClass(
class GpuIndicator extends QuickSettings.SystemIndicator {
    _init(icon) {
        super._init();

        this._dot = this._addIndicator();
        this._dot.gicon = icon;
        this._dot.visible = false;

        this._toggle = new GpuMenuToggle(icon);
        this.quickSettingsItems.push(this._toggle);

        this._toggle.bind_property(
            'checked',
            this._dot,
            'visible',
            GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.DEFAULT,
        );
    }

    destroy() {
        this._toggle?.destroy();
        this._toggle = null;
        this.quickSettingsItems = [];
        super.destroy();
    }
});

export default class GpuSwitcherExtension extends Extension {
    enable() {
        this._icon = Gio.icon_new_for_string(`${this.path}/icons/gpu-switcher-symbolic.svg`);
        this._indicator = new GpuIndicator(this._icon);
        QuickSettingsMenu.addExternalIndicator(this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
        this._icon = null;
    }
}
