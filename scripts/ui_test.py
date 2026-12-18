import time, subprocess, os, sys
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

def find_orange(img):
    px = img.load(); w, h = img.size; pts = []
    for y in range(0, h, 2):
        for x in range(300, w, 2):
            r, g, b = px[x, y][:3]
            if r > 200 and 100 < g < 190 and b < 90:
                pts.append((x, y))
    if not pts:
        return None
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (sum(xs)//len(xs), sum(ys)//len(ys), min(xs), max(xs), min(ys), max(ys))

p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"])
time.sleep(12)
assert p.poll() is None
print("::notice::launched")
pyautogui.click(175, 345)  # CRC对比
time.sleep(2)
img = ImageGrab.grab()
print("::notice::orange", find_orange(img))
root = os.path.abspath("crcdata")
for y, path in [(285, os.path.join(root, "2026-12-13")), (320, os.path.join(root, "2026-12-14"))]:
    pyautogui.click(700, y)
    subprocess.run(["clip"], input=path.encode())
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.5)
img = ImageGrab.grab()
o = find_orange(img)
print("::notice::orange2", o)
if o:
    pyautogui.click(o[0], o[1])
for _ in range(90):
    time.sleep(2)
    found = []
    for dp, _, fs in os.walk("output"):
        found += [f for f in fs if f.endswith(".xlsx")]
    if found:
        print("::notice::produced", found); break
else:
    print("::error::no result"); p.kill(); sys.exit(1)
p.kill(); print("::notice::passed")
