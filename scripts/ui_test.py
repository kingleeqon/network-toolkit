import time, subprocess
import pyautogui
from PIL import ImageGrab

def shot(name):
    time.sleep(2)
    ImageGrab.grab().save(name)
    print("shot", name, flush=True)

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
pyautogui.click(500, 130)  # 先聚焦窗口
time.sleep(1)
shot("shot-0-home.png")
for name, x, y in [("crc-trend",175,315),("crc-compare",175,345),("ping",170,505)]:
    pyautogui.click(x, y)
    time.sleep(2)
    shot(f"shot-{name}.png")
# ping 表单：主机输入框与运行按钮位置待截图校准，先只截图
print("alive", p.poll() is None)
p.kill()
