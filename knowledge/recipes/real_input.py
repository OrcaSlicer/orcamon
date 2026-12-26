"""Real mouse and keyboard input on the run's private X11 screen, for recipes/real-input.md.

    real_input.py click X Y | move X Y | key ctrl+c | sleep S   (any number of them, in order)

X and Y are screen coordinates. A key is an X keysym name (2, Right, Delete, F5, question), with ctrl+ and
shift+ in front for a chord. It reads the display from the app's MCP session, so start the app first.
"""
import ctypes
import json
import os
import sys
import time

session = json.load(open(os.environ["ORCA_MCP_SESSION"]))
os.environ.update({k: v for k, v in session["display_env"].items() if k in ("XAUTHORITY", "DISPLAY")})
X = ctypes.CDLL("libX11.so.6")
T = ctypes.CDLL("libXtst.so.6")
X.XOpenDisplay.restype = ctypes.c_void_p
X.XStringToKeysym.restype = ctypes.c_ulong
display = ctypes.c_void_p(X.XOpenDisplay(session["display_env"]["DISPLAY"].encode()))
assert display.value, "no X display: is the app running?"


def flush():
    X.XFlush(display)
    time.sleep(0.06)


def keycode(name):
    return X.XKeysymToKeycode(display, ctypes.c_ulong(X.XStringToKeysym(name.encode())))


def key(chord):
    names = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L"}
    codes = [keycode(names.get(k, k)) for k in chord.split("+")]
    for code in codes:
        T.XTestFakeKeyEvent(display, code, 1, 0)
        flush()
    for code in reversed(codes):
        T.XTestFakeKeyEvent(display, code, 0, 0)
        flush()


args = sys.argv[1:]
while args:
    what = args.pop(0)
    if what in ("click", "move"):
        x, y = int(args.pop(0)), int(args.pop(0))
        T.XTestFakeMotionEvent(display, -1, x - 3, y, 0)  # arrive by moving, as a hand does
        flush()
        T.XTestFakeMotionEvent(display, -1, x, y, 0)
        flush()
        time.sleep(0.2)
        if what == "click":
            T.XTestFakeButtonEvent(display, 1, 1, 0)
            flush()
            T.XTestFakeButtonEvent(display, 1, 0, 0)
            flush()
        time.sleep(0.7)
    elif what == "key":
        key(args.pop(0))
        time.sleep(0.7)
    elif what == "sleep":
        time.sleep(float(args.pop(0)))
    else:
        sys.exit(f"real_input.py: unknown action {what!r}")
