"""Start with Windows, and never run two copies at once."""
import ctypes, sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_mutex = None


def supported():
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def set_autostart(on):
    """Add or remove this program from the current user's startup list."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, "PhoneLink", 0, winreg.REG_SZ, f'"{sys.executable}" --minimized')
        else:
            try:
                winreg.DeleteValue(key, "PhoneLink")
            except FileNotFoundError:
                pass


def already_running():
    """True if another copy is open; that copy's window is brought to the front."""
    global _mutex
    if sys.platform != "win32":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _mutex = kernel.CreateMutexW(None, False, "PhoneLinkSingleInstance")
    if ctypes.get_last_error() != 183:      # ERROR_ALREADY_EXISTS
        return False
    user = ctypes.windll.user32
    window = user.FindWindowW(None, "PhoneLink")
    if window:
        user.ShowWindow(window, 9)          # restore
        user.SetForegroundWindow(window)
    return True
