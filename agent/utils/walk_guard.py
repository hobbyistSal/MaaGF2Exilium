"""PC client only: hold the user's mouse and keyboard while the character walks.

Actions: `walk_guard_hold`, `walk_guard_release`.

Walking keys follow the camera, and moving the physical mouse turns the camera even while
the game is driven in the background, so a walk recorded as key presses goes off course.
`hold` centres the game window, brings it to the front and blocks physical input;
`release` unblocks it and puts the window and the previous foreground window back.

Always temporary: input returns after `timeout` seconds even if the pipeline stops halfway,
Windows drops the block when this process exits, and Ctrl+Alt+Del always breaks it.
BlockInput needs admin rights, like all control of the PC client. If the block is refused
the walk goes on without it.

Param (`custom_action_param`) of `walk_guard_hold`:

    timeout   optional, seconds until automatic release, default 60, at most 120
"""

import ctypes
import re
import sys
import threading

import common.pi_common as utils
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

LOG = "WalkGuard"
TITLE = re.compile(r"少女前线.*追放|EXILIUM|GF2_Exilium")  # same rule as interface.json
MAX_SECONDS = 120
_lock = threading.Lock()
_active = None  # (stop event, thread)


def _find_game(user32):
    from ctypes import wintypes

    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        name, title = ctypes.create_unicode_buffer(64), ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 64)
        user32.GetWindowTextW(hwnd, title, 256)
        if name.value == "UnityWndClass" and TITLE.search(title.value):
            found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def _guard(seconds, stop, ready):
    """Runs on its own thread: only the thread that blocked input can unblock it."""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]

    def move(hwnd, x, y):
        user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0001 | 0x0004)  # NOSIZE | NOZORDER

    def front(hwnd):
        # Windows only lets the process that had the last input change the foreground window
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)

    game, before, rect, blocked = None, None, wintypes.RECT(), False
    try:
        game = _find_game(user32)
        if game:
            before = user32.GetForegroundWindow()
            user32.GetWindowRect(game, ctypes.byref(rect))
            area = wintypes.RECT()
            user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)  # work area
            move(game,
                 area.left + max(0, (area.right - area.left - rect.right + rect.left) // 2),
                 area.top + max(0, (area.bottom - area.top - rect.bottom + rect.top) // 2))
            if before != game:
                front(game)
            blocked = bool(user32.BlockInput(True))
            if not blocked:
                utils.log(LOG, "could not hold the mouse; run the app as administrator")
        ready.set()
        if blocked and not stop.wait(seconds):
            utils.log(LOG, f"released automatically after {seconds}s")
        elif game and not blocked:
            stop.wait(seconds)
    finally:
        if blocked:
            user32.BlockInput(False)
        ready.set()
        if game:
            move(game, rect.left, rect.top)
            if before and before != game:
                front(before)


def release():
    global _active
    with _lock:
        if _active:
            stop, thread = _active
            _active = None
            stop.set()
            thread.join(3)


@AgentServer.custom_action("walk_guard_hold")
class WalkGuardHold(CustomAction):
    def run(self, context, argv):
        global _active
        if sys.platform != "win32":
            return True
        release()
        seconds = utils.load_param(argv.custom_action_param).get("timeout", 60)
        seconds = max(1, min(float(seconds), MAX_SECONDS))
        stop, ready = threading.Event(), threading.Event()
        thread = threading.Thread(target=_guard, args=(seconds, stop, ready), daemon=True)
        with _lock:
            _active = (stop, thread)
        thread.start()
        ready.wait(3)
        return True


@AgentServer.custom_action("walk_guard_release")
class WalkGuardRelease(CustomAction):
    def run(self, context, argv):
        release()
        return True
