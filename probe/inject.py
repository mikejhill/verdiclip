import ctypes, sys, time
u = ctypes.WinDLL("user32"); u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
x, y, shift = map(int, sys.argv[1:])
u.SetCursorPos(x, y); time.sleep(.1)
u.mouse_event(2,0,0,0,0); u.mouse_event(4,0,0,0,0); time.sleep(.4)
if shift: u.keybd_event(0x10,0,0,0)
u.mouse_event(8,0,0,0,0); time.sleep(.05); u.mouse_event(16,0,0,0,0); time.sleep(.3)
if shift: u.keybd_event(0x10,0,2,0)
