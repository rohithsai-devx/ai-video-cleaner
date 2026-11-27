"""For each script_writer attempt draft: measured clip per block (from the clip store) and hold vs the shipped plan."""
import json,sys,hashlib
from pathlib import Path
from uuid import UUID,uuid5
R=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(R/"backend")]
from app.contracts.pipeline import AgentState, Script
from app.runs import checks as C
from app.runs.timeline import narrate
case=sys.argv[1]
d=json.loads((R/"evals/renders"/case/"result.json").read_text()); st=AgentState.model_validate(d["state"])
rid=uuid5(UUID('00000000-0000-0000-0000-0000000000e1'),case)
vdir=R/"evals/data/store/runs"/str(rid)/"voice"
def measured(text):
    h=hashlib.sha256(f"coral\n{text}".encode()).hexdigest()
    p=vdir/f"{h}.json"
    return json.loads(p.read_text())["duration_s"] if p.exists() else None
for a in st.attempts_log.get("script_writer",[]):
    if not a.draft: continue
    sc=Script.model_validate(a.draft)
    clips={b.block_id:measured(b.text) for b in sc.blocks}
    clips={k:v for k,v in clips.items() if v is not None}
    try:
        _,units=narrate(sc,st.edit_plan.entries,st.seg_contexts,clips or None,0.0,bounds=C.segment_bounds(st.pre.segments),drops=st.transcript_ctx.drops)
    except Exception as e: print(a.n,'ERR',e); continue
    da=C.dead_air(sc,st.edit_plan,st.seg_contexts,st.pre.segments,"ai",st.voice_wps,drops=st.transcript_ctx.drops,pauses=st.fix_options.pauses,clip_seconds=clips or None); print("   dead_air:",[i.problem for i in da.issues])
    holds={u.block_id:round(sum(p.freeze_s for p in u.pieces),2) for u in units if u.audio=="clip" and sum(p.freeze_s for p in u.pieces)>0.05}
    same = sc==st.script
    print(f"n={a.n} score={a.score} p={a.p_yes} ==shipped:{same} unmeasured={[b.block_id for b in sc.blocks if b.block_id not in clips]} holds(vs shipped plan)={holds}")
