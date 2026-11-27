import json,sys
from pathlib import Path
R=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(R/"backend")]
from app.contracts.pipeline import AgentState
from app.runs import checks as C
for case in sys.argv[1:]:
    st=AgentState.model_validate(json.loads((R/"evals/renders"/case/"result.json").read_text())["state"])
    da=C.dead_air(st.script,st.edit_plan,st.seg_contexts,st.pre.segments,"ai",st.voice_wps,drops=st.transcript_ctx.drops,pauses=st.fix_options.pauses,clip_seconds=st.clip_seconds or None)
    print(case[:30],[ (i.where,i.problem,i.fix) for i in da.issues])
    for e in st.edit_plan.entries:
        if e.speed!=1.0: print('   speed entry',e.seg_id,e.block_id,e.src,e.action,e.speed)
    ctx={c.seg_id:c for c in st.seg_contexts}
    for e in st.edit_plan.entries:
        c=ctx.get(e.seg_id)
        if e.speed!=1.0 and c: print('     ctx',c.cuttable,c.min_dur,c.must_keep,c.max_speed)
