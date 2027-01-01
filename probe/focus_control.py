"""Control: without the fix, do the same keys stay with the menu?"""
import ctypes, subprocess, sys, time
sys.path.insert(0, ".")
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QCursor
from tests.capture.test_menu_focus_native import OtherApp
from tests.ux.test_capture_journeys import FakeWindows
from verdiclip.capture.grabber import MssScreenSource
from verdiclip.capture.service import CaptureService
app = QApplication([])
u = ctypes.WinDLL("user32")
def pump(s):
    e = time.time() + s
    while time.time() < e: app.processEvents(); time.sleep(.005)
def run(fixed):
    o = OtherApp(); pump(3); QCursor.setPos(600, 300)
    s = CaptureService(MssScreenSource(), FakeWindows(), **({} if fixed else {"take_foreground": lambda h: True}))
    opened = o.menu_open(); s.capture_region(freeze_first=True); pump(.8)
    sh = s.overlays[0].shared; a = sh.pointer; still = o.menu_open()
    o.press(0x28); pump(.3); o.press(0x0D); pump(.3)
    print("RESULT fixed" if fixed else "RESULT control", "menu", opened, "after", still, a, "->", sh.pointer, "pressed", sh.pressed, "selecting", s.is_selecting, flush=True)
    s.cancel(); o.close(); pump(.5)
import ctypes.wintypes as w, os
class Explorer(OtherApp):
    """A real File Explorer window with its classic menu (Shift+right-click)."""
    def __init__(self):
        self._user32 = u; u.FindWindowW.restype = ctypes.c_void_p
        os.startfile(os.path.abspath("probe")); pump(3)
        self.h = u.FindWindowW("CabinetWClass", None); r = w.RECT(); u.GetWindowRect(w.HWND(self.h), ctypes.byref(r))
        subprocess.run([sys.executable, "probe/inject.py", str((r.left + r.right) // 2), str(r.bottom - 80), "1"])
        b = ctypes.create_unicode_buffer(99); u.GetForegroundWindow.restype = w.HWND
        pump(.5); u.GetClassNameW(w.HWND(u.GetForegroundWindow()), b, 99); print("RESULT foreground", b.value)
    def close(self): u.PostMessageW(w.HWND(self.h), 0x10, 0, 0); pump(1)
u.SystemParametersInfoW(0x2001, 0, ctypes.c_void_p(200000), 0)
t = w.DWORD(); u.SystemParametersInfoW(0x2000, 0, ctypes.byref(t), 0); print("RESULT lock", t.value)
class Out(Explorer):
    def press(self, key): subprocess.run([sys.executable, "-c", f"import ctypes;u=ctypes.WinDLL('user32');u.keybd_event({key},0,0,0);u.keybd_event({key},0,2,0)"])
OtherApp = Out
for f in (False, True, False, True): run(f)

open("hang.py","w").write("""
import sys,time
from PySide6.QtWidgets import QApplication,QWidget
from verdiclip.platform.windows import bring_to_front
a=QApplication([]); q=QWidget(); q.setWindowTitle('hung'); q.show(); a.processEvents(); print('RESULT hung app in front', bring_to_front(int(q.winId())), flush=True); a.processEvents(); time.sleep(15)
""")
p = subprocess.Popen([sys.executable, "hang.py"]); pump(2)
t0 = time.time(); s = CaptureService(MssScreenSource(), FakeWindows()); s.capture_region(freeze_first=True); app.processEvents(); app.processEvents()
print("RESULT hung: overlays", len(s.overlays), "after", round(time.time() - t0, 2), "s", flush=True); s.cancel(); p.kill()
