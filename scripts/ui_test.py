import time, subprocess, os, sys, ctypes
import pyautogui
from PIL import ImageGrab

for day, base in [("2026-12-13", 1000), ("2026-12-14", 1600)]:
    d = os.path.join("crcdata", day)
    os.makedirs(d, exist_ok=True)
    for i in range(661):
        with open(os.path.join(d, "sw%03d.log" % i), "w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1, 9):
                f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n" % (j, base + i * 10 + j))

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
assert p.poll() is None
print("::notice::rust ui launched")
# 找窗口并移到左上角固定尺寸
user32 = ctypes.windll.user32
hwnd = user32.FindWindowW(None, "network-toolkit（Rust UI）")
print("::notice::hwnd", hwnd)
if hwnd:
    user32.MoveWindow(hwnd, 0, 0, 1024, 740, True)
    user32.SetForegroundWindow(hwnd)
time.sleep(2)
ImageGrab.grab().save("ui-debug.png")
pyautogui.click(175, 345)
time.sleep(2)
root = os.path.abspath("crcdata")
for y, path in [(285, os.path.join(root, "2026-12-13")), (320, os.path.join(root, "2026-12-14"))]:
    pyautogui.click(700, y)
    subprocess.run(["clip"], input=path.encode())
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.5)
ImageGrab.grab().save("ui-debug2.png")
pyautogui.click(360, 480)
for _ in range(90):
    time.sleep(2)
    found = []
    for dp, _, fs in os.walk("output"):
        found += [f for f in fs if f.endswith(".xlsx")]
    if found:
        print("::notice::crc compare produced", found)
        break
else:
    print("::error::no result file")
    p.kill(); sys.exit(1)
p.kill()
print("::notice::passed")
