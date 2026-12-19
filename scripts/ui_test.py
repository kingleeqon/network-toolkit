import time, subprocess, os, sys
for day, base in [("2026-12-13", 1000), ("2026-12-14", 1600)]:
    d = os.path.join("crcdata", day)
    os.makedirs(d, exist_ok=True)
    for i in range(661):
        with open(os.path.join(d, "sw%03d.log" % i), "w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1, 9):
                f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n" % (j, base + i * 10 + j))
import shutil; shutil.rmtree("output", ignore_errors=True)
env = dict(os.environ)
root = os.path.abspath("crcdata")
env["NTK_UI_SELFTEST_YESTERDAY"] = os.path.join(root, "2026-12-13")
env["NTK_UI_SELFTEST_TODAY"] = os.path.join(root, "2026-12-14")
p = subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"], env=env)
print("::notice::launched selftest")
for n in range(90):
    time.sleep(2)
    if p.poll() is not None:
        print("::error::exe exited", p.returncode); sys.exit(1)
    found = []
    for dp, _, fs in os.walk("output"):
        found += [os.path.join(dp, f) for f in fs if f.endswith(".xlsx")]
    if found:
        print("::notice::produced", found); break
    if n == 15:
        subprocess.run(["python","-m","pip","install","-q","py-spy"])
        out = subprocess.run(["powershell","-c","Get-CimInstance Win32_Process -Filter 'name="python.exe"' | Select-Object ProcessId,CommandLine | Format-List"],capture_output=True,text=True)
        print("::error::procs", out.stdout[-1500:])
        for line in out.stdout.splitlines():
            if "ProcessId" in line:
                pid=line.split(":")[-1].strip()
                d=subprocess.run(["py-spy","dump","--pid",pid],capture_output=True,text=True)
                print("::error::pyspy",pid,(d.stdout+d.stderr)[-1500:])
else:
    print("::error::no result")
    for dp,_,fs in os.walk("output"):
        print("::error::output",dp,fs[:10])
        for fn in fs:
            if fn.endswith(".log"):
                print("::error::logtail",open(os.path.join(dp,fn),errors="ignore").read()[-800:])
    p.kill(); sys.exit(1)
p.kill(); print("::notice::passed")
