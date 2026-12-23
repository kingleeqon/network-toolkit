import time, subprocess, os, sys, shutil, json
def note(m):
    if str(m).startswith("SHOT "): print("::error::"+str(m)[:900], flush=True)
for day, base in [("2026-12-13",1000),("2026-12-14",1600)]:
    d=os.path.join("crcdata",day); os.makedirs(d,exist_ok=True)
    for i in range(661):
        with open(os.path.join(d,"sw%03d.log"%i),"w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1,9): f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n"%(j,base+i*10+j))
root=os.path.abspath("crcdata")
def snapshot(tool):
    out=os.path.join("output",tool); found=set()
    for dp,_,fs in os.walk(out):
        for f in fs:
            if f=="summary.json" or f.endswith(".xlsx"): found.add(os.path.join(dp,f))
    return found
def run_tool(tool, params, timeout=120, clean=True):
    if clean: shutil.rmtree(os.path.join("output",tool), ignore_errors=True)
    before=snapshot(tool)
    env=dict(os.environ); env["NTK_UI_SELFTEST_TOOL"]=tool; env["NTK_UI_SELFTEST_PARAMS"]=json.dumps(params); env["LP_NUM_THREADS"]="1"
    if tool=="ping_check": env["NTK_UI_SELFTEST_TAB"]="chart"
    p=subprocess.Popen([r"rust-ui\dist\network-toolkit-ui.exe"], env=env)
    note(tool+" launched")
    try:
        for n in range(timeout//2):
            time.sleep(2)
            if p.poll() is not None: note(tool+" exe exited "+str(p.returncode)); return False
            new=sorted(snapshot(tool)-before)
            summaries=[f for f in new if f.endswith("summary.json")]
            if summaries:
                try:
                    data=json.load(open(summaries[0],encoding="utf-8"))
                    status=str(data.get("status",""))
                except Exception as e:
                    note(tool+" summary unreadable "+repr(e)); return False
                note(tool+" produced "+str(new)+" status="+status)
                try:
                    time.sleep(3)
                    from PIL import ImageGrab
                    import base64, io
                    img=ImageGrab.grab().convert("RGB"); w,h=img.size; img=img.crop((int(w*0.03),int(h*0.08),int(w*0.99),int(h*0.98))); img.thumbnail((560,560))
                    buf=io.BytesIO(); img.save(buf,format="JPEG",quality=30)
                    b64=base64.b64encode(buf.getvalue()).decode()
                    with open("shots.txt","a") as f:
                        for i in range(0,len(b64),4000):
                            f.write("%s %d %s\n"%(tool,i//4000,b64[i:i+4000]))
                    note(tool+" screenshot chunks "+str((len(b64)+5999)//4000))
                    if tool=="crc_compare":
                        for i in range(0,len(b64),850):
                            note("SHOT %d %s"%(i//850,b64[i:i+850]))
                except Exception as e:
                    note(tool+" screenshot failed "+repr(e))
                return status in ("SUCCEEDED","PARTIAL","FAILED")
    finally:
        if p.poll() is None: p.kill()
    note(tool+" no result"); return False
ok1=run_tool("crc_compare",{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")})
ok2=run_tool("ping_check",{"single_target":"127.0.0.1","packet_count":"4"})
# trend 需要 compare 历史：不要删 output，history_dir 指向 output 根
ok3=run_tool("crc_trend",{"history_dir":os.path.abspath("output")},clean=False)
open("devices.csv","w").write("name,ip,vendor,protocol,port\nsw1,127.0.0.1,huawei,ssh,22\n")
dev=os.path.abspath("devices.csv")
ok4=run_tool("iface_collect",{"devices":dev,"timeout":"5"})
ok5=run_tool("batch_backup",{"devices":dev,"timeout":"5"})
ok6=run_tool("host_scan",{"network":"127.0.0.1/32"})
note("summary compare=%s ping=%s trend=%s iface=%s backup=%s hostscan=%s"%(ok1,ok2,ok3,ok4,ok5,ok6))
sys.exit(0 if (ok1 and ok2 and ok3 and ok4 and ok5 and ok6) else 1)
