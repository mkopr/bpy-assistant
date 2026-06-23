---
paths: ["agent/**"]
---

# Agent domain conventions

**Tool descriptions must be precise.** Name the expected input schema and the exact error
format the tool returns. Vague descriptions cause the model to hallucinate arguments and
produce undebuggable failures.

**Agent loops must have an explicit iteration cap.** Uncapped loops exhaust context and tokens
on retries. Check `MAX_ITERATIONS = 10` at the top of every loop cycle and raise a structured
error if the cap is reached.

**Every tool call result must be inspected before the next call.** Never assume success. A
failed `execute_bpy` call must be surfaced to the caller before retrying or continuing to the
next tool.

**Do not accumulate tool outputs in the prompt across iterations without trimming.** Each
iteration should include only what is needed to continue. Prior results are summarised or
dropped. Unbounded accumulation overflows the context window silently.
