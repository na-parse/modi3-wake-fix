# modi3-wake-fix

Restore audio on a **Schiit Modi 3** after Windows wakes from sleep — with one
hotkey.

If your Modi 3 comes back silent (or with mute behaving backwards) after the PC
resumes, the reliable manual fix is to disable and re-enable the output device
in Sound settings. This automates exactly that, and binds it to
<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>D</kbd>.

---

## The problem

After a sleep/resume cycle, the DAC occasionally ends up in a state where
Windows believes the endpoint is fine but no audio reaches the device. Reported
symptoms:

- No sound at all, while Windows shows a healthy device and a moving level meter
- Mute behaviour inverted — muting produces sound, unmuting silences it

The root cause is not publicly confirmed; it presents as the DAC and the
Windows audio endpoint disagreeing about state after resume. Restarting audio
services, replugging USB, or rebooting all work, but they are slow and
disruptive. Cycling the endpoint is faster and does not interrupt anything else.

**Known affected:** Modi 3. There are scattered reports of the same behaviour on
the Modi 3+. Other Schiit USB DACs may well be affected — the script is not
hardcoded to a model, so it should work on any of them.

## The manual fix this replaces

> Settings → System → Sound → *your output device* → Audio →
> **Don't allow**, wait a moment, then **Allow**

That tears down and rebuilds the Windows audio endpoint, which re-syncs the DAC.
Roughly eight clicks and some scrolling, every time. This script does it in
about six seconds without touching your mouse.

---

## Requirements

| | |
|---|---|
| OS | Windows 11 (developed against build 10.0.26100) |
| Python | 3.10+ (developed on 3.13) |
| Package | [`pywinauto`](https://pywinauto.readthedocs.io/) |

No admin rights needed. Nothing runs in the background — the script executes
only when you press the hotkey.

## Install

```bash
git clone https://github.com/na-parse/modi3-wake-fix.git
cd modi3-wake-fix
pip install -r requirements.txt
python install_wake_fix.py
```

`install_wake_fix.py` is a guided installer. It will:

1. **Check `pywinauto`** and offer to `pip install` it if missing.
2. **List your output devices**, cross-referencing the Sound settings page
   against the registry so you can see the real hardware behind each label.
   Reading that page opens Settings, so focus is handed back to your terminal
   before anything is asked.
3. **Auto-detect the Schiit** and offer it as the default (see below).
4. **Ask for a hotkey**, warning you if another shortcut already claims it.
5. **Write** `~/.modi3-wake-fix/config.json`.
6. **Create a Start Menu shortcut** carrying the hotkey.
7. **Offer a test run** so you can confirm it works before you need it.

Sample output:

```
Step 1 of 3: output device
--------------------------
#  Device label         Reported hardware        USB ID
-  -------------------  -----------------------  -----------------  ----------
1  Main Speaker Output  Schiit Unison Modius ES  VID_30BE&PID_101A  <-- Schiit
2  Speakers             Shure Digital            VID_14ED&PID_29B6

Detected 'Main Speaker Output' as the Schiit DAC, matched on its adapter
description.
Device number or exact label [Main Speaker Output]:
```

### How the DAC is detected

Windows keeps **two** names for every audio endpoint, and this is the single
most confusing part of configuring the script:

| Name | Example | Notes |
|---|---|---|
| **Endpoint label** | `Main Speaker Output` | What Sound settings shows. You can rename it, and many people do. Says nothing about the hardware. |
| **Adapter description** | `Schiit Unison Modius ES` | What the hardware reports. Not shown in Settings. |

The script has to be configured with the **endpoint label**, because that is
what it clicks on — but the *label* is exactly the part that carries no clue
about which device is the DAC. So setup reads both from
`HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render`, matches
on the description, and hands you back the label.

Detection tries two signals, in order:

1. **Adapter description** contains both `schiit` and `modius`. A Modi 3 reports
   itself as `Schiit Unison Modius ES` regardless of the name on the box, which
   is why the product name is not what gets matched.
2. **USB vendor ID** is `30BE`, the vendor ID these DACs report. This is the
   fallback if your unit's firmware reports a description this script has not
   seen.

If neither matches, setup just asks you to pick from the list. Whatever you
type is validated against the devices that actually exist — a typo is rejected
rather than silently written into the config.

---

## Usage

Press <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>D</kbd> (or whatever you chose). The
Settings window flashes open, the toggle is cycled, the window closes, focus
returns to where you were, and a short chime plays through the repaired device.

The chime is the point: it doubles as a functional test. **If you hear it, audio
is working** — no need to look at the screen, which matters when the monitor is
switched to another input.

You can also run it directly:

```bash
python modi3_wake_fix.py                # normal run
python modi3_wake_fix.py -v             # verbose, logs to the console too
python modi3_wake_fix.py --keep-open    # leave Settings open to watch it work
python modi3_wake_fix.py --settle 3     # stay disabled longer before re-enabling
python modi3_wake_fix.py --device "Speakers"
```

### Configuration

`~/.modi3-wake-fix/config.json`, written by setup and safe to hand-edit:

```json
{
  "device": "Main Speaker Output",
  "hotkey": "D",
  "settle": 1.5,
  "sound": "C:\\Windows\\Media\\Windows Notify System Generic.wav",
  "play_sound": true,
  "restore_focus": true,
  "keep_settings_open": false
}
```

| Key | Default | Purpose |
|---|---|---|
| `device` | *(none)* | Endpoint label to cycle. Required. |
| `hotkey` | `D` | The key in <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>?</kbd>. Changing this needs a re-run of setup to update the shortcut. |
| `settle` | `1.5` | Seconds to stay disabled before re-enabling. |
| `sound` | Windows Notify System Generic | WAV played as the done cue. Anything in `C:\Windows\Media\` works. |
| `play_sound` | `true` | Play the done cue at all. |
| `restore_focus` | `true` | Re-activate the window you were in. |
| `keep_settings_open` | `false` | Leave Settings open when finished. |

Every value has a matching command-line flag that overrides it for a single
run. Boolean keys take a `--flag` / `--no-flag` pair:

| Flag | Overrides |
|---|---|
| `--device LABEL` | `device` |
| `--settle SECONDS` | `settle` |
| `--sound PATH` | `sound` |
| `--play-sound` / `--no-sound` | `play_sound` |
| `--restore-focus` / `--no-restore-focus` | `restore_focus` |
| `--keep-open` / `--no-keep-open` | `keep_settings_open` |
| `-v`, `--verbose` | — (debug logging) |

### Changing the hotkey

Re-run `python install_wake_fix.py`, or edit the shortcut directly: right-click →
Properties → Shortcut key. Windows only supports
<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>key</kbd> for shortcut hotkeys, and the
shortcut must stay in the Start Menu or on the Desktop for the hotkey to
register globally.

### Installer options

```bash
python install_wake_fix.py --list                   # show detected devices and exit
python install_wake_fix.py --device "X" --hotkey M  # non-interactive
python install_wake_fix.py --no-shortcut            # write config only
```

## Files

| Path | Purpose |
|---|---|
| `modi3_wake_fix.py` | The fix |
| `install_wake_fix.py` | Guided installer (not `setup.py` — that name belongs to setuptools, and `pip install .` would otherwise launch the wizard) |
| `modi3_config.py` | Shared paths, defaults, and config I/O |
| `requirements.txt` | The one dependency, `pywinauto` |
| `~/.modi3-wake-fix/config.json` | Your settings |
| `~/.modi3-wake-fix/modi3_wake_fix.log` | Rotating log (256 KB, 1 backup) |
| `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Modi 3 Wake Fix.lnk` | Hotkey shortcut |

Config and logs live outside the repo, so a checkout stays clean and pulling
updates never touches your settings.

---

## How it works

The Sound settings page is XAML/UWP, so it is driven through UI Automation
rather than window messages. Relevant automation IDs:

| Element | `auto_id` |
|---|---|
| Output device list | `SystemSettings_Audio_OutputCollection_ItemsControl` |
| Audio enable/disable toggle | `SystemSettings_Audio_EnableOutputDevice2_DisableButton` *or* `..._Button` |
| Confirmation flyout button | `SystemSettings_Audio_EnableOutputDevice2_ConfirmButton` |

Four behaviours worth knowing, all discovered the hard way:

1. **`auto_id` is not a state indicator.** The toggle carries
   `..._DisableButton` on a freshly loaded page, but switches to `..._Button`
   after the first click and keeps that ID in *both* states. State is read from
   the button's **label** instead — it names the action it will perform, so
   "Don't allow" means the device is currently enabled. Transitions are detected
   by waiting for the label to *change*, which is locale-independent.

2. **The confirmation flyout light-dismisses on focus loss.** Disabling the
   in-use device raises a "you might not hear any audio" flyout. It vanishes if
   focus moves, so the whole cycle must run in one process with no pause before
   confirming.

3. **The device list virtualises.** Rows that have scrolled out of view are not
   in the UIA tree at all, so enumerating devices means collecting, scrolling a
   page, and collecting again until nothing new turns up.

4. **Settings is single-instance.** Launching the `ms-settings:sound` URI
   navigates an already-open window instead of spawning a second one — which is
   why the script tracks whether *it* opened Settings, and only closes a window
   it opened.

Buttons are activated via the UIA `Invoke` pattern rather than synthetic mouse
clicks, so the physical cursor never moves.

### Focus restore

The foreground window is captured before anything else happens and re-activated
at the end, so the hotkey does not leave you staring at a window you weren't
using. Launching via `pythonw.exe` creates no window of its own, so the only
thing that ever steals focus is the script's own activation of Settings.

- **Settings gets closed** (the usual path) — Windows returns focus on its own.
  The only trick needed is a short delay, since closing is asynchronous and
  querying too early races the shutdown.
- **Settings stays open** (`--keep-open`, or a window you already had open) —
  Settings holds the foreground, so focus is taken back explicitly.
  `SetForegroundWindow` is normally refused for a process that doesn't own the
  foreground window, so the script briefly attaches to the foreground thread's
  input queue with `AttachThreadInput` to inherit that permission.

A minimised previous window is deliberately left alone rather than un-minimised.

The installer reuses the same two helpers (`foreground_hwnd` and
`restore_foreground`, which is why they are not `_private`): reading the device
list drives the same Settings window, and without the hand-back the setup
prompts would be answered into Settings instead of your terminal.

---

## Troubleshooting

Check `~/.modi3-wake-fix/modi3_wake_fix.log` first — every run is logged. When
launched via the hotkey there is no console, so a failure also raises a
self-dismissing error dialog (10 s timeout, so an unattended run can never hang
waiting for someone to click OK).

**"No output device configured"** — run `python install_wake_fix.py`.

**"Output device 'X' not found"** — the log lists the labels it did find. Run
`python install_wake_fix.py --list` to see them with their hardware
descriptions. Remember this is your *renamed* label, not the hardware name.

**Hotkey does nothing** — Explorer owns shortcut hotkeys and only registers them
at startup, so sign out and back in after creating the shortcut. Full-screen
exclusive apps can also swallow the key. Verify the shortcut itself works by
launching it from the Start Menu first.

**Device left disabled** — shouldn't happen, but if a run is interrupted between
the disable and enable steps, just run it again; it detects the disabled state
and re-enables without trying to disable first.

**No confirmation sound** — if the log says "Playing confirmation sound" with no
warning, playback succeeded and the endpoint really is silent, which means the
fix did not take. Try a longer `--settle`. If the log warns the file was not
found, point `sound` at a WAV that exists.

**Focus not restored** — the log records the result (`Focus restored to ...:
True/False`) and, at `-v`, what held the foreground on each attempt. Restore is
skipped by design if the previous window was closed or minimised meanwhile.

## Caveats

- **Windows 11 only.** Windows 10's Sound page has a different structure and
  different automation IDs.
- **en-US labels.** `Don't allow` / `Allow` are hardcoded for the final sanity
  check. On another display language, update `LABEL_WHEN_ENABLED` and
  `LABEL_WHEN_DISABLED` in `modi3_wake_fix.py`. The cycle itself is
  locale-independent; only the closing assertion is not.
- **Microsoft can rename automation IDs** in a feature update. If it breaks
  after one, re-inspect the tree and update the ID constants.
- **This is a workaround, not a fix.** It papers over the symptom from the
  Windows side. It is not a driver or firmware repair, and it will not stop the
  problem from recurring on the next resume.

## Contributing

If your Schiit DAC reports a different adapter description or USB PID, that is
genuinely useful — [open an issue][issues] with the output of
`python install_wake_fix.py --list` so detection can cover more models.

[issues]: https://github.com/na-parse/modi3-wake-fix/issues

## License

[MIT](LICENSE).
