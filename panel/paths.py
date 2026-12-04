"""Read-only application resources and separately writable per-user state."""
import os
from pathlib import Path
import sys

PACKAGED = bool(getattr(sys, 'frozen', False))
ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))

def data_directory():
    override = os.environ.get('PI_PANEL_DATA_DIR')
    if override:
        return Path(override).expanduser().resolve()
    if not PACKAGED:
        return ROOT/'data'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData'/'Local'))/'PiControl'
    return Path(os.environ.get('XDG_DATA_HOME', Path.home()/'.local'/'share'))/'pi-control'

DATA = data_directory()
