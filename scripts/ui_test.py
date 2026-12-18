import time, subprocess
import pyautogui
from PIL import ImageGrab

def shot(name):
    time.sleep(2)
    ImageGrab.grab().save(name)
    print("shot", name, flush=True)

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
pyautogui.click(500, 130)
time.sleep(1)
# 用搜索框定位 Ping
pyautogui.click(200, 225)
pyautogui.typewrite("ping", interval=0.1)
time.sleep(1)
shot("shot-search-ping.png")
pyautogui.click(170, 315)
time.sleep(2)
shot("shot-ping.png")
print("alive", p.poll() is None)
p.kill()
