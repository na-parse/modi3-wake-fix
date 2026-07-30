'''Restore audio on a Schiit Modi 3 after Windows wakes from sleep.

Automates the manual workaround for the DAC going silent (or inverting mute
behaviour) after a resume: Settings > System > Sound > <device> > Audio >
"Don't allow", then "Allow". Cycling that toggle tears down and rebuilds the
Windows audio endpoint, which re-syncs the DAC firmware.

Configuration lives in ~/.modi3-wake-fix/config.json; run install_wake_fix.py
to create it. Command-line flags override the stored values for a single run.
'''

import argparse
import ctypes
import logging
import logging.handlers
import os
import subprocess
import sys
import time
import winsound
from typing import Optional

from pywinauto.application import Application, WindowSpecification
from pywinauto.controls.uiawrapper import UIAWrapper

import modi3_config as cfg

# =============================================================================
# Constants
# =============================================================================

# The Audio enable/disable control carries auto_id "..._DisableButton" on a
# freshly loaded page but switches to "..._Button" after the first click, and
# keeps that id in BOTH states. So auto_id locates the control; the control's
# NAME is what reports the current state.
ID_TOGGLE = ('SystemSettings_Audio_EnableOutputDevice2_DisableButton',
             'SystemSettings_Audio_EnableOutputDevice2_Button')
ID_CONFIRM = 'SystemSettings_Audio_EnableOutputDevice2_ConfirmButton'
ID_OUTPUT_LIST = 'SystemSettings_Audio_OutputCollection_ItemsControl'

# Button labels (en-US). The toggle is labelled with the action it performs,
# so "Don't allow" means the device is currently ENABLED. Transitions are
# detected by watching for the label to change, so a locale mismatch degrades
# the final sanity check but does not break the cycle itself.
LABEL_WHEN_ENABLED = "Don't allow"
LABEL_WHEN_DISABLED = 'Allow'

SETTINGS_TITLE_RE = '^Settings$'

log = logging.getLogger('modi3_wake_fix')


# =============================================================================
# Low-level helpers
# =============================================================================

def _find(parent, auto_id: str, timeout: float = 5.0) -> Optional[UIAWrapper]:
    '''Return the button wrapper for auto_id, or None if absent.'''
    try:
        spec = parent.child_window(auto_id=auto_id, control_type='Button')
        spec.wait('exists', timeout=timeout)
        return spec.wrapper_object()
    except Exception:
        return None


def _toggle(win: WindowSpecification,
            timeout: float = 5.0) -> Optional[UIAWrapper]:
    '''Return the Audio enable/disable button under either known auto_id.'''
    deadline = time.time() + timeout
    while True:
        for auto_id in ID_TOGGLE:
            ctrl = _find(win, auto_id, timeout=0.3)
            if ctrl is not None:
                return ctrl
        if time.time() >= deadline:
            return None
        time.sleep(0.2)


def _name_of(ctrl: Optional[UIAWrapper]) -> str:
    '''Best-effort window text, tolerating a stale element.'''
    if ctrl is None:
        return ''
    try:
        return ctrl.window_text()
    except Exception:
        return ''


def _press(ctrl: UIAWrapper) -> None:
    '''Activate a button, preferring UIA invoke over a physical mouse click.'''
    try:
        ctrl.invoke()
    except Exception as exc:
        log.debug('invoke() failed (%r); falling back to click_input()', exc)
        ctrl.click_input()


def _wait_label_change(win: WindowSpecification, previous: str,
                       timeout: float = 12.0) -> str:
    '''Block until the toggle's label differs from previous; return the new one.

    Re-resolves the control each poll because its auto_id changes as the
    device state flips, which invalidates any cached wrapper.
    '''
    deadline = time.time() + timeout
    while time.time() < deadline:
        current = _name_of(_toggle(win, timeout=0.5))
        if current and current != previous:
            return current
        time.sleep(0.25)
    return previous


def _settings_window() -> Optional[WindowSpecification]:
    '''Return a spec for the Settings window, or None if not running.'''
    try:
        app = Application(backend='uia').connect(
            title_re=SETTINGS_TITLE_RE, timeout=1)
    except Exception:
        return None
    return app.window(title_re=SETTINGS_TITLE_RE)


# =============================================================================
# Navigation
# =============================================================================

def open_sound_page() -> tuple[WindowSpecification, bool]:
    '''Ensure Settings is open on the Sound page.

    Returns the window and whether Settings was already running, so the
    caller can avoid closing a window the user had open for other reasons.

    Settings is single-instance, so launching the ms-settings:sound URI
    navigates an already-open window rather than spawning a second one.
    '''
    was_open = _settings_window() is not None
    log.info('Settings already running: %s', was_open)

    subprocess.run(['cmd', '/c', 'start', '', 'ms-settings:sound'],
                   check=False,
                   creationflags=subprocess.CREATE_NO_WINDOW)

    deadline = time.time() + 15
    win = None
    while time.time() < deadline:
        win = _settings_window()
        if win is not None:
            try:
                win.wait('exists ready', timeout=1)
                break
            except Exception:
                pass
        time.sleep(0.3)

    if win is None:
        raise RuntimeError('Settings window did not appear')

    win.set_focus()
    time.sleep(0.4)
    return win, was_open


def _output_list(win: WindowSpecification, timeout: float = 10.0):
    '''Return the wrapper for the Sound page's output device list.'''
    list_spec = win.child_window(auto_id=ID_OUTPUT_LIST, control_type='List')
    try:
        list_spec.wait('exists', timeout=timeout)
    except Exception:
        raise RuntimeError('Output device list not found on the Sound page')
    return list_spec


def list_output_devices(win: WindowSpecification,
                        max_scrolls: int = 10) -> list[str]:
    '''Return every output device label on the Sound page, in display order.

    The list virtualises once it overflows the window, so off-screen rows are
    not in the UIA tree until they are scrolled into view. Each pass collects
    what is currently realised, then scrolls a page and collects again,
    stopping as soon as a scroll turns up nothing new.
    '''
    ctrl = _output_list(win).wrapper_object()
    labels: list[str] = []

    for _ in range(max_scrolls):
        found_new = False
        for button in ctrl.descendants(control_type='Button'):
            name = _name_of(button)
            if name and name not in labels:
                labels.append(name)
                found_new = True
        if labels and not found_new:
            break
        try:
            ctrl.scroll('down', 'page')
        except Exception as exc:
            log.debug('Device list is not scrollable (%r)', exc)
            break
        time.sleep(0.2)

    return labels


def _navigate_to_device(win: WindowSpecification, device: str) -> None:
    '''Click into the named output device's Properties page.'''
    if _toggle(win, timeout=0.8) is not None:
        log.info('Already on a device Properties page')
        return

    list_spec = _output_list(win)
    btn_spec = list_spec.child_window(title=device, control_type='Button')
    try:
        btn_spec.wait('exists', timeout=5)
    except Exception:
        available = list_output_devices(win)
        raise RuntimeError(
            f'Output device {device!r} not found. Available: {available}')

    log.info('Opening Properties for %r', device)
    _press(btn_spec.wrapper_object())

    deadline = time.time() + 10
    while time.time() < deadline:
        if _toggle(win, timeout=0.5) is not None:
            return
        time.sleep(0.25)
    raise RuntimeError('Properties page did not load')


# =============================================================================
# The fix
# =============================================================================

def _disable(win: WindowSpecification, label: str) -> str:
    '''Click "Don't allow" and confirm the flyout. Return the new label.'''
    ctrl = _toggle(win, timeout=5)
    if ctrl is None:
        raise RuntimeError('Audio toggle disappeared before disable')

    log.info('Clicking %r (disable)', label)
    _press(ctrl)

    # Disabling the in-use device raises a confirmation flyout that
    # light-dismisses on focus loss, so confirm it without delay.
    confirm = _find(win, ID_CONFIRM, timeout=3)
    if confirm is not None:
        log.info('Confirming flyout')
        _press(confirm)
    else:
        log.info('No confirmation flyout appeared')

    new_label = _wait_label_change(win, label)
    log.info('Toggle now reads %r', new_label)
    if new_label == label:
        raise RuntimeError('Device did not switch to the disabled state')
    return new_label


def _enable(win: WindowSpecification, label: str) -> str:
    '''Click "Allow". Return the new label.'''
    ctrl = _toggle(win, timeout=10)
    if ctrl is None:
        raise RuntimeError('"Allow" button never appeared; device may be '
                           'left disabled - check Sound settings')

    log.info('Clicking %r (enable)', label)
    _press(ctrl)

    new_label = _wait_label_change(win, label)
    log.info('Toggle now reads %r', new_label)
    if new_label == label:
        raise RuntimeError('Device did not return to the enabled state')
    return new_label


def _cycle_toggle(win: WindowSpecification, settle: float) -> None:
    '''Disable the endpoint (with confirmation) and re-enable it.'''
    label = _name_of(_toggle(win, timeout=5))
    log.info('Toggle initially reads %r', label)
    if not label:
        raise RuntimeError('Could not read the Audio toggle state')

    if label == LABEL_WHEN_DISABLED:
        log.warning('Device was already disabled; re-enabling only')
    else:
        label = _disable(win, label)
        # Let the endpoint fully tear down before rebuilding it. This pause
        # is the part that actually re-syncs the DAC.
        log.info('Settling %.1fs while disabled', settle)
        time.sleep(settle)

    label = _enable(win, label)

    if label != LABEL_WHEN_ENABLED:
        log.warning('Final label %r is not the expected %r',
                    label, LABEL_WHEN_ENABLED)
    log.info('Device re-enabled')


# =============================================================================
# Focus restore and audible confirmation
# =============================================================================

def _window_title(hwnd: int) -> str:
    '''Return a window's title text, or '' if unavailable.'''
    try:
        user32 = ctypes.windll.user32
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ''


def foreground_hwnd() -> int:
    '''Return the handle of the current foreground window, or 0.'''
    try:
        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def restore_foreground(hwnd: int) -> bool:
    '''Re-activate hwnd, returning True if it ended up in the foreground.

    SetForegroundWindow is normally refused for a process that does not own
    the foreground window, so this briefly attaches to the current foreground
    thread's input queue to inherit that permission.

    Public because the installer needs the same trick: driving Settings to
    read the device list steals focus from the terminal it is prompting in.
    '''
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        if not user32.IsWindow(hwnd):
            log.debug('Previous window no longer exists')
            return False
        if user32.IsIconic(hwnd):
            log.debug('Previous window is minimised; leaving it alone')
            return False

        this_thread = kernel32.GetCurrentThreadId()

        for attempt in range(1, 4):
            current = foreground_hwnd()
            if current == hwnd:
                return True
            log.debug('Restore attempt %d: foreground is %r (hwnd=%s)',
                      attempt, _window_title(current), current)

            fg_thread = user32.GetWindowThreadProcessId(current, None)
            attached = False
            if fg_thread and fg_thread != this_thread:
                attached = bool(
                    user32.AttachThreadInput(this_thread, fg_thread, True))
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(this_thread, fg_thread, False)

            if foreground_hwnd() == hwnd:
                return True
            time.sleep(0.25)

        return foreground_hwnd() == hwnd
    except Exception as exc:
        log.debug('Focus restore failed: %r', exc)
        return False


def _play_confirmation(sound_path: str) -> None:
    '''Play a short sound through the repaired endpoint as a done cue.

    Deliberately synchronous: the process exits immediately afterwards, and
    an asynchronous sound would be cut off before it could be heard.
    '''
    if not os.path.isfile(sound_path):
        log.warning('Sound file not found: %s', sound_path)
        return
    try:
        log.info('Playing confirmation sound')
        winsound.PlaySound(sound_path, winsound.SND_FILENAME)
    except Exception as exc:
        log.warning('Could not play confirmation sound: %r', exc)


# =============================================================================
# Entry point
# =============================================================================

def _setup_logging(verbose: bool) -> None:
    '''Configure logging to file, and to stderr when a console exists.'''
    cfg.ensure_config_dir()
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(
            cfg.LOG_PATH, maxBytes=256 * 1024, backupCount=1,
            encoding='utf-8')]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format='%(asctime)s %(levelname)-7s %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        handlers=handlers)


def _notify_failure(message: str) -> None:
    '''Pop a self-dismissing error box, but only when there is no console.

    MessageBoxTimeoutW is used so an unattended run can never hang waiting
    for someone to click OK.
    '''
    if sys.stderr is not None:
        return
    try:
        mb_iconerror, mb_setforeground = 0x10, 0x10000
        ctypes.windll.user32.MessageBoxTimeoutW(
            0, message, 'Modi 3 wake fix failed',
            mb_iconerror | mb_setforeground, 0, 10000)
    except Exception:
        pass


def _add_toggle_flag(parser: argparse.ArgumentParser, name: str, dest: str,
                     default: bool, on_help: str, off_help: str) -> None:
    '''Add a --name / --no-name pair sharing one dest, defaulted from config.

    A bare store_true cannot be turned back off, so a config file that
    disables something would otherwise leave no way to re-enable it for a
    single run from the command line.
    '''
    group = parser.add_mutually_exclusive_group()
    group.add_argument(f'--{name}', dest=dest, action='store_true',
                       default=default, help=on_help)
    group.add_argument(f'--no-{name}', dest=dest, action='store_false',
                       help=off_help)


def _build_parser(config: dict) -> argparse.ArgumentParser:
    '''Build the argument parser with defaults taken from config.json.'''
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        '--device', default=config['device'],
        help='Output device label as shown in the Sound settings list')
    parser.add_argument(
        '--settle', type=float, default=config['settle'],
        help='Seconds to stay disabled before re-enabling')
    parser.add_argument(
        '--sound', default=config['sound'],
        help='WAV played as the audible done cue')
    parser.add_argument(
        '-v', '--verbose', action='store_true', help='Verbose logging')

    _add_toggle_flag(
        parser, 'play-sound', 'play_sound', config['play_sound'],
        'Play the audible done cue', 'Skip the audible done cue')
    _add_toggle_flag(
        parser, 'restore-focus', 'restore_focus', config['restore_focus'],
        'Re-activate the previous window when done',
        'Leave focus wherever it ends up')
    _add_toggle_flag(
        parser, 'keep-open', 'keep_open', config['keep_settings_open'],
        'Leave the Settings window open when done',
        'Close Settings when done, if this run opened it')

    # The toggle pair above spells this one "--no-play-sound"; keep the
    # original name as a hidden alias so an invocation written against the
    # pre-rename script still works. "--no-restore-focus" and "--keep-open"
    # already come out of the toggle pairs unchanged.
    parser.add_argument('--no-sound', dest='play_sound', action='store_false',
                        help=argparse.SUPPRESS)
    return parser


def main() -> int:
    try:
        config = cfg.load_config()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2

    args = _build_parser(config).parse_args()

    _setup_logging(args.verbose)

    if not args.device:
        message = (f'No output device configured. Run '
                   f'"python {cfg.INSTALLER_NAME}" or edit {cfg.CONFIG_PATH}.')
        log.error('%s', message)
        _notify_failure(message)
        return 2

    log.info('--- starting Modi 3 wake fix for %r ---', args.device)

    # Captured before anything is focused, so it reflects what the user was
    # actually working in when the hotkey fired.
    prior_hwnd = foreground_hwnd()
    log.info('Foreground on entry: %r (hwnd=%s)',
             _window_title(prior_hwnd), prior_hwnd)

    started = time.time()
    win = None
    was_open = True
    try:
        win, was_open = open_sound_page()
        _navigate_to_device(win, args.device)
        _cycle_toggle(win, args.settle)
    except Exception as exc:
        log.exception('FAILED: %s', exc)
        _notify_failure(f'{exc}\n\nSee {cfg.LOG_PATH}')
        return 1

    # Leave Settings as we found it: only close a window we opened.
    if not args.keep_open and not was_open:
        try:
            win.close()
            log.info('Closed Settings')
            # Closing is asynchronous; let the window actually go away before
            # trying to hand focus back, or we race the shutdown.
            time.sleep(0.5)
        except Exception as exc:
            log.debug('Could not close Settings: %r', exc)

    if args.restore_focus:
        restored = restore_foreground(prior_hwnd)
        log.info('Focus restored to %r: %s',
                 _window_title(prior_hwnd), restored)

    # Last, so the cue means "everything finished" and genuinely exercises
    # the endpoint that was just rebuilt.
    if args.play_sound:
        _play_confirmation(args.sound)

    log.info('--- done in %.1fs ---', time.time() - started)
    return 0


if __name__ == '__main__':
    sys.exit(main())
