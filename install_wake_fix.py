'''Interactive installer for modi3-wake-fix.

Discovers your audio output devices, works out which one is the Schiit DAC,
asks for a Ctrl+Alt hotkey, writes ~/.modi3-wake-fix/config.json, and creates
a Start Menu shortcut carrying that hotkey.

Run with no arguments for the guided flow, or pass --device/--hotkey to skip
the corresponding prompt.
'''

import argparse
import json
import os
import re
import subprocess
import sys
import time
import winreg
from typing import Any, Optional

import modi3_config as cfg

# =============================================================================
# Constants
# =============================================================================

# Windows only registers global hotkeys for shortcuts living in the Start
# Menu or on the Desktop, so those are also the only places worth scanning
# for an existing assignment.
SHORTCUT_FOLDERS = ('Programs', 'CommonPrograms',
                    'Desktop', 'CommonDesktopDirectory')

# Explorer's shortcut hotkeys are hardwired to Ctrl+Alt plus one more key,
# and only alphanumerics behave predictably across keyboard layouts.
HOTKEY_PATTERN = re.compile(r'^[A-Za-z0-9]$')

# Speaker icon from the Windows multimedia resource DLL, so the Start Menu
# entry looks like an audio tool rather than a generic Python script.
SHORTCUT_ICON = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                             'System32', 'mmres.dll') + ',0'

MAX_PROMPT_ATTEMPTS = 5


# =============================================================================
# Console helpers
# =============================================================================

def _heading(text: str) -> None:
    '''Print a section heading.'''
    print(f'\n{text}\n{"-" * len(text)}')


def _print_table(headers: tuple[str, ...],
                 rows: list[tuple[str, ...]]) -> None:
    '''Print rows as a fixed-width ASCII table.'''
    if not rows:
        return
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def line(cells: tuple[str, ...]) -> str:
        return '  '.join(c.ljust(widths[i]) for i, c in enumerate(cells))

    print(line(headers))
    print('  '.join('-' * w for w in widths))
    for row in rows:
        print(line(row))


def _ask(prompt: str, default: str = '') -> str:
    '''Read one line, returning default when the user just presses Enter.'''
    suffix = f' [{default}]' if default else ''
    try:
        answer = input(f'{prompt}{suffix}: ').strip()
    except EOFError:
        return default
    return answer or default


def _confirm(prompt: str, default: bool = True) -> bool:
    '''Ask a yes/no question.'''
    hint = 'Y/n' if default else 'y/N'
    try:
        answer = input(f'{prompt} [{hint}]: ').strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer.startswith('y')


# =============================================================================
# PowerShell bridge
# =============================================================================

def _run_powershell(script: str,
                    extra_env: Optional[dict[str, str]] = None) -> str:
    '''Run a PowerShell snippet and return stdout, raising on failure.

    Values are handed over as environment variables rather than interpolated
    into the script text, so device names containing quotes or dollar signs
    cannot break out of the command.
    '''
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
        capture_output=True, text=True, env=env,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or
                           f'PowerShell exited {proc.returncode}')
    return proc.stdout


# =============================================================================
# Dependencies
# =============================================================================

def ensure_pywinauto() -> bool:
    '''Make sure pywinauto is importable, offering to pip install it.'''
    try:
        import pywinauto  # noqa: F401
        return True
    except ImportError:
        pass

    print('pywinauto is required to drive the Settings window and is not '
          'installed in this interpreter:')
    print(f'  {sys.executable}')
    if not _confirm('Install it now with pip?', default=True):
        print('Install it yourself with: pip install -r requirements.txt')
        return False

    proc = subprocess.run(
        [sys.executable, '-m', 'pip', 'install', 'pywinauto'], check=False)
    if proc.returncode != 0:
        print('pip install failed; see the output above.')
        return False

    try:
        import pywinauto  # noqa: F401,F811
    except ImportError as exc:
        print(f'pywinauto still will not import: {exc}')
        return False
    return True


# =============================================================================
# Device discovery
# =============================================================================

def _prop(key: winreg.HKEYType, name: str) -> str:
    '''Read a registry string value, returning '' when it is absent.'''
    try:
        value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return ''
    return str(value)


def _read_endpoint(root: winreg.HKEYType,
                   guid: str) -> Optional[dict[str, str]]:
    '''Return the name properties for one active render endpoint.'''
    try:
        with winreg.OpenKey(root, guid) as key:
            state, _ = winreg.QueryValueEx(key, 'DeviceState')
            if state != cfg.DEVICE_STATE_ACTIVE:
                return None
            with winreg.OpenKey(key, 'Properties') as props:
                return {
                    'label': _prop(props, cfg.PROP_ENDPOINT_LABEL),
                    'adapter': _prop(props, cfg.PROP_ADAPTER_DESC),
                    'instance': _prop(props, cfg.PROP_INSTANCE_PATH),
                }
    except OSError:
        return None


def registry_endpoints() -> list[dict[str, str]]:
    '''Return every active audio output endpoint known to Windows.

    Sound settings only shows the endpoint label, which is renameable and so
    says nothing about the hardware. The registry keeps the label and the
    adapter description side by side, which is what makes it possible to
    point at "Main Speaker Output" and know it is the Schiit.
    '''
    endpoints: list[dict[str, str]] = []
    try:
        root = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, cfg.MMDEVICES_RENDER_KEY, 0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except OSError as exc:
        print(f'Could not read the audio endpoint registry: {exc}')
        return endpoints

    with root:
        index = 0
        while True:
            try:
                guid = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            entry = _read_endpoint(root, guid)
            if entry is not None and entry['label']:
                endpoints.append(entry)
    return endpoints


def _restore_console_focus(hwnd: int) -> None:
    '''Hand the foreground back to the window setup was started from.

    Reading the device list drives the Settings window, which brings it to the
    front. Without this the next prompt is printed to a terminal the user is
    no longer looking at, and their answer goes to Settings instead.
    '''
    if not hwnd:
        return
    try:
        import modi3_wake_fix as fix
    except ImportError:
        return
    if not fix.restore_foreground(hwnd):
        print('(Could not bring this window back to the front - click it '
              'before answering.)')


def settings_device_labels() -> list[str]:
    '''Return the device labels the Sound settings page actually lists.

    This is the authoritative list: it is exactly what the fix script will
    search when the hotkey fires. Returns [] if Settings could not be driven,
    in which case the caller falls back to the registry labels.
    '''
    import modi3_wake_fix as fix

    # Captured before Settings is touched, so it is still the console this
    # installer is prompting in.
    console_hwnd = fix.foreground_hwnd()

    win = None
    was_open = True
    try:
        win, was_open = fix.open_sound_page()
        return fix.list_output_devices(win)
    except Exception as exc:
        print(f'Could not read the Sound settings page ({exc}).')
        print('Falling back to the registry list.')
        return []
    finally:
        if win is not None and not was_open:
            try:
                win.close()
                # Closing is asynchronous; let the window actually go away
                # before reclaiming focus, or we race the shutdown.
                time.sleep(0.5)
            except Exception:
                pass
        _restore_console_focus(console_hwnd)


def match_reason(entry: dict[str, str]) -> str:
    '''Return why an endpoint looks like the Schiit DAC, or '' if it does not.

    The adapter description is the primary signal because it is what the
    firmware reports. The USB vendor ID is a fallback for the case where a
    driver reports a description this script has not seen.
    '''
    adapter = entry.get('adapter', '').lower()
    if adapter and all(t in adapter for t in cfg.DEVICE_MATCH_TOKENS):
        return 'adapter description'
    instance = entry.get('instance', '').lower()
    if f'vid_{cfg.SCHIIT_USB_VID}'.lower() in instance:
        return 'Schiit USB vendor ID'
    return ''


def build_device_rows() -> list[dict[str, str]]:
    '''Return one row per selectable output device, richest data first.'''
    endpoints = registry_endpoints()
    by_label = {e['label']: e for e in endpoints}

    labels = settings_device_labels()
    source = 'Sound settings'
    if not labels:
        labels = [e['label'] for e in endpoints]
        source = 'registry'
    print(f'Device list read from: {source}')

    rows = []
    for label in labels:
        entry = by_label.get(label, {})
        rows.append({
            'label': label,
            'adapter': entry.get('adapter', '') or '(unknown)',
            'instance': entry.get('instance', ''),
            'reason': match_reason(entry) if entry else '',
        })
    return rows


def suggest_device(rows: list[dict[str, str]]) -> str:
    '''Return the label of the best Schiit candidate, or '' if none match.'''
    for wanted in ('adapter description', 'Schiit USB vendor ID'):
        for row in rows:
            if row['reason'] == wanted:
                return row['label']
    return ''


# =============================================================================
# Prompts
# =============================================================================

def _short_instance(instance: str) -> str:
    '''Reduce a device instance path to its VID/PID pair for display.'''
    match = re.search(r'(VID_[0-9A-Fa-f]{4}&PID_[0-9A-Fa-f]{4})', instance)
    return match.group(1) if match else ''


def show_devices(rows: list[dict[str, str]]) -> None:
    '''Print the discovered devices as a numbered table.'''
    table = []
    for number, row in enumerate(rows, start=1):
        flag = '<-- Schiit' if row['reason'] else ''
        table.append((str(number), row['label'], row['adapter'],
                      _short_instance(row['instance']), flag))
    _print_table(('#', 'Device label', 'Reported hardware', 'USB ID', ''),
                 table)


def choose_device(rows: list[dict[str, str]], preset: str = '') -> str:
    '''Return the output device label to store in the config.'''
    labels = [row['label'] for row in rows]
    if not labels:
        raise RuntimeError('No audio output devices were found at all.')

    if preset:
        resolved = _resolve_device(preset, labels)
        if resolved is None:
            raise RuntimeError(
                f'--device {preset!r} does not match any output device. '
                f'Available: {labels}')
        return resolved

    _heading('Step 1 of 3: output device')
    show_devices(rows)

    default = suggest_device(rows)
    if default:
        matched = next(r for r in rows if r['label'] == default)
        print(f'\nDetected {default!r} as the Schiit DAC, matched on its '
              f'{matched["reason"]}.')
    else:
        print(f'\nNo device matched {" + ".join(cfg.DEVICE_MATCH_TOKENS)}. '
              'Pick the DAC yourself.')

    for _ in range(MAX_PROMPT_ATTEMPTS):
        answer = _ask('Device number or exact label', default)
        if not answer:
            print('A device is required.')
            continue
        if answer.isdigit() and 1 <= int(answer) <= len(labels):
            return labels[int(answer) - 1]
        resolved = _resolve_device(answer, labels)
        if resolved is not None:
            return resolved
        print(f'No output device is labelled {answer!r}. Enter one of the '
              'numbers above, or the label exactly as shown.')

    raise RuntimeError('Gave up choosing a device.')


def _resolve_device(answer: str, labels: list[str]) -> Optional[str]:
    '''Return the canonical label for a user-typed name, or None.'''
    for label in labels:
        if answer.casefold() == label.casefold():
            return label
    return None


def existing_hotkeys() -> dict[str, str]:
    '''Map each Ctrl+Alt hotkey already in use to the shortcut that owns it.

    Only shortcuts count here: this cannot see hotkeys claimed by running
    applications, so a clean result is not a guarantee, just a cheap check
    against the most common source of collisions.
    '''
    script = r'''
$shell = New-Object -ComObject WScript.Shell
$names = @(''' + ','.join(f"'{f}'" for f in SHORTCUT_FOLDERS) + r''')
$found = New-Object System.Collections.ArrayList
foreach ($name in $names) {
  $dir = [Environment]::GetFolderPath($name)
  if (-not $dir -or -not (Test-Path $dir)) { continue }
  Get-ChildItem -Path $dir -Filter *.lnk -Recurse -Force `
      -ErrorAction SilentlyContinue | ForEach-Object {
    try {
      $lnk = $shell.CreateShortcut($_.FullName)
      if ($lnk.Hotkey) {
        [void]$found.Add(@{ hotkey = $lnk.Hotkey; path = $_.FullName })
      }
    } catch { }
  }
}
ConvertTo-Json -InputObject ([array]$found) -Compress -Depth 3
'''
    try:
        raw = _run_powershell(script).strip()
    except (RuntimeError, OSError) as exc:
        print(f'Could not scan existing shortcut hotkeys ({exc}); '
              'skipping the conflict check.')
        return {}

    if not raw or raw == 'null':
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if isinstance(parsed, dict):
        parsed = [parsed]

    taken: dict[str, str] = {}
    for item in parsed:
        key = _hotkey_key(str(item.get('hotkey', '')))
        if key:
            taken.setdefault(key, str(item.get('path', '')))
    return taken


def _hotkey_key(combo: str) -> str:
    '''Return the non-modifier key of a Ctrl+Alt combo, or '' for others.

    WScript.Shell reports hotkeys as modifier names joined by '+', in an
    order that is not guaranteed, so modifiers are matched as a set.
    '''
    parts = [p.strip().upper() for p in combo.split('+') if p.strip()]
    if len(parts) < 2:
        return ''
    modifiers, key = set(parts[:-1]), parts[-1]
    if modifiers != {'CTRL', 'ALT'}:
        return ''
    return key if HOTKEY_PATTERN.match(key) else ''


def choose_hotkey(preset: str = '', current: str = '') -> str:
    '''Return the single key to combine with Ctrl+Alt.'''
    if preset:
        key = preset.strip().upper()
        if not HOTKEY_PATTERN.match(key):
            raise RuntimeError(
                f'--hotkey {preset!r} must be a single letter or digit.')
        return key

    _heading('Step 2 of 3: hotkey')
    print('Windows only supports Ctrl+Alt+<key> for shortcut hotkeys.')
    taken = existing_hotkeys()
    if taken:
        print(f'{len(taken)} Ctrl+Alt hotkey(s) are already assigned to '
              'shortcuts: ' + ', '.join(sorted(taken)))

    for _ in range(MAX_PROMPT_ATTEMPTS):
        answer = _ask('Ctrl+Alt+ which key?', current)
        key = answer.strip().upper()
        if not HOTKEY_PATTERN.match(key):
            print('Enter exactly one letter or digit.')
            continue
        owner = taken.get(key)
        if owner and os.path.basename(owner) != f'{cfg.SHORTCUT_NAME}.lnk':
            print(f'Ctrl+Alt+{key} is already used by {owner}')
            if not _confirm('Use it anyway?', default=False):
                continue
        return key

    raise RuntimeError('Gave up choosing a hotkey.')


# =============================================================================
# Shortcut creation
# =============================================================================

def _pythonw() -> str:
    '''Return the windowed interpreter path, falling back to this one.

    pythonw.exe is what keeps the hotkey from flashing a console window.
    '''
    windowed = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    return windowed if os.path.isfile(windowed) else sys.executable


def shortcut_path() -> str:
    '''Return the full path of the Start Menu shortcut to create.'''
    programs = _run_powershell(
        "[Environment]::GetFolderPath('Programs')").strip()
    if not programs:
        raise RuntimeError('Could not locate the Start Menu Programs folder')
    return os.path.join(programs, f'{cfg.SHORTCUT_NAME}.lnk')


def create_shortcut(hotkey: str) -> str:
    '''Create or update the Start Menu shortcut; return its path.'''
    path = shortcut_path()
    script = r'''
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($env:MODI3_LNK)
$lnk.TargetPath = $env:MODI3_TARGET
$lnk.Arguments = $env:MODI3_ARGS
$lnk.WorkingDirectory = $env:MODI3_WORKDIR
$lnk.Description = $env:MODI3_DESC
$lnk.IconLocation = $env:MODI3_ICON
$lnk.Hotkey = $env:MODI3_HOTKEY
$lnk.Save()
'''
    _run_powershell(script, {
        'MODI3_LNK': path,
        'MODI3_TARGET': _pythonw(),
        'MODI3_ARGS': f'"{cfg.SCRIPT_PATH}"',
        'MODI3_WORKDIR': str(cfg.REPO_DIR),
        'MODI3_DESC': 'Restore Schiit Modi 3 audio after wake from sleep',
        'MODI3_ICON': SHORTCUT_ICON,
        'MODI3_HOTKEY': cfg.hotkey_combo(hotkey),
    })
    return path


# =============================================================================
# Entry point
# =============================================================================

def _write_config(device: str, hotkey: str) -> dict[str, Any]:
    '''Merge the chosen values into the stored config and save it.'''
    config = cfg.load_config()
    config['device'] = device
    config['hotkey'] = hotkey
    cfg.save_config(config)
    return config


def _summarise(config: dict[str, Any], lnk: str) -> None:
    '''Print what was installed and where.'''
    _heading('Done')
    _print_table(('Item', 'Value'), [
        ('Device', config['device']),
        ('Hotkey', cfg.hotkey_combo(config['hotkey'])),
        ('Config', str(cfg.CONFIG_PATH)),
        ('Log', str(cfg.LOG_PATH)),
        ('Shortcut', lnk),
    ])
    print('\nPress the hotkey any time the DAC comes back silent after a '
          'resume.')
    print('If the hotkey does nothing, sign out and back in - Explorer only '
          'picks up\nshortcut hotkeys when it starts.')


def _offer_test_run() -> None:
    '''Optionally run the fix once so the user can confirm it works.'''
    if not _confirm('\nRun the fix now to test it?', default=True):
        return
    print()
    subprocess.run([sys.executable, str(cfg.SCRIPT_PATH)], check=False)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--device',
                        help='Skip the device prompt and use this label')
    parser.add_argument('--hotkey',
                        help='Skip the hotkey prompt; single letter or digit')
    parser.add_argument('--list', action='store_true',
                        help='List detected output devices and exit')
    parser.add_argument('--no-shortcut', action='store_true',
                        help='Write the config but do not touch the '
                             'Start Menu')
    args = parser.parse_args()

    if not ensure_pywinauto():
        return 2

    if args.list:
        show_devices(build_device_rows())
        return 0

    print(f'{cfg.APP_NAME} setup')
    print('Restores audio on a Schiit Modi 3 after Windows wakes from sleep.')

    current = cfg.load_config()
    try:
        rows = build_device_rows()
        device = choose_device(rows, preset=args.device or '')
        hotkey = choose_hotkey(preset=args.hotkey or '',
                               current=str(current['hotkey']))
    except RuntimeError as exc:
        print(f'\nSetup aborted: {exc}')
        return 1
    except KeyboardInterrupt:
        print('\nSetup cancelled; nothing was changed.')
        return 1

    config = _write_config(device, hotkey)

    lnk = '(not created)'
    if not args.no_shortcut:
        _heading('Step 3 of 3: Start Menu shortcut')
        try:
            lnk = create_shortcut(hotkey)
            print(f'Created {lnk}')
        except (RuntimeError, OSError) as exc:
            print(f'Could not create the shortcut: {exc}')
            print('The config was still saved; you can create the shortcut '
                  'by hand (see the README).')
            lnk = '(failed)'

    _summarise(config, lnk)

    if not args.device and not args.hotkey:
        _offer_test_run()
    return 0


if __name__ == '__main__':
    sys.exit(main())
