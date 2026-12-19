import time, os, subprocess, sys, json
t0=time.time(); import pandas; print("::notice::import pandas", round(time.time()-t0,1), flush=True)
t0=time.time(); pandas.DataFrame({"a":range(5000)}).to_excel("t.xlsx"); print("::notice::to_excel", round(time.time()-t0,1), flush=True)
for day, base in [("2026-12-13",1000),("2026-12-14",1600)]:
    d=os.path.join("crcdata",day); os.makedirs(d,exist_ok=True)
    for i in range(661):
        with open(os.path.join(d,"sw%03d.log"%i),"w") as f:
            f.write("Huawei VRP Software\n")
            for j in range(1,9): f.write("GigabitEthernet0/0/%d current state : UP\n  CRC: %d\n"%(j,base+i*10+j))
root=os.path.abspath("crcdata")
params=json.dumps({"cmd":"params","params":{"yesterday_dir":os.path.join(root,"2026-12-13"),"today_dir":os.path.join(root,"2026-12-14")}})
t0=time.time()
p=subprocess.run([sys.executable,"-u","main.py","--bridge","crc_compare","--params-stdin"],input=params.encode(),capture_output=True,timeout=120)
print("::notice::bridge direct",round(time.time()-t0,1),"rc",p.returncode,"outtail",p.stdout[-300:],flush=True)
found=[]
for dp,_,fs in os.walk("output"): found+=[f for f in fs if f.endswith(".xlsx")]
print("::notice::xlsx",found,flush=True)
