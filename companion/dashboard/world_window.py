"""Rafiq World's own desktop window.

A separate process, because app_window.py runs Chromium with
--disable-gpu-compositing to stop black flashes and that flag covers the whole
process. With it the 3D scene managed 14 fps and used more CPU than 60 fps does
without it.
"""

import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Set outright, before app_window is imported: when Mission Control starts this
# process its own flags are inherited, so "only if unset" would keep the very
# flag this window exists to avoid. RAFIQ_WORLD_CHROMIUM_FLAGS is the override.
FLAGS_VARIABLE = "QTWEBENGINE_CHROMIUM_FLAGS"
INHERITED_FLAGS = os.environ.get(FLAGS_VARIABLE)
os.environ[FLAGS_VARIABLE] = os.environ.get(
    "RAFIQ_WORLD_CHROMIUM_FLAGS", "--disable-features=CalculateNativeWinOcclusion"
)

from PySide6.QtGui import QColor

from companion.dashboard import app_window
from companion.dashboard.icon import WORLD_APP_ID

INSTANCE_KEY = "rafiq-world"
# The scene's own background, the same as in world.css and scene.js.
NIGHT = "#061a14"


class WorldWindow(app_window.MissionControlWindow):
    PAGE_PATH = "/world"
    # Its own taskbar button. Sharing Mission Control's ID would also let the
    # shortcut repair in icon.py turn a pinned World into Mission Control.
    APP_ID = WORLD_APP_ID
    TITLE = "Rafiq World"
    SETTINGS_NAME = "World"
    SCRIPT_PATH = Path(__file__).resolve()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Chromium has read its flags by now. "Restart Service" starts the widget
        # from this process, and left in place they would reach the Mission
        # Control it opens later and switch off its black-flash fix.
        if INHERITED_FLAGS is None:
            os.environ.pop(FLAGS_VARIABLE, None)
        else:
            os.environ[FLAGS_VARIABLE] = INHERITED_FLAGS
        # Maximising can show the page's base colour for a frame before the
        # scene is redrawn. Mission Control's black there reads as a flash.
        self.view.page().setBackgroundColor(QColor(NIGHT))


if __name__ == "__main__":
    sys.exit(app_window.main(WorldWindow, INSTANCE_KEY))
