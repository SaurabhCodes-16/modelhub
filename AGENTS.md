<!-- modelhub:start -->
## Cross-Model Handoff Protocol (modelhub)

This project (`modelhub`) uses `.hub/HANDOFF.md` as shared memory across models
(Claude Code, Antigravity/Gemini, Codex, etc.).

**Mandatory Rules for Whichever Model Is Active:**
1. **On session start:** Read `.hub/HANDOFF.md` before exploring or editing files so you continue seamlessly from the previous model.
2. **Rolling checkpoint (summarize before finishing or hitting limits):**
   - After every major milestone, finished experiment/run, or before concluding a long turn, update `.hub/HANDOFF.md` with:
     - **Current Goal**
     - **Completed Work & Exact Metrics** (only verified numbers/outputs)
     - **Files Changed**
     - **Pending / Exact Next Step**
   - Keep `.hub/HANDOFF.md` concise (under ~80 lines) so the next model can ingest it immediately with minimal tokens.
3. **Never delete `.hub/state.json`**; it tracks processed transcript offsets for `hub capture`.
<!-- modelhub:end -->
