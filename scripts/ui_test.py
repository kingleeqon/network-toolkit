import time, subprocess, sys
import pyautogui
from PIL import ImageGrab

def shot(name):
    time.sleep(1.5)
    ImageGrab.grab().save(name)
    print("shot", name, flush=True)

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
shot("shot-0-home.png")
# 左侧工具坐标按 1024x768 截图校准
tools = [
    ("crc-trend", 195, 327),
    ("crc-compare", 205, 355),
    ("ping", 190, 507),
    ("ip-calc", 195, 690),
]
for name, x, y in tools:
    pyautogui.click(x, y)
    time.sleep(2)
    shot(f"shot-{name}.png")
print("alive", p.poll() is None)
p.kill()
