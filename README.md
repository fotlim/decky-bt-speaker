# Bluetooth Speaker · Steam Deck Decky Loader Plugin

**English** · [简体中文](#简体中文)

> **Turn your Steam Deck into a *usable* Bluetooth speaker and audio hub.**
> Phones, tablets and PCs connect and play music straight out of the Deck's surprisingly good stereo speakers.

[![Version](https://img.shields.io/badge/version-3.9.13-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![SteamOS](https://img.shields.io/badge/SteamOS-3.7%2B-1a9fff.svg)](https://store.steampowered.com/steamos)

---

## Why this exists

Since SteamOS 3.7, a Deck **can already** act as a Bluetooth speaker — just pair manually ([Xe Iaso's writeup](https://xeiaso.net/notes/2026/steam-deck-bluetooth-speaker/)). WirePlumber's `bluez5.roles` includes `a2dp_sink` by default.

But four things get in the way:

| Problem | Consequence | What this plugin does |
|---|---|---|
| `DiscoverableTimeout` defaults to 180s | Your phone loses the Deck after 3 minutes | Set to 0, re-checked every minute |
| HFP/HSP steals A2DP | Opening a mic drops the whole stream to mono — sounds muffled, like a phone call | Disable `autoswitch-to-headset-profile` |
| Dual-role devices negotiate `audio-gateway` | **Connects but no sound** ([wireplumber#969](https://gitlab.freedesktop.org/pipewire/wireplumber/-/work_items/969)) | Narrow `bluez5.roles` to A2DP only |
| `bluez5.hw-volume` excludes `a2dp_sink` by default | Receiver gets no Bluetooth hardware volume | Explicitly added |

**None of the 118 Decky Store plugins does "Deck receives audio"** (GitHub search for `decky a2dp` / `decky bluetooth sink` returns zero). Existing plugins all do "Deck sends audio out" or "adjust the Deck's own audio".

This plugin fills that gap.

---

## Screenshots

All captured on a real Steam Deck (1280×800). Privacy details (adapter MAC,
paired device names, home path, Steam avatar) are pixelated.

The panel is split into five tabs by intent, so nothing is more than one tap
away. Every screenshot below is the QAM panel itself — there is no separate
full-page UI to visit.

**Play** — track card, volume, gain

| English | 简体中文 |
|---|---|
| ![Play EN](docs/screenshots/01-qam-play-en.jpg) | ![播放](docs/screenshots/01-qam-play-zh.jpg) |

**Devices** — discoverability, rename, paired and connected devices

| English | 简体中文 |
|---|---|
| ![Devices EN](docs/screenshots/02-qam-devices-en.jpg) | ![设备](docs/screenshots/02-qam-devices-zh.jpg) |

**Audio** — codec preset, latency profile, equalizer

| English | 简体中文 |
|---|---|
| ![Audio EN](docs/screenshots/03-qam-audio-en.jpg) | ![音质](docs/screenshots/03-qam-audio-zh.jpg) |

**More** — screen off, silence auto-disconnect, behavior switches, then
collapsible audio / advanced / diagnostics

| English | 简体中文 |
|---|---|
| ![More EN](docs/screenshots/04-qam-more-en.jpg) | ![更多](docs/screenshots/04-qam-more-zh.jpg) |

> Full list with descriptions: [docs/screenshots/README.md](docs/screenshots/README.md)

---

## Features

### Core

- **One switch to become a speaker** — Bluetooth on, discoverable, pairing agent ready
- **PIN-free pairing** — a resident `NoInputNoOutput` agent; one tap on your phone
- **Discoverability keep-alive** — `DiscoverableTimeout = 0` plus a per-minute re-check
- **Device management** — paired list, connect / disconnect / remove, rename
- **Volume control** — relative-step buttons (`wpctl set-volume N%+`), no read-back needed
- **Zero root** — only ships with system tools (`bluetoothctl` / `busctl` / `wpctl`), `flags: []`

### Handheld-specific

- **Survive suspend, restore on resume** — close the lid, open it, Bluetooth state is not lost
  - Snapshot `powered` / `discoverable` / connected devices before sleep
  - On resume: power on → restart agent → restore discoverable → reconnect devices
  - Listens to logind's `PrepareForSleep` via `busctl` / `gdbus` — **not** `dbus-monitor --system`, which needs root for `BecomeMonitor`
- **Screen off, music still playing** — turn the panel off while the Deck acts as a speaker
  - Takes a logind **suspend inhibitor lock** (`systemd-inhibit --what=idle:sleep`)
    so the idle timer can't put the whole machine to sleep and drop the audio link
  - Never inhibits `handle-power-key` / `handle-lid-switch` — the power button and lid keep working normally
  - Second line of defence: while the screen is off, the connected device is checked every 15s and reconnected if it dropped
  - Three ways to wake: any key / touch / **gamepad** (Steam routes gamepad input through `NavigationManager`, not DOM events)
  - Auto-restore after 5 minutes no matter what, plus restore-on-unload
  - **How the screen actually goes dark**: on the Deck OLED there is **no sysfs way
    to truly turn the panel off**. `brightness = 0` is clamped by the kernel, and
    `bl_power` is root-only *and ignored by the driver even after `chmod a+w`*
    (verified on hardware). So the plugin dims the backlight as far as it goes and
    paints a full-black overlay lifted into Steam's `UIComposition` layer — on OLED
    black pixels emit nothing, which is equivalent to off. An earlier version
    offered a "fix permission" button for `bl_power`; it was removed in v2.8.1
    because following it could never work.

### Audio experience

- **"Who's playing" live display** — detects the `bluez_input` node and shows the source device
- **Independent external-source volume** — adjust the phone stream **without touching game audio**
- **AVRCP metadata** — title / artist / album / position / playback state (the Deck screen is no longer blank)
- **Audio focus policy** — coexist with game / receiver-first / manual
- **Codec visibility** — shows whether you're on SBC / SBC-XQ / AAC / LDAC / aptX
- **Latency profiles** — low 60ms / balanced 120ms / anti-stutter 240ms
- **Auto-disconnect on silence** — cleans up when your phone forgets to disconnect (saves battery, stops swallowed notifications)
- **Volume normalization** — records a baseline and flags jumps over 25%

### Equalizer

- **5 presets** — flat / bass boost / vocal clarity / bright / loudness compensation
- **AutoEQ / Squiglink import** — paste a `ParametricEQ.txt`
- Uses PipeWire's **built-in** `param_eq`, zero external plugin dependencies
- A `clamp` limiter is chained after the EQ to prevent clipping (the built-in zero-latency hard limiter)

### Multi-output

- **Synchronized multi-output** — internal speakers + Bluetooth headset + wired headset at once (`combine-stream`)

### Diagnostics

- **12 self-checks** — from "adapter detected" to "all backend modules loaded", explicit ✅/❌
- **One-tap diagnostic report** — plain text, paste it straight to the author
- Raw adapter info, `wpctl status`, plugin log
- **Wi-Fi interference detection** — flags 2.4 GHz Wi-Fi, the #1 cause of Bluetooth audio stutter

---

## Install

### Decky Store / ZIP (recommended)

1. Decky settings → Developer → enable **Developer Mode**
2. **Install Plugin from ZIP** → pick `decky-bt-speaker.zip`
3. Back in the QAM, **Bluetooth Speaker** appears in the plugin list

### SSH push

```bash
pnpm install && pnpm run build
python pack.py

scp ../decky-bt-speaker.zip deck@steamdeck:~/
ssh deck@steamdeck
unzip -o ~/decky-bt-speaker.zip -d ~/homebrew/plugins/
sudo systemctl restart plugin_loader
```

### Local development

```bash
pnpm install
pnpm run watch          # rebuild on change
python tests_offline.py # backend self-tests (no Deck needed)
python pack.py          # package the zip
```

---

## Usage

1. QAM (`···`) → **Bluetooth Speaker** → turn on **Allow devices to find and connect**
2. Full page → **Settings** → enable **Speaker optimization** (writes the WirePlumber config once)
3. Search `Steam Deck` in your phone's Bluetooth settings and pair
4. Play music — it comes out of the Deck
5. Want to change the tone? Full page → **Equalizer** → pick a preset

Step 2 is the only one-time trip to the full page. After that, the QAM panel is
paginated into five tabs by intent, so nothing is more than one tap away:

| Tab | What is there |
|---|---|
| **Play** | track card with progress, volume, gain |
| **Connect** | discoverable switch, connected devices, A2DP negotiation |
| **Audio** | codec preset, latency profile, equalizer preset |
Status pills and the version line stay visible on every tab.

The full page is the advanced console — scanning/pairing, AutoEQ import, the
equalizer curves, speaker tuning, stutter diagnostics, the 12 self-checks and
the log viewer. Those need the width, so they live there.

> 💡 For the first pairing, try Desktop Mode. On some phones (iOS especially) the pairing dialog can be hidden behind the Steam UI in Game Mode.

### Pairing from the plugin

Full page → **Paired** tab → **Search nearby devices** (20s scan) → tap **Pair**. No need to leave the plugin for the system Bluetooth settings.

If pairing fails with "incorrect PIN or passkey", tap **Repair** — it clears the stale bond key on the Deck side and re-pairs.

---

## How it works

```
Phone / PC                          Steam Deck (SteamOS)
┌──────────┐   A2DP (SBC/AAC)   ┌──────────────────────────────┐
│ Music app│ ─────────────────▶ │ BlueZ ──▶ PipeWire           │
└──────────┘   2.4 GHz BT        │   bluez_input.<MAC> node     │
                                  │        │                     │
                                  │        ▼                     │
                                  │  default sink (speakers)     │
                                  └──────────────────────────────┘
```

> **Direction matters**: when the Deck **is the speaker**, the node is `bluez_input.*` (external stream coming in). When the Deck **connects to headphones**, it's `bluez_output.*`.

| Layer | What's used | Purpose |
|---|---|---|
| Adapter | `bluetoothctl` / `busctl set-property` | Power, discoverable, rename, `DiscoverableTimeout=0` |
| Pairing | Resident `bluetoothctl --agent=NoInputNoOutput` | PIN-free |
| Devices | `bluetoothctl devices/info/connect/disconnect/remove` | List and connection management |
| Volume | `wpctl set-volume` (relative `N%+`) | Works without reading current value |
| Metadata | `busctl get-property org.bluez ... MediaPlayer1` | Track info |
| Suspend | `busctl monitor` / `gdbus monitor` | Resume restore |
| Keep awake | `org.freedesktop.ScreenSaver.Inhibit` over a long-lived session-bus connection | Bluetooth survives while the screen is off |
| Screen off | Gamescope `display_sleep` (internal panel only) | The panel really powers down, not just a black overlay |
| EQ | `libpipewire-module-filter-chain` + `param_eq` + `clamp` | Equalizer with anti-clipping |
| Multi-output | `libpipewire-module-combine-stream` | Simultaneous output |

### Where configs live

| File | Contents |
|---|---|
| `~/.config/wireplumber/wireplumber.conf.d/50-bt-speaker.conf` | Speaker optimization (roles / hw-volume / autoswitch) |
| `~/.config/wireplumber/wireplumber.conf.d/55-bt-speaker-quality.conf` | Codec priority + resample quality |
| `~/.config/wireplumber/wireplumber.conf.d/70-bt-speaker-latency.conf` | Latency profile |
| `~/.config/pipewire/pipewire.conf.d/60-bt-speaker-eq.conf` | Equalizer |
| `~/.config/pipewire/pipewire.conf.d/70-bt-speaker-combine.conf` | Multi-output |

**Everything lives in the user's home**, needs no root, and is unaffected by SteamOS's `/etc` keep-list on upgrades.

---

## Known limitations

### Protocol-level (unsolvable, informational)

- **Only one A2DP source device per adapter at a time.** AVDTP v1.3 §5.3 states a local SEP can connect to at most one remote SEP. PipeWire author Wim Taymans' commit: *"bluez5: endpoint can be used only by one device at a time ... Trying to have it connected to multiple remotes either fails or causes misbehavior later on"* ([a58d815](https://gitlab.freedesktop.org/pipewire/pipewire/-/commits/a58d8150249c31d3bb37844ec98563eddd5cf143/spa/plugins)).
  > The "no real limit to the number of inputs" claim you'll find online means multiple devices can hold ACL connections — but **only one A2DP stream can actually produce sound at a time**.
- **150–300 ms latency.** Video lip-sync will be slightly off; music is fine.
- **SBC is the baseline codec.** Whether AAC / LDAC / aptX negotiate depends on the phone.
- **No microphone passthrough.** Only A2DP Sink is enabled, not HFP AG.
- **Turn your phone's volume up** and control volume on the Deck — many phones ignore the sink's volume.

### Screen-off: real panel power-down, and the Deck stays awake

As of **v3.4.0** both halves of this are solved, and both were verified on real
hardware (Steam Deck LCD, SteamOS 3.9.5, Game Mode, battery, unprivileged user).

**The panel really turns off.** The older approach (lowest backlight + black
overlay) did not: `brightness=0` is clamped by the driver, `bl_power` is root
read-only and ignored even after `chmod`, and the display output stayed at
`DPMS On` the whole time. The plugin now sends Gamescope's `display_sleep`
request for the internal panel only:

```
before:  dpms=On   enabled=enabled
during:  dpms=Off  enabled=disabled   ← backlight actually off
after:   dpms=On   enabled=enabled
```

If Gamescope is unavailable (Desktop Mode, or a future version that changes the
private protocol), the plugin falls back to dimming and says so in the UI rather
than pretending it turned the panel off.

**The Deck no longer suspends on idle.** The previous `systemd-inhibit
--mode=block` lock is refused by polkit for a Decky backend, which is exactly the
`access denied` some users saw. The plugin now holds Steam's own
`org.freedesktop.ScreenSaver.Inhibit` cookie instead. Measured on the same Deck:

| Condition | Result |
|---|---|
| No cookie (control) | dims at 294 s, suspends at 15 min |
| Valve `LowPowerMode1` handle | still suspends at 15 min |
| logind `block` lock | `Access denied` |
| **Steam cookie held, 17 min** | **no dim, no suspend, audio streaming throughout** |
| Manual power button while holding | still allowed (`BlockInhibited` is empty) |

The cookie lives only as long as the D-Bus connection that requested it, so the
plugin keeps one long-lived connection open (`dbusmini.py`, pure standard
library). A one-shot `busctl` call does **not** work — it disconnects on exit and
the cookie is released immediately.

Cost while held: **0.000 s CPU over 60 s, 1 wakeup**, about 4 MB of extra memory.
There is no polling: the connection blocks when idle.

Manual suspend, the power button and lid behaviour are untouched — the
inhibition only covers idle, never `handle-power-key` / `handle-lid-switch`.

### How long the screen stays off

The screen stays off **as long as audio keeps playing**. It is not on a timer:
the guard samples whether audio is still streaming every 5 seconds, so a Deck
acting as a speaker stays dark for as long as you keep playing.

It comes back on its own in two cases:

- no audio for 5 minutes (`IDLE_RESTORE_SECONDS`) — you probably stopped
  listening, so the screen returns instead of leaving you with a black panel
- 12 hours have passed in total (`MAX_DIM_SECONDS`) — an absolute cap so a
  forgotten Deck cannot stay dark forever

Any input (a button, the touchscreen, a gamepad) wakes it immediately; that is
the primary wake path and is independent of both timers.

Before v3.4.1 this was a flat 5-minute timer that fired even while audio was
playing, which is why the screen used to light up again in the middle of
playback.

### Disabling the plugin does not remove the speaker capability

SteamOS 3.7+ already ships with `a2dp_sink` in WirePlumber's default
`bluez5.roles` — **a Deck can act as a Bluetooth speaker without this plugin**.
What the plugin adds is the *usability*: discoverability that doesn't expire,
in-plugin pairing, cross-suspend restore, codec/latency tuning, an equalizer,
and so on.

That means: **disabling or uninstalling the plugin will not stop a phone that is
already paired from reconnecting and playing audio.** This is expected behaviour,
not leftover state.

On unload the plugin only stops its own background work (pairing agent,
keep-alive loop, sleep watcher, screen session). It deliberately leaves system
state alone: it does **not** disconnect your devices, change BlueZ properties, or
power the adapter off. Bluetooth headphones you have connected are none of its
business, and cutting them on unload would be worse than the problem it tried to
solve.

To fully stop the Deck acting as a speaker, either unpair the device in your
phone's Bluetooth settings, or turn Bluetooth off on the Deck.

### Upstream bugs (mitigable only)

- Dual-role Bluetooth devices may negotiate `audio-gateway`, presenting as "connected but no sound". This is an upstream regression ([wireplumber#969](https://gitlab.freedesktop.org/pipewire/wireplumber/-/work_items/969) / [bluez#1922](https://github.com/bluez/bluez/issues/1922)) recurring on BlueZ 5.86/5.87/5.88. Speaker optimization mitigates it but cannot cure it.

### Version reference

| SteamOS | PipeWire | WirePlumber | BlueZ |
|---|---|---|---|
| 3.7.x | 1.2.7 | 0.5.7 | 5.79 |
| 3.8.10 | 1.6.4 | 0.5.14 | 5.83 |
| 3.9.7 | 1.6.8 | 0.5.18 | 5.87 |

> WirePlumber 0.5.7 and 0.5.18 behave differently around Bluetooth; parameter names in older tutorials may not match.

---

## Troubleshooting

Full page → **Diagnostics**:

- **12 self-checks**, each with an explicit ✅/❌
- **Copy diagnostic report** — plain text, paste it to the author
- Backend module load status (all 8 modules)
- Raw `bluetoothctl show` output
- `wpctl status`
- Plugin log

Log path: `~/homebrew/logs/decky-bt-speaker/bt-speaker.log`

| Symptom | Fix |
|---|---|
| Phone can't find the Deck | Check "Discoverable"; make sure keep-alive is on |
| Pairing asks for a PIN | Check the "Pairing agent" row in Diagnostics; restart the agent |
| **Connected, but the PC/phone does not list the Deck as a speaker** | This is normal for the first few seconds: the Bluetooth link is up but A2DP is still negotiating (SDP + AVDTP + card setup, usually 1-6s). v2.9.0 shows "Negotiating audio" while this happens. If it never resolves, tap "Force A2DP sink profile". |
| Connected but no sound | ① Enable "Speaker optimization" and reconnect ② Check the default output ③ Phone volume isn't 0 |
| Muffled, sounds like a phone call | Dropped to HFP mono. Enable "Speaker optimization" and disable "Call audio" in the phone's Bluetooth settings |
| Audio stutters | 2.4 GHz interference — move away from the router / USB 3.0, or switch Wi-Fi to 5 GHz |
| No sound after switching EQ | PipeWire needs a second or two to restart; if it persists, reboot the Deck |
| Link lost after closing the lid | Confirm "Restore after sleep" is on; check the captured event count in Diagnostics |
| **Bluetooth drops a few minutes after turning the screen off** | The Deck fell asleep on the idle timer, not a Bluetooth bug. v3.4.0+ holds Steam's own `ScreenSaver.Inhibit` cookie while the screen is off. If it still happens, check `chk.inhibit` in Diagnostics — if the cookie was refused, set "Sleep after idle" to Off in Steam > Settings > Power |
| **Plugin panel shows an error and never loads** | If the message is TypeError: DFL.xxx is not a function, your Decky loader is older than the plugin expects. Fixed in v2.8.2 — never call host APIs at module top level, always degrade gracefully. Update the plugin. |
| Volume slider showed 0% | Fixed in v2.4.3+ — replaced with relative-step buttons |

---

## Development

```
decky-bt-speaker/
├── main.py              # Backend entry (Plugin class / RPC / lifecycle)
├── bt.py                # BlueZ + PipeWire wrapper
├── power.py             # Suspend/resume watcher
├── nodes.py             # PipeWire node graph parsing
├── focus.py             # Audio focus / codec
├── silence.py           # Silence guard / volume normalization
├── eq.py                # Equalizer (filter-chain + param_eq + clamp)
├── output.py            # Latency profiles / multi-output
├── metadata.py          # AVRCP metadata
├── quality.py           # Codec presets / resample quality
├── wifi.py              # Wi-Fi band / interference detection
├── pack.py              # Packaging (with missing-file self-checks)
├── tests_offline.py     # Offline tests (200+, no Deck needed)
├── src/
│   ├── index.tsx        # definePlugin
│   ├── backend.ts       # RPC wrapper
│   ├── theme.ts         # Design tokens (color / spacing / font / radius)
│   ├── styles.ts        # Global CSS injection (keyframes / scrollbar)
│   ├── components.tsx   # Shared controls (Btn / Pill / Toggle / Card ...)
│   ├── store.ts         # State singleton + adaptive polling
│   ├── i18n.ts          # English / 简体中文 dictionaries
│   ├── types.ts         # TS types
│   └── views/
│       ├── Speaker.tsx        # QAM shell (status + tab bar + routing)
│       ├── qam/               # One file per QAM tab
│       │   ├── QamTabs.tsx    #   pagination bar (hand-written, see CHANGELOG)
│       │   ├── QamConnect.tsx #   Connect tab
│       │   ├── QamAudio.tsx   #   Audio tab
│       │   ├── QamPower.tsx   #   Power tab
│       │   └── QamMore.tsx    #   More tab
│       ├── BtSpeakerPage.tsx  # Full page shell (layout + tabs)
│       └── page/              # One file per full-page tab
│           ├── DevicesTab.tsx
│           ├── SettingsTab.tsx
│           ├── EqTab.tsx
│           └── DiagTab.tsx
└── docs/
    ├── 功能拓展与竞品调研.md   # Competitive research (Chinese)
    └── 商店提交指南.md         # Store submission guide (Chinese)
```

```bash
pnpm run typecheck      # type check
pnpm run build          # build dist/index.js
python tests_offline.py # backend self-tests
python pack.py          # package the zip
```

### Hard constraints

1. **Backend uses only the standard library.** Decky's backend is a PyInstaller-frozen environment; third-party packages like `dbus-python` won't import.
2. **Resolve commands by absolute path.** Decky before v3.2.6 doesn't pass `PATH` to child processes.
3. **Never use `wpctl set-default` for auto-switching.** That choice is remembered permanently and gets a `+30000` priority bonus that outranks every `priority.session`, so whatever the user picks afterwards gets stolen back (see [GNOME #3800](https://gitlab.gnome.org/GNOME/gnome-control-center/-/work_items/3800)).
4. **Always pass session env to child processes.** Decky's backend doesn't inherit `XDG_RUNTIME_DIR`; without it `wpctl` / `pactl` / `systemctl --user` all fail. `run_cmd()` injects `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and `PIPEWIRE_RUNTIME_DIR`.
5. **`flags` takes `"root"`, not `"_root"`.** The official template says `_root`, but the loader source checks `"root"`. This plugin needs no root: `flags: []`.
6. **`package.json` must be in the zip with `"type": "module"`.** Without it Decky falls back to legacy IIFE loading via `eval()`, and an ESM bundle throws `SyntaxError: Unexpected token 'export'`.
7. **Keep daemons on `systemctl --user`.** Don't add a root flag just to run something persistently.

---

## Version history

See [CHANGELOG.md](CHANGELOG.md). Current **v3.9.0**.

| Version | Contents |
|---|---|
| 1.0.0 | Base: QAM / device management / PIN-free pairing / keep-alive / speaker tuning |
| 1.1.0 | Cross-suspend keep-alive and auto-reconnect |
| 1.2.0 | "Who's playing" + independent external-source volume |
| 1.3.0 | Audio focus policy + codec visibility |
| 1.4.0 | Auto-disconnect on silence + volume normalization |
| 1.5.0 | Equalizer + AutoEQ import |
| 1.6.0 | Latency profiles + multi-output sync |
| 1.7.0 | AVRCP metadata |
| 2.0.0 | Diagnostics overhaul + report export + docs rewrite |
| 2.0.1 | Fix `package.json` missing from the zip (ESM/IIFE loading) |
| 2.0.3 | Real-device fixes: PipeWire restart / pairing code / safe-area |
| 2.0.4 | Volume boost |
| 2.0.5 | Flat EQ no longer leaves an empty virtual sink |
| 2.1.0 | In-plugin device scanning and pairing |
| 2.1.1 | Anti-clipping (`clamp`) + anti-stutter buffer tuning |
| 2.2.1 | Volume sync / layout overlap / codec optimization |
| 2.3.0 | Friendly names for unnamed devices + i18n |
| 2.4.0 | Dependency upgrade / polling throttle / settings validation |
| 2.4.1 | `auto_gain` no longer fights the user |
| 2.4.2 | `run_cmd` injects session env |
| 2.4.3 | Removed volume slider, relative-step buttons |
| 2.4.4 | Removed the external-source slider too |
| 2.4.5 | Faster unload (no waiting on child processes) |
| 2.5.0 | Full English UI (backend returns i18n keys, not text) |
| 2.5.1 | Unnamed-device filter fixed; older paired devices now found |
| 2.5.2 | Filter applies to the paired list too |
| 2.5.3 | MAC normalization (colons / hyphens / dots / bare hex) |
| 2.5.4 | Trust / untrust per device |
| 2.5.5 | PC audio too quiet — dropped `a2dp_sink` from `hw-volume` |
| 2.6.0 | Full Bluetooth device management (connect / disconnect / pair / remove / block) |
| 2.7.0 | Screen-off speaker mode (hardware backlight) |
| 2.7.1 | `bl_power` first with read-back verify; overlay covers full screen |
| 2.7.2 | Streaming scan; unnamed-device toggle; backend i18n cleanup |
| 2.8.0 | **Screen-off no longer drops Bluetooth** — logind suspend inhibitor + link watchdog; `UIComposition` overlay; gamepad wake |
| 2.8.1 | Removed the misleading "fix bl_power permission" button (the driver ignores it anyway) |
| 2.8.2 | **Fix plugin failing to load at all** — never call host APIs at module top level (DFL.findVar); overlay now a global component |
| 2.8.3 | Version + build time shown in QAM (so you can tell which build is running); tests_bundle.py loads the real bundle against a mock old loader |
| 2.9.0 | A2DP negotiation is now visible ("Negotiating audio") and waits for the sink profile; one-tap force-switch when it gets stuck |
| 2.9.1 | A2DP readiness also checked by the bluez_input node (strong signal), not just the card profile name |
| 2.9.2 | (merged into 2.9.3) |
| 2.9.3 | Screen-off now closes QAM first and lifts the overlay to the OverlayQAM layer; A2DP readiness reads node.name from pw-dump (the wpctl status check never worked) |
| 3.0.0 | **Structure & visual refactor (no feature change)** — design-token layer, per-tab files, `dimsession.py`; removed ~60 lines of dead volume code |
| 3.0.1 | Fixed the `DimSession` crash (`self.dim.session`) + added AST/RPC smoke tests |
| 3.1.0 | Preset lists (codec / latency / EQ) fully localized — backend returns i18n keys; config-file comments bilingual |
| 3.1.1 | Real-device screenshots (privacy pixelated) + fixed the broken publish.image |
| 3.2.0 | QAM "Now playing" is now a pure info card (title/artist/progress bar); removed the external-source volume buttons — they never controlled the phone volume |
| 3.2.1 | Fixed "no track info from the source device" — the player D-Bus path was guessed (hci0/player0); now discovered via usctl tree |
| 3.2.2 | Track titles no longer show as octal escapes (\347\272\257) and the status badge no longer shows s "playing |
| 3.3.0 | Halved polling cost (17 → 8 processes per poll): shared read cache for pactl/pw-dump/wpctl, cached versions and player tree, merged busctl properties; parallelised status(); smooth progress interpolation; gamepad handlers no longer double-fire or silently swallow errors; fixed a possible permanent black screen after dimming |
| 3.3.1 | Fixed an infinite loop in octal decoding that could freeze the whole plugin; built-in mic no longer mistaken for a Bluetooth source; multi-sink list no longer always empty; A2DP picks the right card when several exist; quality preset no longer re-enables peer volume control; resample config moved to the PipeWire directory where it actually takes effect |
| 3.3.2 | Store-readiness cleanup: dist/ no longer committed (the store CI builds it), LICENSE switched to BSD 3-Clause keeping the template copyright, added `tests_store.py` compliance self-check |
| 3.3.5 | Kept the real fix, reverted a wrong guess: a paused track no longer reports "Negotiating audio" again (the link was always fine) |
| 3.3.6 | Every user-facing backend string translated to English — logs and exception messages are what users paste when asking for help (reviewer feedback in #1206) |
| 3.3.7 | When the anti-suspend lock is refused, say what happened instead of echoing systemd's `access denied` (reported in #1206) |
| 3.4.0 | **Real panel power-off and real idle inhibition (verified on hardware)** — Gamescope `display_sleep` takes the internal panel to `DPMS Off` instead of dimming under a black overlay; Steam's `ScreenSaver.Inhibit` cookie replaces the polkit-refused logind lock; the cookie is held over a long-lived standard-library D-Bus connection at 0 s CPU |
| 3.4.1 | **Fix the screen waking up 5–10 min after turning it off** — the criterion changed from "how long has it been off" to "how long has there been no audio"; removed the frontend's hard-coded 5-minute timer that fired alongside the backend guard; added a 12-hour absolute cap |
| 3.4.2 | **Fix crackling and sudden silence mid-playback** — the user-level `bluez5.roles` / `bluez5.codecs` were written as arrays while the system writes strings, so WirePlumber 0.5.18 skipped the whole key as an incompatible container. The config had never taken effect: devices negotiated as `audio-gateway` and the codec stayed on `aptx_hd`. Now strings; verified the merge warning is gone and the adapter advertises only the two A2DP roles |
| 3.4.3 | **Fix the panel getting stuck off with no way back** — Gamescope keeps the sleep state in the compositor, so a plugin restart forgot it entirely. Three layers: startup self-heal from the DRM state, an out-of-process systemd user timer, and a heartbeat criterion (audio is not a usable signal — `bluez_input` stays `state=running` while a phone is connected but silent) |
| 3.4.4 | **Fix the guard waking a live plugin's panel every 2 minutes** — the plugin and the guard were watching different heartbeat paths (`/tmp/...` vs `/run/user/1000/...`), because the Decky backend has no `XDG_RUNTIME_DIR`. Now one fixed absolute path, and `systemctl --user` calls export the session env they need |
| 3.5.0 | **QAM first: the three settings people actually change no longer need a full-page detour** — codec preset, latency profile and auto-disconnect-after-silence moved into the QAM panel as native dropdowns and a debounced slider. The full page stays as the advanced console for scanning/pairing, AutoEQ import, diagnostics and logs, all of which need the width. Also added a one-tap "copy diagnostic report" in QAM, so reporting a problem no longer requires leaving the game |
| 3.6.0 | **The QAM panel is paginated** — five tabs by intent (Play / Connect / Audio / Power / More) instead of one list that only grows. Playback, volume and gain on Play; discoverability, connected devices and A2DP negotiation on Connect; codec, latency and equalizer on Audio; screen-off and silence timeout on Power; one-time switches plus the diagnostics entry on More. Status pills and the version line stay visible on every tab. The tab bar is hand-written because `Tabs` from `@decky/ui` is built for the full page and four English labels overflow 415 px; it splits the width evenly so the bar does not shift when switching. The active tab is deliberately not persisted — QAM always opens on Play |
| 3.7.0 | **Two QAM navigation bugs fixed, and a SteamOS-native visual pass** — choosing a codec or latency used to close the whole plugin panel (the native popup menu hands focus back and Steam falls back to dismissing the sidebar), so those are now inline option rows with no popup at all; scanning and pairing now happen inside the QAM panel instead of jumping to the full page; opening the full page closes the sidebar first so Back returns to the plugin rather than the main menu. Visually: 18 px pill corners became 3–4 px near-square ones, translucent white surfaces became opaque dark steps, the accent moved to Steam's blue, and both tab bars became text + a bottom indicator line |
| 3.9.0 | **Less polling, four tabs instead of five, one-click fixes** — the panel stopped polling entirely while hidden (it used to run `status()` every 30 s, forking a dozen processes each time); the Power tab was split by *how often* you touch it rather than by feature, moving screen-off into a quick bar on the Play tab and silence-disconnect into More; BlueZ errors now come with a button that performs the fix they describe; and the codec name finally reads from `MediaTransport1` instead of a PipeWire profile label that just said `audio-gateway` |
| 3.8.8 | **Track info and duration are separate questions** — the Play tab showed the title and artist while claiming underneath that the source device sent no track info, because the progress bar and that message shared one condition. A zero duration can mean "no metadata" or "metadata but no length" (AVRCP reports `0xFFFFFFFF` for unknown), and the two are now told apart |
| 3.8.7 | **`0xFFFFFFFF` is AVRCP's "duration unknown" sentinel** — a three-minute track showed as 71:34 because the sentinel, read as microseconds, lands at 4,294 seconds, which slipped under the previous two-hour sanity threshold. Sentinel values are now matched exactly as the spec defines them instead of being inferred from a guessed bound |
| 3.8.6 | **AVRCP reports duration in microseconds, not milliseconds** — the value was 1000× too large, so a track displayed as 712582:47. Position really is in milliseconds, which is a BlueZ inconsistency, and a test now pins that difference down |
| 3.8.5 | **"Audio plays but the panel says nothing is playing"** — live detection read `wpctl status`, whose Sources section never lists the `bluez_input` node; that node only exists in `pw-dump`. The panel's now-playing row stayed empty, the frontend polled at the slow interval, and volume normalisation never ran. Detection now uses `pw-dump`, the same source `a2dp.has_input_node` already used |
| 3.8.4 | **BlueZ errors are translated into an action** — instead of `org.bluez.Error.Failed br-connection-unknown`, the toast now says what happened and what to do about it (forget the Deck on the phone and re-pair, wait a few seconds, switch to the Stable codec preset…). Twelve common codes are covered; unrecognised ones still show the raw text rather than a guessed instruction |
| 3.8.3 | **Three preset RPCs raised `KeyError: 'label'`** — switching the latency profile, codec or equalizer did take effect, but the RPC returned an error, so the UI popped a failure toast and people retried thinking it had not applied. The backend read `PRESETS[key]["label"]` while those tables only carry `label_key` (an i18n key). They now return the key and let the frontend translate it |
| 3.8.2 | **The Video section of `wpctl status` was parsed as audio devices** — Video has its own `Sources:` list containing gamescope (`Video/Source`), and the parser only split on the second-level heading, so gamescope landed in the audio sources and was treated as an external player: the Play tab claimed something was playing, the auto-gain loop retried setting its volume every 2 s and flooded the log, and the frontend polled at 2 s forever. Now only nodes inside the Audio block are collected, with a fallback for older `wpctl` output that has no top-level blocks |
| 3.8.1 | **Four bugs found by real-device screenshots** — the plugin's own equalizer node (`filter-chain-capture`) was being mistaken for an external source, so the Play tab claimed something was playing with no phone connected (and the frontend polled at 2 s forever); Bluetooth earbuds showed a laptop icon because only `phone` was recognised in BlueZ's `Icon`; the Power tab printed its heading twice; and the Audio tab was so tall that the latency section fell off-screen, now only the selected option shows its description |
| 3.8.0 | **The full page is gone — everything lives in the QAM panel's five tabs** — devices (rename, scan, paired list with an expandable per-device menu for trust / repair / re-pair / remove), audio (presets inline, AutoEQ paste collapsed), power, and a More tab whose behavior switches stay visible while audio optimization, advanced settings and diagnostics collapse. Removing the second UI also removed ten places where both surfaces could edit the same setting and silently disagree |

---

## Credits

- [WirePlumber Bluetooth configuration](https://pipewire.pages.freedesktop.org/wireplumber/daemon/configuration/bluetooth.html)
- [pipewire-props(7)](https://man.archlinux.org/man/pipewire-props.7)
- [PipeWire filter-chain / combine-stream / loopback](https://docs.pipewire.org/)
- [Xe Iaso: A Steam Deck can be a Bluetooth speaker](https://xeiaso.net/notes/2026/steam-deck-bluetooth-speaker/)
- [pw_wp_bluetooth_rpi_speaker](https://github.com/fdanis-oss/pw_wp_bluetooth_rpi_speaker) — an A2DP sink reference by a PipeWire maintainer
- [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)

---

## License

MIT © 大肥鱼 (BigFatFish)

---

# 简体中文

[English](#bluetooth-speaker--steam-deck-decky-loader-plugin) · **简体中文**

> **把 Steam Deck 变成一台「好用的」蓝牙音箱与音频中枢。**
> 手机、平板、电脑连上来就能放歌，声音从 Deck 那对素质不错的双喇叭出来。

[![Version](https://img.shields.io/badge/version-3.9.13-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![SteamOS](https://img.shields.io/badge/SteamOS-3.7%2B-1a9fff.svg)](https://store.steampowered.com/steamos)

---

## 为什么做这个

从 SteamOS 3.7 起，Deck 其实**已经能**当蓝牙音箱了 —— 手动配对就行（[Xe Iaso 的实测](https://xeiaso.net/notes/2026/steam-deck-bluetooth-speaker/)）。WirePlumber 的 `bluez5.roles` 默认就包含 `a2dp_sink`。

但用起来有四个坑：

| 坑 | 后果 | 本插件的做法 |
|---|---|---|
| `DiscoverableTimeout` 默认 180 秒 | 3 分钟后手机就搜不到了 | 设为 0 + 每分钟保活 |
| HFP/HSP 会抢 A2DP | 一开麦整条流掉成单声道，声音发闷像打电话 | 关闭 `autoswitch-to-headset-profile` |
| 双角色设备被协商成 `audio-gateway` | **连上了但没声音**（[wireplumber#969](https://gitlab.freedesktop.org/pipewire/wireplumber/-/work_items/969)） | 收窄 `bluez5.roles` 只留 A2DP |
| `bluez5.hw-volume` 默认不含 `a2dp_sink` | 接收端拿不到蓝牙硬件音量 | 显式补上 |

**Decky 商店 118 个插件里，做「Deck 接收音频」的一个都没有**（GitHub 搜 `decky a2dp` / `decky bluetooth sink` 均为 0 结果）。现有插件全在做「Deck 往外送音频」和「调 Deck 自己的音频」。

本插件填的是这个空位。

---

## 截图

全部在真机 Steam Deck 上截取（1280×800）。
隐私信息（适配器 MAC、已配对设备名、家目录路径、Steam 头像）已像素化打码。

面板按使用意图分成 5 个分页，想找的东西最多隔一次点击。
下面每一张都是 **QAM 面板本身** —— 没有另一个全屏页需要跳转。

**播放** —— 曲目卡片、音量、增益

| English | 简体中文 |
|---|---|
| ![Play EN](docs/screenshots/01-qam-play-en.jpg) | ![播放](docs/screenshots/01-qam-play-zh.jpg) |

**设备** —— 可发现开关、改名、已配对与已连接设备

| English | 简体中文 |
|---|---|
| ![Devices EN](docs/screenshots/02-qam-devices-en.jpg) | ![设备](docs/screenshots/02-qam-devices-zh.jpg) |

**音质** —— 编码器预设、延迟档位、均衡器

| English | 简体中文 |
|---|---|
| ![Audio EN](docs/screenshots/03-qam-audio-en.jpg) | ![音质](docs/screenshots/03-qam-audio-zh.jpg) |

**更多** —— 息屏、静音后自动断开、行为开关，下面接音频优化 / 高级 / 诊断三个折叠组

| English | 简体中文 |
|---|---|
| ![More EN](docs/screenshots/04-qam-more-en.jpg) | ![更多](docs/screenshots/04-qam-more-zh.jpg) |

> 完整清单与说明：[docs/screenshots/README.md](docs/screenshots/README.md)

---

## 功能

### 核心

- **一键变音箱**：打开开关 → 蓝牙开、可被发现、配对 agent 就位
- **免 PIN 配对**：常驻 `NoInputNoOutput` agent，手机侧点一下即配对
- **可发现性保活**：`DiscoverableTimeout = 0` + 每分钟复查
- **设备管理**：已配对列表、连接 / 断开 / 移除、设备改名
- **音量控制**：相对调节按钮（`wpctl set-volume N%+`），不需要读回当前值
- **零 root 依赖**：只用系统自带 `bluetoothctl` / `busctl` / `wpctl`，`flags: []`

### 掌机专属

- **跨睡眠保活与自动重连**：合盖再开盖，蓝牙状态不会丢
  - 睡前快照 `powered` / `discoverable` / 已连接设备
  - 唤醒后按序恢复：上电 → 重启 agent → 恢复可发现 → 重连设备
  - 监听 logind 的 `PrepareForSleep`（用 `busctl` / `gdbus`，**不用** `dbus-monitor --system` —— 它需要 root 权限才能 `BecomeMonitor`）
- **息屏当音箱，音乐不断**：当蓝牙音箱时可以把屏幕关掉
  - 同时拿一个 logind **休眠抑制锁**（`systemd-inhibit --what=idle:sleep`），
    这样闲置计时器没法把整机睡下去、把音频链路一起断掉
  - **绝不**抑制 `handle-power-key` / `handle-lid-switch` —— 电源键和合盖照常工作
  - 第二道防线：息屏期间每 15 秒检查一次已连接设备，掉了就自动重连
  - 三种唤醒方式：任意按键 / 触摸 / **手柄**（Steam 的手柄事件走 `NavigationManager`，不产生 DOM 事件）
  - 无论如何 5 分钟后自动恢复；插件卸载时也会恢复
  - **屏幕到底是怎么黑的**：Deck OLED 上**没有任何 sysfs 途径能真正关屏**。
    `brightness = 0` 会被内核钳制；`bl_power` 是 root 只读，而且
    **即使 `chmod a+w` 之后写进去，驱动也完全不理**（真机验证过）。
    所以插件的做法是「背光尽力调到最低 + 铺一层纯黑遮罩并提升到 Steam 的
    `UIComposition` 合成层」—— OLED 上黑像素不发光，等效于关屏。
    v2.8.1 删掉了早期那个「修复 `bl_power` 权限」按钮，因为照着做也不可能生效。

### 音频体验

- **「谁在放歌」实时显示**：认出 `bluez_input` 节点，显示设备名
- **外部音源独立音量**：单独调手机推流的音量，**不影响游戏声音**
- **AVRCP 元数据**：显示歌名 / 歌手 / 专辑 / 进度 / 播放状态（Deck 屏幕不再黑着）
- **音频焦点策略**：与游戏共存 / 接收端优先 / 手动
- **编码器可见性**：显示当前是 SBC / SBC-XQ / AAC / LDAC / aptX
- **延迟档位**：低延迟 60ms / 均衡 120ms / 抗卡顿 240ms
- **静音自动断开**：手机放完歌忘断开时自动收尾（省电、避免吞通知）
- **音量归一化**：记录基线，跳变超 25% 时提示

### 均衡器

- **5 个预设**：平直 / 低音增强 / 人声清晰 / 明亮通透 / 等响补偿
- **AutoEQ / Squiglink 导入**：粘贴 `ParametricEQ.txt` 即可
- 用 PipeWire **内置** `param_eq`，零外部插件依赖
- EQ 之后串了一个 `clamp` 限幅器，防止增益过头削波（内置零延迟硬限幅）

### 多输出

- **多输出同步**：内置喇叭 + 蓝牙耳机 + 有线耳机同时出声（`combine-stream`）

### 诊断

- **12 项自检**：从「检测到适配器」到「后端模块全部加载」，明确的 ✅/❌
- **一键复制诊断报告**：纯文本，直接贴给作者
- 适配器原始信息、`wpctl status`、插件日志
- **Wi-Fi 干扰检测**：识别 2.4GHz Wi-Fi —— 蓝牙音频卡顿的头号原因

---

## 安装

### Decky 商店 / ZIP（推荐）

1. Decky 设置 → 开发者 → 打开 **Developer Mode**
2. 出现 **Install Plugin from ZIP** → 选 `decky-bt-speaker.zip`
3. 回到 QAM，插件列表里出现「Bluetooth Speaker」

### SSH 推送

```bash
pnpm install && pnpm run build
python pack.py

scp ../decky-bt-speaker.zip deck@steamdeck:~/
ssh deck@steamdeck
unzip -o ~/decky-bt-speaker.zip -d ~/homebrew/plugins/
sudo systemctl restart plugin_loader
```

### 本地开发

```bash
pnpm install
pnpm run watch          # 改动即重建
python tests_offline.py # 后端逻辑自检（不需要 Deck）
python pack.py          # 打包
```

---

## 使用

1. QAM（`···`）→「Bluetooth Speaker」→ 打开 **允许设备发现并连接**
2. 全屏页 → **设置** → 打开 **「音箱优化」**（写一次 WirePlumber 配置）
3. 手机蓝牙里搜 `Steam Deck`，配对
4. 放歌，声音从 Deck 出来
5. 想调音色？全屏页 → **均衡器** → 选个预设

第 2 步是**唯一**需要去一次全屏页的操作。之后 QAM 面板按使用意图分成 5 页，
想找的东西最多隔一次点击：

| 分页 | 内容 |
|---|---|
| **播放** | 曲目卡片与进度、音量、增益 |
| **连接** | 可发现开关、已连接设备、A2DP 协商 |
| **音质** | 编码器预设、延迟档位、均衡器预设 |
| **电源** | 息屏、静音后自动断开 |
| **更多** | 自动启动 / 保活 / 唤醒恢复 / 多输出、诊断、全屏入口 |

状态徽章和版本号在每一页都可见。

全屏页是高级控制台：扫描配对、AutoEQ 导入、均衡器曲线、音箱优化、
抖动排查、12 项自检、日志查看。它们都需要屏幕宽度，所以放在那里。

> 💡 首次配对建议在桌面模式试一次。个别手机（尤其 iOS）在游戏模式全屏时配对弹窗可能被 Steam 界面挡住。

### 在插件里配对

全屏页 → **已配对设备** → **搜索附近设备**（扫描 20 秒）→ 点 **配对**。不用退出插件去系统蓝牙设置。

如果报「配对码 / 通行密钥不正确」，点 **修复配对** —— 它会清除 Deck 端保存的旧绑定密钥再重新配对。

---

## 原理

```
手机 / 电脑                         Steam Deck (SteamOS)
┌──────────┐   A2DP (SBC/AAC)   ┌──────────────────────────────┐
│ 音乐 App │ ─────────────────▶ │ BlueZ ──▶ PipeWire           │
└──────────┘   蓝牙 2.4GHz       │   bluez_input.<MAC> 节点      │
                                  │        │                     │
                                  │        ▼                     │
                                  │  默认 sink（内置扬声器）       │
                                  └──────────────────────────────┘
```

> **方向很重要**：Deck **当音箱**时出现的是 `bluez_input.*`（外部推流进来）；Deck **连耳机**时是 `bluez_output.*`。

| 层 | 用什么 | 作用 |
|---|---|---|
| 蓝牙适配器 | `bluetoothctl` / `busctl set-property` | 上电、可发现、改名、`DiscoverableTimeout=0` |
| 配对 | 常驻 `bluetoothctl --agent=NoInputNoOutput` | 免 PIN |
| 设备 | `bluetoothctl devices/info/connect/disconnect/remove` | 列表与连接管理 |
| 音量 | `wpctl set-volume`（相对语法 `N%+`） | 不需要读当前值 |
| 元数据 | `busctl get-property org.bluez ... MediaPlayer1` | 曲目信息 |
| 睡眠 | `busctl monitor` / `gdbus monitor` | 唤醒恢复 |
| 息屏保活 | `systemd-inhibit --what=idle:sleep --mode=block` | 息屏时蓝牙不断 |
| 均衡 | `libpipewire-module-filter-chain` + `param_eq` + `clamp` | EQ 与抗削波 |
| 多输出 | `libpipewire-module-combine-stream` | 同步出声 |

### 配置写在哪

| 文件 | 内容 |
|---|---|
| `~/.config/wireplumber/wireplumber.conf.d/50-bt-speaker.conf` | 音箱优化（roles / hw-volume / autoswitch） |
| `~/.config/wireplumber/wireplumber.conf.d/55-bt-speaker-quality.conf` | 编码器优先级 + 重采样质量 |
| `~/.config/wireplumber/wireplumber.conf.d/70-bt-speaker-latency.conf` | 延迟档位 |
| `~/.config/pipewire/pipewire.conf.d/60-bt-speaker-eq.conf` | 均衡器 |
| `~/.config/pipewire/pipewire.conf.d/70-bt-speaker-combine.conf` | 多输出 |

**全部在用户目录**，不需要 root，不受 SteamOS 升级的 `/etc` 保留清单影响。

---

## 已知限制

### ⚠️ 最重要：在这台 Deck 上蓝牙接收不工作（原因未完全确定）

**实测现象**：设备可以连上、transport 可以建立、卡也会创建，但卡上只有
`off` 和 `audio-gateway` 两个 profile，**没有 `a2dp-sink`**，所以没有 sink
节点，没有声音。

BlueZ 日志：

```
bluetoothd: src/service.c:btd_service_connect()
    a2dp-sink profile connect failed for <MAC>: Protocol not available
```

### 已经查清的部分

**A2DP Sink 的协议协商本身是成功的**。用 `dbus-monitor` 抓到的完整序列：

```
ClearConfiguration  /MediaEndpoint/A2DPSink/aac
SelectConfiguration /MediaEndpoint/A2DPSink/aac
SetConfiguration    /MediaEndpoint/A2DPSink/aac
```

`SetConfiguration` 的参数确认无误：

```
UUID: 0000110b-0000-1000-8000-00805f9b34fb   ← Audio Sink
Codec: 2 (AAC)
Configuration: 80 00 84 83 e8 00
State: idle
```

spa-bluez5 侧也确认：`endpoint_set_configuration: codec:aac, validate conf channels:2`。

**但 transport 建立后 15 秒被释放，期间没有任何 `Acquire()` 调用** ——
PipeWire 建了 transport 对象，没去真正获取它。

设备的 profile 掩码是 `0x18c`，解码为 `A2DP_DUPLEX | HEADSET_HEAD_UNIT |
HFP_HF | HFP_AG` —— **`A2DP_SINK`（0x1）没有置位**。而 `bluez5.roles`
配置无论怎么改都不影响这个掩码。

### 已经排除的 12 个假设

对端问题（手机交叉验证）、插件配置写错、其他配置干扰、PipeWire EQ 干扰、
编码器缺依赖（`dlopen` 正常）、BlueZ 不支持 Audio Sink（`SupportedUUIDs`
含 `0000110b`）、端点未注册（`A2DPSink/aac` + `/sbc` 均已注册）、用户配置
目录未加载（`roles="[ ]"` 能让卡消失，证明被加载）、配置文件名排序、
`enable-a2dp-duplex`、直接改系统 `bluez.conf`（反而让卡完全消失）、
所有可能的 profile 名（全部 `No such entity`）。

完整过程见 [A2DP_SINK_INVESTIGATION.md](A2DP_SINK_INVESTIGATION.md)。

### 为什么没有继续修

剩下的方向需要读 PipeWire 1.6.8 的 `bluez5-dbus.c` 源码或 `strace` 跟踪
`Acquire()`，即使找到原因，修法可能也需要改 PipeWire 本身 —— 这超出了一个
Decky 插件的范围。

**插件的应对（v3.9.7+）**：不再显示永远不会好的「正在协商」，而是直接告知：

> 当前系统无法接收蓝牙音频
> 设备已连接，但这个 SteamOS 版本根本不会为它创建 A2DP Sink profile，
> 因此无法接收音频。等待或重连都不会解决。请改用 3.5mm 线或 USB 声卡。

> 💡 **如果你的 Deck 上它能用**，那很好 —— 这些配置在更早的 SteamOS 上
> 是可用的。插件还有设备管理、音质与 EQ、息屏与休眠抑制、多输出同步等
> 功能，那些都在 v3.9.x 里验证过。

### 协议级（无解，只能告知）

- **同一适配器同一时刻只能有一个 A2DP 源设备**。AVDTP v1.3 §5.3 规定一个本地 SEP 只能连一个远端 SEP；PipeWire 作者 Wim Taymans 的提交原文：「bluez5: endpoint can be used only by one device at a time ... Trying to have it connected to multiple remotes either fails or causes misbehavior later on」（[a58d815](https://gitlab.freedesktop.org/pipewire/pipewire/-/commits/a58d8150249c31d3bb37844ec98563eddd5cf143/spa/plugins)）。
  > 网上「no real limit to the number of inputs」的说法，指的是多台设备可以同时保持 ACL 连接，但**同一时刻只有一条 A2DP 流能真正出声**。
- **有 150–300ms 延迟**。看视频会轻微口型不同步，音乐没问题。
- **编码以 SBC 为主**。AAC / LDAC / aptX 能否协商取决于手机端。
- **不支持麦克风回传**。只开 A2DP Sink，没开 HFP AG。
- **建议手机端音量拉满**，由 Deck 侧调 —— 很多手机不把 sink 的音量当回事。

### 息屏：真关屏，且 Deck 不会自己睡过去

从 **v3.4.0** 起这两半都解决了，并且都在真机上验证过
（Steam Deck LCD、SteamOS 3.9.5、游戏模式、电池供电、非特权用户）。

**面板是真的关掉了。** 老办法（背光压到最低 + 盖黑幕）并没有关屏：
`brightness=0` 会被驱动钳住，`bl_power` 是 root 只读、`chmod` 之后也不生效，
显示输出全程还是 `DPMS On`。现在插件只对内屏发 Gamescope 的
`display_sleep` 请求：

```
关屏前:  dpms=On   enabled=enabled
关屏中:  dpms=Off  enabled=disabled   ← 背光真的灭了
关屏后:  dpms=On   enabled=enabled
```

如果 Gamescope 不可用（桌面模式，或将来私有协议变了），插件会退回调暗，
并在界面上说明，而不是假装关掉了面板。

**Deck 不会因为闲置而挂起了。** 之前的 `systemd-inhibit --mode=block` 锁会被
polkit 拒绝（`block` 类型需要登录会话内的进程，而 Decky 后端在会话之外），
那正是用户看到的 `access denied`。现在改为持有 Steam 自己的
`org.freedesktop.ScreenSaver.Inhibit` cookie。同一台 Deck 上的实测：

| 条件 | 结果 |
|---|---|
| 不拿 cookie（对照组） | 294 秒变暗，15 分钟挂起 |
| Valve `LowPowerMode1` handle | 仍然 15 分钟挂起 |
| logind `block` 锁 | `Access denied` |
| **持有 Steam cookie，17 分钟** | **不变暗、不挂起，音频全程不断** |
| 持有时手动按电源键 | 仍然允许（`BlockInhibited` 为空） |

cookie 的生命周期等于申请它的那条 D-Bus 连接，所以插件维持一条长连接
（`dbusmini.py`，纯标准库）。一次性 `busctl` 调用**不行**——进程退出即断开，
cookie 立刻被释放。

持有期间的代价：**60 秒内 0.000 秒 CPU、1 次唤醒**，内存多约 4 MB。
没有任何轮询，连接空闲时是阻塞的。

手动休眠、电源键和合盖行为完全不受影响——这个抑制只覆盖 idle，
不碰 `handle-power-key` / `handle-lid-switch`。

### 屏幕会保持关多久

屏幕关多久取决于**音频还在不在放**，而不是定时器：看护每 5 秒采样一次，
所以你一直放，Deck 就一直黑着。

两种情况它会自己亮回来：

- 连续 5 分钟没有音频（`IDLE_RESTORE_SECONDS`）——你大概不听了，
  与其让你对着黑屏，不如把屏幕还给你
- 累计 12 小时（`MAX_DIM_SECONDS`）——绝对上限，防止被遗忘的 Deck 永远黑着

任何输入（按键、触摸屏、手柄）都会立刻唤醒，这是主路径，和上面两个计时器无关。

v3.4.1 之前这里是个写死的 5 分钟定时器，即使还在放歌也会触发，
这就是「放着放着屏幕自己亮了」的原因。

### 禁用插件不会让 Deck 失去蓝牙音箱能力

SteamOS 3.7+ 自带的 WirePlumber 默认 `bluez5.roles` 里就含 `a2dp_sink`——
**不装这个插件，Deck 也能当蓝牙音箱**。插件加的是**易用性**：不过期的可发现、
插件内配对、跨睡眠恢复、编码器/延迟调优、均衡器等等。

也就是说：**禁用或卸载插件，不会阻止已经配对过的手机重新连上来放歌。**
这是预期行为，不是残留状态。

插件卸载时只停自己的后台工作（配对 agent、保活循环、睡眠监听、息屏会话），
**刻意不动系统状态**：不断开你的设备、不改 BlueZ 属性、不关适配器。
你自己连着的蓝牙耳机不归它管，卸载时把它断掉只会比它原本想解决的问题更糟。

想彻底让 Deck 不再当音箱，请在手机的蓝牙设置里取消配对，或者在 Deck 上
直接关掉蓝牙。

### 上游 bug（只能缓解）

- 双角色蓝牙设备可能被协商成 `audio-gateway`，表现为「连上了没声音」。这是 [wireplumber#969](https://gitlab.freedesktop.org/pipewire/wireplumber/-/work_items/969) / [bluez#1922](https://github.com/bluez/bluez/issues/1922) 的上游回归，在 BlueZ 5.86/5.87/5.88 上反复出现。「音箱优化」能缓解，无法根治。

### 版本参考

| SteamOS | PipeWire | WirePlumber | BlueZ |
|---|---|---|---|
| 3.7.x | 1.2.7 | 0.5.7 | 5.79 |
| 3.8.10 | 1.6.4 | 0.5.14 | 5.83 |
| 3.9.7 | 1.6.8 | 0.5.18 | 5.87 |

> WirePlumber 0.5.7 与 0.5.18 的蓝牙行为有差异，网上旧教程的参数名可能对不上。

---

## 排查

全屏页 → **诊断**：

- **13 项自检**，每项明确的 ✅/❌
- **复制诊断报告**：纯文本，直接贴给作者
- 后端模块加载状态（10 个模块逐个显示）
- `bluetoothctl show` 原始输出
- `wpctl status`
- 插件日志

日志路径：`~/homebrew/logs/decky-bt-speaker/bt-speaker.log`

| 现象 | 处理 |
|---|---|
| 手机搜不到 | 检查「可被发现」；确认保活开着 |
| 配对要 PIN | 诊断页看「配对 agent」是否 ✅，重开开关 |
| **连上了，但电脑/手机里找不到这台 Deck 作为音箱** | 头几秒是正常的：蓝牙链路已通，但 A2DP 还在协商（SDP + AVDTP + 建卡，通常 1~6 秒）。v2.9.0 会显示「正在协商音频」。如果一直不就绪，点「强制切到 A2DP 接收模式」。 |
| 连上没声音 | ①开「音箱优化」再重连 ②检查默认输出 ③手机音量不是 0 |
| 声音发闷像打电话 | 掉到 HFP 单声道了。开「音箱优化」，并在手机蓝牙设置里关掉「通话音频」 |
| 声音断续 | 2.4GHz 干扰，远离路由器 / USB 3.0；或用 5GHz Wi-Fi |
| 切 EQ 后没声音 | PipeWire 重启需要一两秒，等一下；还不行就重启 Deck |
| 合盖再开盖失联 | 确认「睡眠唤醒后自动恢复」开着，诊断页看已捕获事件数 |
| **息屏几分钟后蓝牙自动断** | Deck 在闲置计时器上睡着了，不是蓝牙问题。v3.4.0+ 息屏时持有 Steam 自己的 `ScreenSaver.Inhibit` cookie。若仍出现，看诊断页的 `chk.inhibit` —— cookie 被拒的话，就去 Steam > 设置 > 电源 把「闲置后休眠」关掉 |
| **插件面板报错、完全打不开** | 若报 TypeError: DFL.xxx is not a function，说明 Decky loader 比插件预期的旧。v2.8.2 已修复 —— 不在模块顶层调宿主 API，缺失时静默降级。请更新插件。 |
| 音量滑条显示 0% | v2.4.3+ 已修复 —— 改成相对调节按钮 |

---

## 开发

```
decky-bt-speaker/
├── main.py              # 后端入口（Plugin 类 / RPC / 生命周期）
├── btutil.py            # 通用工具（MAC 归一化 / 命令执行 / 设备名推断）
├── bt.py                # BlueZ + PipeWire 封装
├── screen.py            # 息屏（背光 sysfs）
├── inhibit.py           # 休眠抑制（Steam cookie，降级到 logind 锁）
├── gamescope.py         # 内屏真关屏（Gamescope display_sleep，纯标准库）
├── dbusmini.py          # 最小 D-Bus 客户端（长连接持有 cookie）
├── power.py             # 睡眠/唤醒监听
├── nodes.py             # PipeWire 节点图解析
├── focus.py             # 音频焦点 / 编码器
├── silence.py           # 静音守卫 / 音量归一化
├── eq.py                # 均衡器（filter-chain + param_eq + clamp）
├── output.py            # 延迟档位 / 多输出同步
├── metadata.py          # AVRCP 元数据
├── quality.py           # 编码器预设 / 重采样质量
├── wifi.py              # Wi-Fi 频段 / 干扰检测
├── pack.py              # 打包（含漏包自检）
├── tests_offline.py     # 离线自检（200+ 项，不需要 Deck）
├── tests_dbus.py        # D-Bus / Gamescope 线协议与安全边界
├── tests_i18n.py        # 中英词典一致性检查
├── src/
│   ├── index.tsx        # definePlugin
│   ├── backend.ts       # RPC 封装
│   ├── theme.ts         # 设计令牌（颜色 / 间距 / 字号 / 圆角）
│   ├── styles.ts        # 全局样式注入（动画 / 滚动条）
│   ├── components.tsx   # 通用控件（Btn / Pill / Toggle / Card …）
│   ├── store.ts         # 状态单例 + 自适应轮询
│   ├── i18n.ts          # 中英双语词典
│   ├── types.ts         # TS 类型
│   ├── uiComposition.ts # Steam 内部合成层 hook（遮罩盖住顶栏）
│   └── views/
│       ├── Speaker.tsx        # QAM 外壳（状态 + 分页条 + 内容分发）
│       ├── qam/               # 每个 QAM 分页一个文件
│       │   ├── QamTabs.tsx    #   分页条（手写，原因见 CHANGELOG）
│       │   ├── QamConnect.tsx #   连接页
│       │   ├── QamAudio.tsx   #   音质页
│       │   ├── QamPower.tsx   #   电源页
│       │   └── QamMore.tsx    #   更多页
│       ├── DimOverlay.tsx     # 息屏遮罩（含手柄捕获）
│       ├── BtSpeakerPage.tsx  # 全屏页壳层（布局 + Tab 切换）
│       └── page/              # 每个 Tab 一个文件
│           ├── DevicesTab.tsx
│           ├── SettingsTab.tsx
│           ├── EqTab.tsx
│           └── DiagTab.tsx
└── docs/
    ├── 功能拓展与竞品调研.md
    └── 商店提交指南.md
```

```bash
pnpm run typecheck      # 类型检查
pnpm run build          # 构建 dist/index.js
python tests_offline.py # 后端自检
python pack.py          # 打包 zip
```

### 几条硬性约束

1. **后端只用标准库**。Decky 后端是 PyInstaller 冻结环境，`dbus-python` 等第三方包 import 不到。
2. **命令探测走绝对路径**。Decky v3.2.6 之前子进程不继承 PATH。
3. **不用 `wpctl set-default` 做自动切换**。那个选择会被永久记住且获得 +30000 优先级加成，压过所有 `priority.session`，用户之后怎么切都会被抢回去（见 [GNOME #3800](https://gitlab.gnome.org/GNOME/gnome-control-center/-/work_items/3800)）。
4. **子进程必须带会话环境变量**。Decky 后端不继承 `XDG_RUNTIME_DIR`，缺了它 `wpctl` / `pactl` / `systemctl --user` 全部失败。`run_cmd()` 统一注入 `XDG_RUNTIME_DIR`、`DBUS_SESSION_BUS_ADDRESS`、`PIPEWIRE_RUNTIME_DIR`。
5. **`flags` 写 `"root"` 不是 `"_root"`**。官方模板写的是 `_root`，但 loader 源码实际判断的是 `"root"`。本插件不需要 root，`flags: []`。
6. **zip 里必须有 `package.json` 且 `"type": "module"`**。缺了 Decky 会退回旧版 IIFE 用 `eval()` 加载，ESM 产物直接抛 `SyntaxError: Unexpected token 'export'`。
7. **常驻用 `systemctl --user`**，不要为常驻加 root flag。

---

## 版本历史

见 [CHANGELOG.md](CHANGELOG.md)。当前 **v3.9.0**。

| 版本 | 内容 |
|---|---|
| 1.0.0 | 基础：QAM / 设备管理 / 免 PIN 配对 / 保活 / 音箱优化 |
| 1.1.0 | 跨睡眠保活与自动重连 |
| 1.2.0 | 谁在放歌 + 外部音源独立音量 |
| 1.3.0 | 音频焦点策略 + 编码器可见性 |
| 1.4.0 | 静音自动断开 + 音量归一化 |
| 1.5.0 | 均衡器 + AutoEQ 导入 |
| 1.6.0 | 延迟档位 + 多输出同步 |
| 1.7.0 | AVRCP 元数据 |
| 2.0.0 | 诊断完善 + 报告导出 + 文档重写 |
| 2.0.1 | 修复 zip 漏打 `package.json`（ESM/IIFE 加载） |
| 2.0.3 | 真机修复：PipeWire 重启 / 配对码 / 安全区 |
| 2.0.4 | 音量增益 |
| 2.0.5 | 平直 EQ 不再挂空虚拟 sink |
| 2.1.0 | 插件内搜索配对 |
| 2.1.1 | 抗爆音（`clamp`）+ 抗卡顿缓冲 |
| 2.2.1 | 音量同步 / 布局遮挡 / 编码器优化 |
| 2.3.0 | 无名称设备友好标签 + 中英双语 |
| 2.4.0 | 依赖升级 / 轮询节流 / 设置类型校验 |
| 2.4.1 | `auto_gain` 不再抢控制权 |
| 2.4.2 | `run_cmd` 注入会话环境变量 |
| 2.4.3 | 删音量滑条，改相对调节按钮 |
| 2.4.4 | 外部音源滑条也删掉 |
| 2.4.5 | 卸载加快（不等子进程退出） |
| 2.5.0 | 界面完全英文化（后端只回 i18n key，不回文案） |
| 2.5.1 | 修好无名称设备过滤；历史已配对设备也能搜到 |
| 2.5.2 | 过滤开关也作用于已配对列表 |
| 2.5.3 | MAC 归一化（冒号 / 横线 / 点分 / 纯十六进制） |
| 2.5.4 | 单设备信任 / 取消信任 |
| 2.5.5 | 电脑推流声音小 —— 从 `hw-volume` 移除 `a2dp_sink` |
| 2.6.0 | 完整蓝牙设备管理（连接 / 断开 / 配对 / 移除 / 拉黑） |
| 2.7.0 | 息屏当音箱（硬件背光） |
| 2.7.1 | 优先 `bl_power` + 回读验证；遮罩铺满全屏 |
| 2.7.2 | 流式扫描；无名称设备开关；后端英文化收尾 |
| 2.8.0 | **息屏后蓝牙不再断** —— logind 休眠抑制锁 + 链路看护；`UIComposition` 遮罩；手柄唤醒 |
| 2.8.1 | 删掉误导性的「修复 bl_power 权限」按钮（驱动根本不认它） |
| 2.8.2 | **修复插件完全无法加载** —— 禁止在模块顶层调宿主 API（DFL.findVar）；遮罩改挂全局组件 |
| 2.8.3 | QAM 底部显示版本号+构建时间（一眼看出跑的是哪一版）；新增 tests_bundle.py 用假旧版 loader 真实加载产物 |
| 2.9.0 | A2DP 协商过程可见（显示「正在协商音频」）并等待接收 profile；卡住时可一键强制切换 |
| 2.9.1 | A2DP 就绪改用 bluez_input 节点判定（强判据），不再只信卡片 profile 名 |
| 2.9.2 | （已并入 2.9.3） |
| 2.9.3 | 息屏时先收起 QAM 并把遮罩提到 OverlayQAM 层；A2DP 判据改从 pw-dump 读 node.name（原来在 wpctl status 里搜，永远搜不到） |
| 3.0.0 | **结构与视觉重构（不改功能）** —— 设计令牌层、按 Tab 拆分、`dimsession.py`；删掉约 60 行音量死代码 |
| 3.0.1 | 修 `DimSession` 崩溃（`self.dim.session`）+ 新增 AST / RPC 冒烟测试 |
| 3.1.0 | 预设列表（音质/延迟/EQ）完全本地化 —— 后端只返回 i18n key；配置文件注释改中英双语 |
| 3.1.1 | 真机截图（隐私已打码）+ 修好失效的 publish.image |
| 3.2.0 | QAM「正在播放」改成纯信息卡片（曲名/歌手/进度条）；删掉外部源音量按钮 —— 它控制不了手机音量 |
| 3.2.1 | 修「对端设备未提供曲目信息」—— player 的 D-Bus 路径原来是猜的（hci0/player0），现改为 busctl tree 动态发现 |
| 3.2.2 | 修曲名显示成八进制反斜杠数字、状态徽章带 s " 前缀 |
| 3.3.0 | 轮询开销减半（17 → 8 个进程）：pactl/pw-dump/wpctl 共享读取缓存、版本号与 player 树缓存、busctl 多属性合并；status() 改并发；进度条平滑插值；手柄按键不再双触发、不再静默吞错；修掉息屏后可能永久黑屏的隐患 |
| 3.3.1 | 修掉一个能卡死整个插件的死循环（八进制解码）；内置麦克风不再被误判为蓝牙源；多输出 sink 列表不再永远为空；多卡时 A2DP 选对卡；音质预设不再把「对端抢音量」带回来；重采样配置移到真正生效的 PipeWire 目录 |
| 3.3.2 | 商店合规清理：dist/ 不再入库（商店 CI 自己构建）、LICENSE 换成 BSD 3-Clause 并保留模板版权、新增 `tests_store.py` 合规自检 |
| 3.3.5 | 只留真修复、撤掉一次方向错误的尝试：暂停的曲目不再被误报成「正在协商音频」（链路一直是好的） |
| 3.3.6 | 后端所有面向用户的字符串改为英文 —— 日志和异常信息正是用户求助时要粘贴的东西（#1206 审核意见） |
| 3.3.7 | 拿不到防挂起锁时说人话，不再把 systemd 的 `access denied` 直接甩给用户（#1206 反馈） |
| 3.4.0 | **真关屏 + 真防休眠（真机验证）**：改用 Gamescope `display_sleep` 让内屏 `DPMS Off`（背光真的灭），不再只是压亮度盖黑幕；改用 Steam `ScreenSaver.Inhibit` cookie 阻止空闲休眠（logind block 锁被 polkit 拒绝，就是那个 `access denied`）；cookie 靠纯标准库的长连接持有，静置 CPU 占用 0 |
| 3.4.1 | **修息屏 5~10 分钟自动亮回**：判据从「息屏多久」改成「多久没音频」——有音频就一直息屏，停了 5 分钟才恢复；删掉前端写死的 5 分钟定时器（它和后端 guard 各触发一次）；新增 12 小时绝对上限 |
| 3.4.2 | **修播放中爆音 / 突然没声音**：用户级 WirePlumber 配置里的 `bluez5.roles` / `bluez5.codecs` 写成了数组，而系统写的是字符串，WirePlumber 0.5.18 合并时类型不兼容**整条跳过** —— 配置从未生效，设备被协商成 `audio-gateway`、编码一直用 `aptx_hd`。改成字符串后真机确认：合并警告消失、适配器只剩 A2DP 两角色、编码随预设切换 |
| 3.4.3 | **修息屏卡死、屏幕再也亮不回来**：关屏状态存在 Gamescope 合成器里，插件一重启就全忘了（进程内的定时器救不了已经死掉的进程）。三层兜底：启动时读 DRM 状态自愈、进程外的 systemd 用户定时器、心跳判据（音频不是可用信号 —— 手机连着不放歌时 `bluez_input` 依然是 `state=running`） |
| 3.4.4 | **修看护每 2 分钟把活着的插件唤醒一次**：插件和看护盯的不是同一个心跳文件（`/tmp/...` vs `/run/user/1000/...`），因为 Decky 后端没有 `XDG_RUNTIME_DIR`。改成单一固定绝对路径，并给 `systemctl --user` 补上会话环境变量 |
| 3.5.0 | **QAM 优先：三个真正常改的设置不用再跳全屏页** —— 编码器、延迟档位、静音断开搬进 QAM 面板，用原生下拉和防抖滑杆。全屏页保留为高级控制台（扫描配对、AutoEQ 导入、诊断、日志都需要宽度）。另在 QAM 加了「一键复制诊断报告」，报问题时不用离开游戏 |
| 3.6.0 | **QAM 面板分页** —— 按使用意图分成 5 页（播放 / 连接 / 音质 / 电源 / 更多），不再是一条只会越堆越长的列表。播放页放曲目卡片、音量、增益；连接页放可发现、已连接设备、A2DP 协商；音质页放编码器、延迟、均衡器；电源页放息屏与静音断开；更多页放一次性开关和诊断入口。状态徽章和版本号在每页都可见。分页条是手写的，因为 `@decky/ui` 的 `Tabs` 是为全屏页设计的、4 个英文标签在 415px 里会溢出；均分宽度保证切换时整条不跳动。当前页刻意不持久化 —— 每次打开 QAM 都从播放页开始 |
| 3.7.0 | **修两个 QAM 导航 bug，并按 SteamOS 语言重做视觉** —— 选编码器/延迟会关掉整个插件面板（原生弹出菜单交还焦点失败时，Steam 兜底收起侧栏），改成无弹出菜单的内联选项行；扫描配对从「跳全屏页」改为在 QAM 内完成；打开全屏页先收起侧栏，返回时回到插件而不是主菜单。视觉上：18px 胶囊圆角改为 3~4px 近方角，半透明白底改为不透明深色阶，强调色改用 Steam 的蓝，两处 Tab 条都改成「文字 + 底部指示线」 |
| 3.9.0 | **少轮询、四个分页、一键修复** —— 面板收起后完全停止轮询（原来每 30 秒跑一次 `status()`，每次 fork 十几个进程）；「电源」页按**使用频率**而非功能类别拆分，息屏提到播放页快捷栏、静音断开移到「更多」；BlueZ 错误现在直接带一个执行修复的按钮；编码器名终于从 `MediaTransport1` 读取，而不是那个只写着 `audio-gateway` 的 PipeWire profile 标签 |
| 3.8.8 | **曲目信息和时长是两个独立判断** —— 播放页显示曲名歌手，下面却写「对端设备未提供曲目信息」，因为进度条和那句提示共用一个条件。时长为 0 有两种含义：「没有元数据」和「有元数据但没有时长」（AVRCP 用 `0xFFFFFFFF` 表示未知），现在分开了 |
| 3.8.7 | **`0xFFFFFFFF` 是 AVRCP 的「时长未知」哨兵值** —— 一首 3 分钟的歌显示成 71:34，因为哨兵值按微秒换算后是 4294 秒，正好落在上一版「超过 2 小时」的阈值之内。现在按规范精确匹配哨兵值，不再靠经验阈值猜 |
| 3.8.6 | **AVRCP 的时长单位是微秒，不是毫秒** —— 数值放大了 1000 倍，所以显示成 712582:47。而 `Position` 确实是毫秒（BlueZ 的不一致），测试里专门锁住了这个差异 |
| 3.8.5 | **「能出声但界面说没在播放」** —— live 检测读的是 `wpctl status`，而它的 Sources 分节从不列 `bluez_input` 节点，那个节点只在 `pw-dump` 里。结果「正在播放」一直是空的、前端按慢间隔轮询、音量归一化从未生效。现在改用 `pw-dump`，和 `a2dp.has_input_node` 同一个数据源 |
| 3.8.4 | **BlueZ 错误码翻译成人话和处置动作** —— 不再是 `org.bluez.Error.Failed br-connection-unknown`，而是告诉用户发生了什么、该怎么做（在手机上忘记这台 Deck 再重配、等几秒再试、切到稳定优先……）。覆盖 12 种常见错误；认不出的仍然显示原文，而不是给一个猜的指引 |
| 3.8.3 | **三个预设 RPC 抛 `KeyError: 'label'`** —— 切换延迟档位、编码器、均衡器其实都生效了，但 RPC 返回错误，前端弹「失败」提示，用户以为没切成而反复点。后端读的是 `PRESETS[key]["label"]`，而这些表里只有 `label_key`（i18n key）。现在回传 key 让前端翻译 |
| 3.8.2 | **`wpctl status` 的 Video 区块被当成音频设备** —— Video 下也有 `Sources:`，里面是 gamescope（`Video/Source`），而解析器只按二级标题切分，于是 gamescope 进了音频 sources 被当成外部音源：播放页显示虚假「正在播放」，自动增益每 2 秒重试改它的音量导致日志刷屏，前端还永远按 2 秒高频轮询。现在只收集 Audio 区块内的节点，并对没有顶层区块的老版 `wpctl` 输出做了兼容 |
| 3.8.1 | **真机截图暴露的 4 个 bug** —— 插件自己的均衡器节点（`filter-chain-capture`）被误判成外部音源，导致没连手机却显示「正在播放」（前端还因此永远按 2 秒高频轮询）；蓝牙耳机显示成笔记本图标，因为只认 BlueZ `Icon` 里的 `phone`；电源页标题重复打印两遍；音质页太高把延迟档位挤出屏幕，现在只有选中项显示描述 |
| 3.8.0 | **全屏页删除 —— 所有功能并入 QAM 的 5 个分页** —— 设备（改名、扫描、已配对列表，点 `⋯` 展开信任/修复/重新配对/移除）、音质（预设内联，AutoEQ 粘贴折叠）、电源，以及「更多」页（行为开关常显，音频优化/高级/诊断折叠）。删掉第二个界面同时消灭了 10 处「两边都能改同一设置、值会互相打架」的问题 |

---

## 致谢

- [WirePlumber 蓝牙配置文档](https://pipewire.pages.freedesktop.org/wireplumber/daemon/configuration/bluetooth.html)
- [pipewire-props(7)](https://man.archlinux.org/man/pipewire-props.7)
- [PipeWire filter-chain / combine-stream / loopback](https://docs.pipewire.org/)
- [Xe Iaso：A Steam Deck can be a Bluetooth speaker](https://xeiaso.net/notes/2026/steam-deck-bluetooth-speaker/)
- [pw_wp_bluetooth_rpi_speaker](https://github.com/fdanis-oss/pw_wp_bluetooth_rpi_speaker) —— PipeWire 维护者本人的 A2DP sink 参考实现
- [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)

---

## License

MIT © 大肥鱼
