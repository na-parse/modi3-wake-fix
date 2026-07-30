'''Shared identity, paths, defaults, and config file I/O for modi3-wake-fix.

Imported by both modi3_wake_fix.py (the fix) and install_wake_fix.py (the
installer) so there is a single definition of where configuration lives and
what it holds.
'''

import json
import os
from pathlib import Path
from typing import Any

# =============================================================================
# Identity and paths
# =============================================================================

APP_NAME = 'modi3-wake-fix'
SCRIPT_NAME = 'modi3_wake_fix.py'

# Deliberately not "setup.py": that name is the setuptools entry point, and a
# stray "pip install ." in this directory would otherwise run the interactive
# installer. Referenced here so user-facing messages cannot drift from it.
INSTALLER_NAME = 'install_wake_fix.py'

# Previous name of INSTALLER_NAME, kept so anything still importing it keeps
# working.
CONFIGURE_NAME = INSTALLER_NAME

# Shown in the Start Menu; also the .lnk filename that carries the hotkey.
SHORTCUT_NAME = 'Modi 3 Wake Fix'

REPO_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = REPO_DIR / SCRIPT_NAME

# Config and log live outside the repo so a public checkout stays clean and
# the script still works if installed somewhere read-only.
CONFIG_DIR = Path.home() / f'.{APP_NAME}'
CONFIG_PATH = CONFIG_DIR / 'config.json'
LOG_PATH = CONFIG_DIR / 'modi3_wake_fix.log'

# =============================================================================
# Device identification
# =============================================================================

# Windows exposes two names per audio endpoint: the label you see (and can
# rename) in Sound settings, and the adapter description reported by the
# hardware. A Modi 3 reports itself as "Schiit Unison Modius ES" regardless of
# the name printed on the box, so auto-detection matches the adapter
# description. Every token must be present, case-insensitively.
DEVICE_MATCH_TOKENS = ('schiit', 'modius')

# Schiit Audio's USB vendor ID. Not used for matching - the adapter
# description is more readable - but shown during setup as a second opinion
# when the description is ambiguous.
SCHIIT_USB_VID = '30BE'

# Registry location of the endpoint name properties, and the property GUIDs
# that hold each name. Verified against Windows 11 build 26100.
MMDEVICES_RENDER_KEY = (r'SOFTWARE\Microsoft\Windows\CurrentVersion'
                        r'\MMDevices\Audio\Render')
PROP_ENDPOINT_LABEL = '{a45c254e-df1c-4efd-8020-67d146a850e0},2'
PROP_ADAPTER_DESC = '{b3f8fa53-0004-438e-9003-51a46e139bfc},6'
PROP_INSTANCE_PATH = '{b3f8fa53-0004-438e-9003-51a46e139bfc},2'
DEVICE_STATE_ACTIVE = 1

# =============================================================================
# Defaults
# =============================================================================

DEFAULT_SOUND = str(Path(os.environ.get('SystemRoot', r'C:\Windows'))
                    / 'Media' / 'Windows Notify System Generic.wav')

# 'device' is intentionally empty: there is no sensible default endpoint
# label, so an unconfigured run fails with a pointer at the installer instead
# of guessing at someone else's hardware.
DEFAULT_CONFIG: dict[str, Any] = {
    'device': '',
    'hotkey': 'D',
    'settle': 1.5,
    'sound': DEFAULT_SOUND,
    'play_sound': True,
    'restore_focus': True,
    'keep_settings_open': False,
}


# =============================================================================
# Config file I/O
# =============================================================================

def hotkey_combo(key: str) -> str:
    '''Return the full WScript.Shell hotkey string for a single key.'''
    return f'CTRL+ALT+{key.strip().upper()}'


def ensure_config_dir() -> None:
    '''Create the per-user config directory if it does not exist.'''
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> dict[str, Any]:
    '''Return config.json merged over DEFAULT_CONFIG, tolerating no file.'''
    config = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding='utf-8') as handle:
            stored = json.load(handle)
    except FileNotFoundError:
        return config
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f'Could not read {CONFIG_PATH}: {exc}') from exc

    if not isinstance(stored, dict):
        raise RuntimeError(f'{CONFIG_PATH} must contain a JSON object')

    config.update(stored)
    return config


def save_config(config: dict[str, Any]) -> None:
    '''Write config to config.json, creating the directory as needed.'''
    ensure_config_dir()
    with open(CONFIG_PATH, 'w', encoding='utf-8') as handle:
        json.dump(config, handle, indent=2, sort_keys=True)
        handle.write('\n')
