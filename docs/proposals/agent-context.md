# Proposal: what the agent is told, and how the model is called

Status: 2026-12-18, A and B built (D-228), D's one call and thinking rejected (D-234, D-235), the rest a draft. The figures below are from
before D-228. Folded into `docs/decisions.md` when decided,
as `agent-look.md` was (D-123).

**Goal.** Say what you want and have Orfeo find the context and choose the actions. The
loop stays ours (D-116): every step a checked catalog intent, risk from the manifest.
What changes is what the model reads, how its instructions are written, and how it is
called. Templates still go first, with no model.

## What was measured

Qwen4 35B A3B (UD-Q3_K_XL, llama-server, 64k context), through a proxy that changed one
thing at a time. One round each: a difference of one or two plans is noise. Light
thinking with the stopping rules timed out on mcp, so the two together are unmeasured.

| Planner | core plans | mcp plans | mcp `done` | mcp p50 / p90 |
|---|---|---|---|---|
| today | 42/47 | 8/29 | 62 % | 2.2 / 3.4 s |
| plan history and a retry in the slot question | 43/47 | 7/29 | 62 % | 2.1 / 3.7 s |
| history and clearer rules for stopping | 42/47 | 11/29 | 83 % | 1.9 / 3.2 s |
| light thinking | 42/47 | 13/29 | 90 % | 3.0 / 6.2 s |

| Router, 38 hand-labelled phrases | right | prompt |
|---|---|---|
| today | 31 | 5.5k tokens |
| today, and code turns "2 actions, no intent" into `act` | 32 | 5.5k |
| told how mishearing sounds | 33 | 5.6k |
| the same, an `act` rule, 2 examples per intent, not 6 | 34 | 2.9k |

The stopping rules were written after reading the mcp misses, and the mishearing text
quotes three of the 38 phrases. Both need held-out cases before they count.

## What is wrong today

1. **The slot question does not know the plan.** It reads the request and the looks, not
   the steps that ran. "Si no ha empezado, empiézala" cannot be filled without the
   earlier steps; told of them, Qwen4 fills it. Two more core misses are values read off
   the screen: told of the plan, it answers with a value, and `read_slots` refuses it
   because the look's text is not in quotes (D-123). Either the look returns its
   verbatim text apart from its sentence, or those two cases are fixed.
2. **It costs a second call**, about 1.2 s on each step with slots.
3. **The router contradicts itself.** "Revisa mis correos sin leer y léeme el primero"
   came back as two actions with the intent `none`, so nothing ran. It sits on an edge:
   the same request is `act` or `none` depending on what the server has cached.
4. **The prompts were tuned for gemma4.** "`none` is always better than a guess" makes
   Qwen4 refuse misheard commands.
5. **The context is hardly used**: about 3.8k of 64k tokens, and no desktop state.

## Plan

### A. Evals first
- `evals/routing/core.yaml`: hand-labelled phrases (misheard, multi-step, wishes,
  noise), split into tuned and held out. `dataset eval` cannot judge a new model: its
  `llm` labels are gemma4's own answers.
- More mcp cases, held out, and alternatives where two first steps are both right
  (`list_projects` before `list_features`).
- Cases with a desktop snapshot, and cases where a step fails and another way works.
- Fix `smoke.yaml`: its fake `todo_add` is now a real intent's id.
- A change is kept if it wins on held-out cases over 3 rounds and adds no wrong action.

### B. Cheap fixes
- Two or more actions with `none` becomes `act`, in code.
- The slot question reads the steps that ran and their results.
- An unusable answer gets one retry that says what was wrong, instead of ending the plan.
- The stopping rules; two router examples per intent.
- Mishearing guidance only with a guard. It also turned noise into commands ("Borrano."
  chose an app to open or kill), so a match made by sound is confirmed, or offered as
  "uno / dos".

### C. Context, in layers
Most stable first, so the server reuses what it has read (a follow-up starts in 0.2 s;
new text costs about 1 s per 1.4k tokens):
1. Rules and tools: fixed per catalog. Language moves out of this part, so es and en
   share it.
2. About the user: aliases, projects, usual apps. Changes rarely.
3. The session: the last few requests with what ran, and the focus item.
4. (Built without the controls, D-241.) A desktop snapshot, taken when the plan starts: the focused window and its named
   controls, open windows by workspace, what plays, whether text is selected. Target:
   under 1k tokens.
5. The request and the steps so far, only ever appended to.

Every item says where it came from, and all of 3 to 5 is marked as data. Reading the
window's content is held to `max_trust.screenshot`, the rest to `max_trust.desktop`.
Whether the session layer may reach a model is **a privacy decision to approve** (D-226
rejected sending recent actions to the router).

### D. How the model is called
- ~~**One call per step**~~: measured and rejected, D-234. It planned worse in every
  form tried (`mcp.yaml` 30/87 to 6/87), chiefly by not stopping. Two calls stay.
- ~~**Thinking only where it pays**~~: thinking after a result measured and rejected,
  D-235: nothing gained since D-228's stopping rules, turns up to five times slower.
- **Settings per layer**: a `thinking` option for the `openai` provider.
- **Warm the prompts** after the unit starts: the first plan took 38 s from a cold disk.
- **Native tool calls**, measured once more on Qwen4: D-116 rejected them on gemma4.

### E. Step 1 of the agent, on top
A miss goes to the agent when it reads as a request; a failed step becomes something the
model reads; limits grow from 4 actions and 8 turns. Then controls on screen as steps
(D-220, G2). Worked out, with a memory that learns from plans, in `agent-loop.md`.

## Order
A, B, then D's single call and thinking, then C, then E. C comes after D because context
is paid for on every call.

## Rejected for now
Automatic prompt optimizers (DSPy and the like): a new dependency, and with this few
cases they would fit the test file. Revisit once A has some 200 cases. Fine-tuning: the
same, and D-008's decision model is its place.
