import sys
tool,start,end=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
lines=[l.split() for l in open("shots.txt") if l.startswith(tool+" ")]
for l in lines[start:end]:
    print("::error::SHOT %s %s %s"%(tool,l[1],l[2]),flush=True)
print(tool,"total chunks",len(lines))
