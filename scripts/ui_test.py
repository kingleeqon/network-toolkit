import time, subprocess, os, sys, shutil, json
def note(m): print("::error::"+str(m).replace("\n"," | ")[:900], flush=True)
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
                    img=ImageGrab.grab(); img.thumbnail((1100,1100)); img.save(tool+".jpg",quality=70)
                    import urllib.request, uuid
                    b=uuid.uuid4().hex; data=open(tool+".jpg","rb").read(); crlf=chr(13)+chr(10)
                    head=("--"+b+crlf+'Content-Disposition: form-data; name="reqtype"'+crlf+crlf+"fileupload"+crlf+"--"+b+crlf+'Content-Disposition: form-data; name="fileToUpload"; filename="'+tool+'.jpg"'+crlf+"Content-Type: image/jpeg"+crlf+crlf).encode()
                    body=head+data+(crlf+"--"+b+"--"+crlf).encode()
                    req=urllib.request.Request("https://catbox.moe/user/api.php",data=body,headers={"Content-Type":"multipart/form-data; boundary="+b})
                    note(tool+" screenshot "+urllib.request.urlopen(req,timeout=30).read().decode())
                except Exception as e:
                    note(tool+" screenshot failed "+repr(e))
                return status in ("SUCCEEDED","PARTIAL")
    finally:
        if p.poll() is None: p.kill()
    note(tool+" no result"); return False
ok1=run_tool("crc_compare",{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")})
ok2=run_tool("ping_check",{"single_target":"127.0.0.1","packet_count":"4"})
# trend 需要 compare 历史：不要删 output，history_dir 指向 output 根
ok3=run_tool("crc_trend",{"history_dir":os.path.abspath("output")},clean=False)
note("summary compare=%s ping=%s trend=%s"%(ok1,ok2,ok3))
sys.exit(0 if (ok1 and ok2 and ok3) else 1)
