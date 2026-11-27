"""Longest silence in out.mp4 (eval's filter) mapped onto the saved units timeline; and the product check's view."""
import json,sys,subprocess,re
from pathlib import Path
R=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(R/"backend")]
from app.contracts.pipeline import AgentState
from app.runs import checks as C
from app.runs.packet import packet_for
case=sys.argv[1]
d=json.loads((R/"evals/renders"/case/"result.json").read_text()); st=AgentState.model_validate(d["state"])
log=subprocess.run(["ffmpeg","-hide_banner","-nostats","-i",str(R/"evals/renders"/case/"out.mp4"),"-af","silencedetect=noise=-40dB:d=0","-f","null","-"],capture_output=True,text=True).stderr
ss=[float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)",log)]; se=[(float(a),float(b)) for a,b in re.findall(r"silence_end:\s*([0-9.]+) \| silence_duration:\s*([0-9.]+)",log)]
sil=sorted([(e-dur,e,dur) for e,dur in se],key=lambda x:-x[2])[:3]
t=0; tl=[]
clips=st.clip_seconds or {}
for u in d["units"]:
    secs=sum((p["src"][1]-p["src"][0])/p["speed"]+p["freeze_s"] for p in u["pieces"])
    tl.append((t,t+secs,u)); t+=secs
print(f"== {case} total_units={t:.2f} pauses_option={st.fix_options.pauses}")
for s,e,dur in sil:
    print(f"  silence {s:.2f}-{e:.2f} ({dur:.2f}s)")
    for a,b,u in tl:
        if b>s-0.01 and a<e+0.01:
            clip=clips.get(u.get("block_id") or "",0)
            print(f"     unit {a:.2f}-{b:.2f} audio={u['audio']} blk={u.get('block_id')} clip={clip:.2f} picture={b-a:.2f} src={[ (round(p['src'][0],2),round(p['src'][1],2),round(p['speed'],2),round(p['freeze_s'],2)) for p in u['pieces']]}")
dz=[c for c in st.checks if c.name=="dead_air"]
print("  state dead_air:",[(i.where,i.problem,i.fix) for c in dz for i in c.issues])
