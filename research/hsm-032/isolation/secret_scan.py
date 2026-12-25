import os,sys
sys.path.insert(0,os.path.expanduser("~/hsm-032-research/isolation"))
import broker
sec=[broker.openrouter_key().encode(),broker.controller_token().encode()]
base=os.path.expanduser("~/hsm-032-research"); n=h=0
for sub in ("sandbox","run","broker-state","isolation","repo"):
    for r,_,fs in os.walk(os.path.join(base,sub)):
        for f in fs:
            p=os.path.join(r,f)
            if os.path.isfile(p) and not os.path.islink(p):
                n+=1; h+=any(s in open(p,"rb").read() for s in sec)
print(f"credential self-scan: {n} research files, {h} contain a real credential")
