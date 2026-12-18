import time, subprocess, os, sys
import pyautogui

# 合成同规模 CRC 数据（661 台/天），不使用真实数据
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
assert p.poll() is None, "exe exited early"
print("::notice::rust ui launched and alive")
pyautogui.click(500, 130)
time.sleep(1)
# CRC 对比
pyautogui.click(175, 345)
time.sleep(2)
# 昨日/今日目录输入框（按表单布局）
root = os.path.abspath("crcdata")
for y, path in [(285, os.path.join(root, "2026-12-13")), (320, os.path.join(root, "2026-12-14"))]:
    pyautogui.click(700, y)
    import subprocess as sp; sp.run(["clip"], input=path.encode()); pyautogui.hotkey("ctrl","v")
    time.sleep(0.5)
pyautogui.click(360, 480)  # 运行
for _ in range(90):
    time.sleep(2)
    # 结果文件落盘即视为跑完
    found = []
    for dp, _, fs in os.walk("output"):
        found += [f for f in fs if f.endswith(".xlsx")]
    if found:
        print("::notice::crc compare produced", found)
        break
else:
    print("::error::crc compare no result file in 180s")
    for dp,_,fs in os.walk("output"):
        print("::error::output",dp,fs[:5])
        for fn in fs:
            if fn.endswith(".log"):
                print("::error::log",open(os.path.join(dp,fn),errors="ignore").read()[-500:])
    p.kill(); sys.exit(1)
print("alive", p.poll() is None)
p.kill()
print("::notice::ui crc compare test passed")
