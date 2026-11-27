"""Per long hold: entries of the block, segment bounds, idle/cuttable, what blocks extension, spare."""
import json,sys
from pathlib import Path
R=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(R/"backend")]
from app.contracts.pipeline import AgentState
from app.runs import checks as C
from app.runs.timeline import narrate
from app.runs.holds import long_holds
from app.runs.packet import context_idle
case=sys.argv[1]
st=AgentState.model_validate(json.loads((R/"evals/renders"/case/"result.json").read_text())["state"])
E=st.edit_plan.entries; segs={s.seg_id:s for s in st.pre.segments}; ctx={c.seg_id:c for c in st.seg_contexts}
clips,units=narrate(st.script,E,st.seg_contexts,st.clip_seconds or None,0.0,bounds=C.segment_bounds(st.pre.segments),drops=st.transcript_ctx.drops)
for h in long_holds(units,E,st.seg_contexts,st.pre.segments):
    u=[u for u in units if u.block_id==h.block_id][0]
    print(f"-- {h.block_id} clip={clips[h.block_id]:.2f} hold={h.hold_s:.2f} spare={h.spare_s:.2f} pieces={[(round(p.src[0],2),round(p.src[1],2),round(p.speed,3),round(p.freeze_s,2)) for p in u.pieces]}")
    for e in E:
        if e.block_id==h.block_id or e.seg_id in h.seg_ids:
            s=segs.get(e.seg_id); c=ctx.get(e.seg_id)
            print(f"   entry {e.seg_id} blk={e.block_id} act={e.action} src={tuple(round(x,2) for x in e.src)} seg=({s.start:.2f},{s.end:.2f}) idle={context_idle(c) if c else None} cuttable={c.cuttable if c else None} min_dur={c.min_dur if c else None} label={(c.label if c else '')[:50]!r}")
    # neighbours around the block's span
    lo=min(e.src[0] for e in E if e.block_id==h.block_id); hi=max(e.src[1] for e in E if e.block_id==h.block_id)
    nb=[(e.seg_id,e.block_id,e.action,tuple(round(x,2) for x in e.src)) for e in sorted(E,key=lambda e:e.src[0]) if e.src[1]>=lo-8 and e.src[0]<=hi+8 and e.block_id!=h.block_id]
    dr=[(round(d.span[0],2),round(d.span[1],2),d.kind) for d in st.transcript_ctx.drops if d.span[1]>=lo-8 and d.span[0]<=hi+8]
    print("   neighbours",nb,"drops",dr)
