import time, subprocess, os, sys, shutil, json
def note(m): print("::error::"+str(m).replace("\n"," | ")[:900], flush=True)
for day, base in [("2026-12-13",1000),("2026-12-14",1600)]:
    d=os.path.join("crcdata",day); os.makedirs(d,exist_ok=True)
    for i in range(661):
        with open(os.path.join(d,"sw%03d.log"%i),"w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1,9): f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n"%(j,base+i*10+j))
root=os.path.abspath("crcdata")
params=json.dumps({"cmd":"params","params":{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")}})
# A/B 探针：复刻 Rust 拉起条件
for name, flags, close_stdin, utf8 in [
    ("A-replica", subprocess.CREATE_NO_WINDOW, False, True),
    ("B-noflag", 0, False, True),
    ("C-close-stdin", subprocess.CREATE_NO_WINDOW, True, True),
    ("D-no-utf8", subprocess.CREATE_NO_WINDOW, False, False),
]:
    shutil.rmtree("output", ignore_errors=True)
    env=dict(os.environ)
    if utf8: env["PYTHONUTF8"]="1"; env["PYTHONIOENCODING"]="utf-8"
    err=open("probe-err.log","w")
    p=subprocess.Popen([sys.executable,"-u","main.py","--bridge","crc_compare","--params-stdin"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env, creationflags=flags)
    p.stdin.write(params.encode()+b"\n"); p.stdin.flush()
    if close_stdin: p.stdin.close()
    try:
        out,_=p.communicate(timeout=60) if close_stdin else (None,None)
        if not close_stdin:
            t0=time.time()
            while time.time()-t0<60 and p.poll() is None: time.sleep(1)
            if p.poll() is None: p.kill(); note(name+" TIMEOUT")
            else: note(name+" rc="+str(p.returncode))
        else: note(name+" rc="+str(p.returncode))
    except Exception as e:
        p.kill(); note(name+" EXC "+repr(e))
    found=[]
    for dp,_,fs in os.walk("output"): found+=[f for f in fs if f.endswith(".xlsx")]
    note(name+" xlsx="+str(found))
# UI 自测
shutil.rmtree("output", ignore_errors=True)
env=dict(os.environ); env["NTK_UI_SELFTEST_YESTERDAY"]=os.path.join(root,"2026-12-13"); env["NTK_UI_SELFTEST_TODAY"]=os.path.join(root,"2026-12-14"); env["LP_NUM_THREADS"]="1"
p=subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"], env=env)
note("ui launched LP_NUM_THREADS=1")
for n in range(45):
    time.sleep(2)
    if p.poll() is not None: note("exe exited "+str(p.returncode)); sys.exit(1)
    found=[]
    for dp,_,fs in os.walk("output"): found+=[os.path.join(dp,f) for f in fs if f.endswith(".xlsx")]
    if found: note("ui produced "+str(found)); break
else:
    note("ui no result"); p.kill(); sys.exit(1)
p.kill(); note("ui passed")
