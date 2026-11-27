"""Replay: recompute AI-voice units from saved state; compare to saved units; list holds."""
import json, sys
from pathlib import Path
R = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(R/"backend"), str(R/"evals")]
from app.contracts.pipeline import AgentState
from app.runs import checks as C
from app.runs.timeline import narrate

def hold(u): return sum(p["freeze_s"] for p in u["pieces"])
cases = sys.argv[1:] or sorted(p.name for p in (R/"evals/renders").iterdir() if not p.name.startswith("_"))
for case in cases:
    d = json.loads((R/"evals/renders"/case/"result.json").read_text())
    if d["state"] is None: print("== ",case," STATE NONE error=",d.get("error"), "units", d["units"] is not None); continue
    st = AgentState.model_validate(d["state"])
    saved = d["units"]
    # render-side holds (what the gate saw)
    rh = [(u.get("block_id"), round(hold(u),2)) for u in saved if hold(u) > 1.0]
    # checker-side: state.clip_seconds as the agent had it
    clips, units = narrate(st.script, st.edit_plan.entries, st.seg_contexts, st.clip_seconds or None, 0.0,
                           bounds=C.segment_bounds(st.pre.segments), drops=st.transcript_ctx.drops)
    ch = [(u.block_id, round(sum(p.freeze_s for p in u.pieces),2)) for u in units if sum(p.freeze_s for p in u.pieces) > 1.0]
    failed = [c.name for c in st.checks if not c.passed]
    print(f"== {case}\n  flags={st.flags} failed_checks_in_state={failed}\n  render_holds={rh}\n  checker_holds(state.clip_seconds)={ch}")
    missing = [b.block_id for b in st.script.blocks if b.block_id not in (st.clip_seconds or {})]
    if missing: print("  blocks w/o measured clip in state:", missing)
