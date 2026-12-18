import time, subprocess
import pyautogui
from PIL import ImageGrab

def shot(name):
    time.sleep(1.5)
    ImageGrab.grab().save(name)
    print("shot", name, flush=True)

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
pyautogui.click(977, 95)  # 最大化
time.sleep(2)
shot("shot-0-home.png")
tools = [
    ("crc-trend", 140, 285),
    ("crc-compare", 150, 315),
    ("ping", 145, 470),
]
for name, x, y in tools:
    pyautogui.click(x, y)
    time.sleep(2)
    shot(f"shot-{name}.png")
    if name == "ping":
        # 主机或IP 输入框（按表单布局估算，截图校准）
        pyautogui.click(600, 175)
        pyautogui.typewrite("127.0.0.1", interval=0.05)
        shot("shot-ping-filled.png")
print("alive", p.poll() is None)
p.kill()
