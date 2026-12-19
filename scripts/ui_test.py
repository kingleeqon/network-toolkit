import time, subprocess, os, sys, shutil, json
def note(m): print("::error::"+str(m).replace("\n"," | ")[:900], flush=True)
for day, base in [("2026-12-13",1000),("2026-12-14",1600)]:
    d=os.path.join("crcdata",day); os.makedirs(d,exist_ok=True)
    for i in range(661):
        with open(os.path.join(d,"sw%03d.log"%i),"w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1,9): f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n"%(j,base+i*10+j))
root=os.path.abspath("crcdata")
def run_tool(tool, params, timeout=90):
    shutil.rmtree("output", ignore_errors=True)
    env=dict(os.environ); env["NTK_UI_SELFTEST_TOOL"]=tool; env["NTK_UI_SELFTEST_PARAMS"]=json.dumps(params); env["LP_NUM_THREADS"]="1"
    p=subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"], env=env)
    note(tool+" launched")
    for n in range(timeout//2):
        time.sleep(2)
        if p.poll() is not None: note(tool+" exe exited "+str(p.returncode)); return False
        found=[]
        for dp,_,fs in os.walk("output"): found+=[os.path.join(dp,f) for f in fs if f.endswith((".xlsx",".csv","summary.json"))]
        if found: note(tool+" produced "+str(found)); p.kill(); return True
    note(tool+" no result"); p.kill(); return False
ok1=run_tool("crc_compare",{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")})
ok2=run_tool("ping_check",{"single_target":"127.0.0.1","packet_count":"4"})
# crc_trend 需要历史结果：先跑 compare 生成，再 trend
run_tool("crc_compare",{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")})
ok3=run_tool("crc_trend",{"history_dir":os.path.abspath("output")})
note("summary compare=%s ping=%s trend=%s"%(ok1,ok2,ok3))
sys.exit(0 if (ok1 and ok2) else 1)
