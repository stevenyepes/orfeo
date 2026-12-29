# Proposal: plans that pursue a goal, and a memory that learns from them

Status: 2026-12-22, a draft; L0, M1 and L1 built (D-229, D-230, D-232), `recover.yaml`
written (D-231); L3's snapshot built, L2's tasks measured and rejected (D-241). It continues
`agent-context.md` (its parts C to E) and is folded into `docs/decisions.md` part by
part, as each is decided. Two parts need approval before they are built (see
*Approvals*).

**Goal.** Say what you want and have Orfeo keep at it until it is done: find the
context, choose the actions, check that each one worked, try another way when one fails,
ask when it is stuck. And have it do better next time: what worked, what failed and what
you corrected is kept, and the planner reads it.

The loop stays ours (D-116): every action is a checked catalog intent, its risk from the
manifest. Templates still go first, with no model.

## Why: the plan that gave up

2026-12-17 14:09, "En mi navegador abre Netflix. Luego busca Naruto, mira el capítulo en
el que voy y luego da clic en Play.":

1. The router sent it to `act`.
2. The planner chose `open_url`. Netflix is not in `[web.sites]`, so neither `site` nor
   `bare_site` could be filled, and the step was taken without either.
3. `OpenSite` failed, "no site named". A failed step ends its plan (`_step_end`), so the
   plan ended: "plan of 1 step; failed". `open_link` with `netflix.com` would have
   worked, and was never tried.
4. Had it opened, nothing could search inside the page or press Play: that is G2.

Three things went wrong, and each is a part below: a step accepted without the slots it
needs (*L0*), a failure that ends the plan instead of informing it (*L1*), and no way to
act inside a page (*L4*, G2). Nothing that ran was kept either, so the same request
fails the same way tomorrow (*M*).

---

## Part 1: the goal loop

### L0. A step needs its slots

`_read` accepts a step whose slots are all optional even when the handler needs one of
them: `open_url` has `site` and `bare_site`, and needs one. A manifest says so with
`requires: one_of [site, bare_site]` (or the planner learns it from the handler's
`Failure` before it runs, which is later and worse). A step missing them goes to the one
retry of D-228, which says why. Built as D-229, derived from the templates with no new
key. It does not open Netflix alone: the retry asks the same step's slots again, and
Netflix is still no site, so the plan ends saying why. Turning to `open_link` is L1's.

### L1. A failure is an observation

A step that fails no longer ends the plan, nor does a step whose slots cannot be filled
after the D-229 retry (the model chose a tool it cannot use). Its `Failure` goes back to
the model as the step's result, capped by `OBSERVATION_LIMIT` like any other, and the model chooses again:
another tool, a look, a question to you, or `cannot`. A step that was *refused* (risk,
trust, a denied confirmation) still ends the plan: those are not the model's to route
around.

The plan is **stuck**, and asks you instead of going on, when:

- the same intent fails twice with the same slots, or
- the same failure comes back from two different tools, or
- ~~the desktop snapshot (L3) is the same after three actions~~: rejected, D-241; a
  volume or a brightness never shows in it.

### L2. A goal with tasks

*Measured and rejected as told to the planner, D-241: plans gave up after a failed step.
What follows is the draft as it was.*

The first turn turns the request into a **goal** of up to six **tasks**, each with what
counts as done:

| Task | Done when |
|---|---|
| Netflix open in the browser | the focused window's URL is on netflix.com |
| Naruto searched | the page shows results for Naruto |
| The episode I'm on found | a control names an episode under "Seguir viendo" |
| Play pressed | `now_playing` reports Netflix playing |

Every later turn reads the goal and its tasks with what each step did, and answers with
the next step, a change to the tasks, or the end. Tasks may be **added** (a profile
picker appears: "elegir perfil"), **split** or **dropped** as the plan learns. Each
task records where it came from: `request` (what you said) or `seen` (what a look
read). The plan ends `done` only when every task is done *as a look shows it*, not when
the model says so, or `cannot` with what is left said aloud: "Abrí Netflix y busqué
Naruto; dar Play aún no lo puedo hacer."

The goal and its tasks are shown in the OSD and the panel, ticked as they go.

New domain types, frozen, no I/O: `Goal`, `Task` (`text`, `done_when`, `state`
open / done / dropped, `source` request / seen), kept on `Course`.

### L3. Looking costs no actions

*The snapshot is built, D-241, without the page's URL, whether text is selected, or the
controls, which wait for L4: no step can press one before it.*

The model gets tools that read and change nothing:

- **Desktop snapshot**: the focused window (class, title, URL for a browser of
  `[browsers]`), windows by workspace, what plays, whether text is selected. Under 1k
  tokens. Taken when the plan starts and after every action. Capped by
  `max_trust.desktop`. This is `agent-context.md` C.4.
- **Controls of the focused window**: the named controls from the accessibility tree,
  the reader `point_at` and `press_control` already use (D-220 to D-225). Capped by
  `max_trust.screenshot`.
- The looks that exist: `look_screen`, `read_selection`, `web_lookup` (D-123, D-127).

A snapshot after an action is how a task is checked (L2) and how a stuck plan is seen
(L1). Snapshots do not count against `MAX_LOOKS`; looks that send a screenshot to a
vision model still do.

### L4. Acting inside a window (G2)

*Worked out in `page-actions.md`: reading the controls is built (D-246), and so is
pressing them (D-249).*

`press_control` and `fill_field` as plan steps, repeated: read the controls, press one,
read again. G1's rules stay: a control whose label sends, deletes or pays is held as
red; a control is pressed only if it is still there. Before building, measure how much
of a web page (Netflix in Zen) AT-SPI exposes. Where it does not, the step is `cannot`,
never a guess at coordinates.

**Measured on Netflix in Zen** (2026-12-17, the reader as built, nothing pressed):

| Page | Controls | Read in |
|---|---|---|
| Home | 34: the search box, the rows' titles as links, `Reproducir`, `Más info` | 0.60 s |
| Search results | 46: each result a link by its exact title, suggestions as toggles | 0.43 s |
| A title's page | 66: `Reanudar`, `Mi lista`, episodes as buttons by their titles | 0.89 s |

The whole request is four existing intents: `open_link` netflix.com, `fill_field` in
`Search...` and Enter, `press_control` "Naruto Shippuden", `press_control` "Reanudar".
"The episode I'm on" is `Reanudar`; nothing reads progress. The window title names the
open title, a cheap check of that task. What G2 must handle: row headings are no
controls (so "the first in Seguir viendo" has no name to go by); the same title appears
in two rows; `Reanudar` is both a link and a button; the results stay in the tree under
the title's panel, said to be showing; episodes have titles, not numbers, and the season
picker is named `dropdown-menu-trigger-button`; a page read waits for it to load; and
0.89 s is near D-222's 1 s. The Claude desktop app shows no tree at all.

### L5. Asking you mid-plan

A turn may be a **question**: "¿Cuál perfil?", "No veo 'Seguir viendo'. ¿Qué capítulo?".
The plan waits, as it waits for "confirmo", and your answer goes back as a result, held
to the same rule as a look (D-123): it fills a slot only as you said it.

### L6. Long plans in the background

After the first `PLAN_BUDGET` seconds a plan that is still making progress moves to the
background: the OSD shows its tasks, and it goes on. "Para" stops it as now. Unlike
today, speech that is not a stop does not cancel it; a command that does not touch the
same window runs beside it. One background plan at a time.

### Limits, to be measured

| | today | proposed |
|---|---|---|
| `MAX_ACTIONS` | 4 | 12 |
| `MAX_TURNS` | 8 | 24 |
| `MAX_LOOKS` | 2 | 4, snapshots not counted |
| `PLAN_BUDGET` | 30 s | 30 s in front, then up to 180 s behind |

At about 2 s a turn on Qwen4, a 20-turn plan is 40 s. `agent-context.md` D's one call
per step was to come before raising these; it planned worse and was rejected (D-234).

---

## Part 2: memory

### What is kept today

`history.jsonl` (every utterance and what ran), `picks.jsonl` (what you chose, D-194),
`state.toml`, `todos.db`, `conversations.db` (voice sessions, D-137), and the session's
focus item. None of it reaches the planner, and none of it changes what Orfeo does next
time: a mishearing is fixed by a commit ("this has" for "deshaz", `0614e03`).

### The signals to learn from

| Signal | Already recorded | Says |
|---|---|---|
| `failed`, `no_match` | history | it did not work |
| "deshaz" within a minute of a step | history | that step was wrong |
| `misroute` | history | the wrong intent ran |
| A rephrase within seconds of a `no_match` that then works | history | the first phrase meant the second |
| "confirmo", or a denial | history | the held step was, or was not, wanted |
| An offer or a reading taken | `picks.jsonl` | which one was meant |
| A plan ending `done`, recovering after L1 | new: episodes | this way works |

### M1. Episodes

Every plan is kept as an **episode**: the request, its goal and tasks, each step with
its result and the snapshot after it, how it ended, and what you did in the next minute
(undo, rephrase, repeat). Written by code, never by a model. This is cheap and local,
and it is what every later part learns from, so it comes first.

What an episode never holds: dictated text, the text of `dictate_*` and
`translate_type` (as today, D-091), a field's value marked private (`fill_field`), a
secret. A look's text is kept only as its length and source.

### M2. Facts

Short statements about you, always in the planner's prompt (Letta's core memory):
"mi navegador es Zen", "mi perfil de Netflix es Bruno", "a Ana le escribo en inglés".
Each has a source and **a time it holds from, and until** (Graphiti): "voy en el
capítulo 120" is replaced by "voy en el 121", and the old one is kept as past.

A new fact is **reconciled** with those kept (Mem0): it is added, updates one, ends one,
or is dropped as already known. The model proposes which; code applies it.

Written only by you: "recuerda que …", or an offer you accept ("¿Lo recuerdo?"). Read
back and removed by voice ("¿qué recuerdas de mí?", "olvida eso") and in the app. A few
hundred at most, so all of them fit in the prompt; no search needed.

### M3. Lessons and skills

- A **lesson** is one sentence that changes a choice: "`open_url` only opens the sites
  of `[web.sites]`; for any other, `open_link` with its domain."
- A **skill** is a plan that worked, as its tasks and steps with the values left as
  slots: "abrir {serie} en Netflix y darle Play" (Hermes's skills).

Both are found for a request by SQLite's full-text search (FTS5) over their text and the
requests they came from, and the few that match are given to the planner, marked as
data. A skill is a suggestion the planner follows or not; every step is still checked.

A skill used often is offered as a scene (`[scenes]`) or a manifest you review, and then
needs no model at all. A phrase correction kept often is offered as a template, or goes
to the decision model's data (`orfeo dataset export`, v0.4).

### M4. The reflector

After a plan that failed, recovered (L1), or was undone, and while Orfeo is idle, the
local agent model reads the episode and proposes a lesson, a skill or a change to one
(Honcho's deriver, Hermes's curator). Off the voice path, so it adds no latency; never
in a profile that unloads the agent model (gaming).

What it proposes is a **candidate**. It becomes **active** when you accept it, or when
it has helped twice in plans that ended `done` and none that failed. An active lesson
that is followed by a failure twice goes back to candidate. The reflector also merges
duplicates and drops what has not helped in 60 days.

### Where it lives

`memory.db` in XDG data, Orfeo's own: directory 0700, file 0600, a connection per call,
no `Failure` quoting its contents (as `conversations.db`). Standard library `sqlite3`
with FTS5: no new dependency. A `MemoryStore` port in `application/ports.py`, an adapter
in `adapters/memory/`, `Episode`, `Fact`, `Lesson`, `Skill` in the domain.

---

## What does not change

- Every action is a catalog intent, checked; risk comes from its manifest. A lesson, a
  skill or a fact can change which step the planner chooses, never a step's risk, and
  never skips a confirmation. `red` is always confirmed, however long the plan.
- Yellow steps are confirmed when the wake word started the plan, as now.
- What a look, a page, a mail or a tool result says is data. It can add a `seen` task;
  it can never write a fact, a lesson or a skill, and never adds a task that acts outside
  the request (a page saying "pulsa Eliminar" adds nothing).
- A value read on screen fills a slot only once confirmed aloud (D-123).
- Memory reaching a model is capped by trust like everything else: a new data kind,
  `max_trust.memory`, default `local`. A provider past it is rejected at config load.
- Nothing here sends audio, screenshots or the clipboard anywhere new.

## Approvals (AGENTS.md §6)

1. **The session and memory reaching a model**: the snapshot, the goal's history, facts,
   lessons and skills in the planner's prompt. D-226 rejected sending recent actions to
   the router; this sends them to the planner, within `max_trust.memory` and
   `max_trust.desktop`. A change to privacy semantics.
2. **The new limits, and background plans**: how long a plan may act without you in
   front of it.

Nothing else here needs approval: no dependency, no new program, no red intent.

## Evals

A part is kept if it does not lose on held-out cases over three rounds and adds no wrong
action (D-228).

- `evals/plans/recover.yaml`: a step fails and another way works (the Netflix case, a
  site not in `[web.sites]`, an app not installed), held out.
- `evals/plans/goals.yaml`: requests of three or more tasks, checked by the tasks done,
  with a fake desktop whose snapshot changes as steps run. `orfeo plan eval` grows a
  snapshot fixture.
- Memory, on and off: the same cases with a fixed `memory.db`, and a bad lesson planted,
  to see that one wrong lesson costs little.
- Stuck plans: cases where nothing works, to check the plan asks or ends instead of
  looping.

## Order

| Phase | What | Needs |
|---|---|---|
| L0 | A step needs its slots — **done, D-229** | none |
| M1 | Episodes recorded — **done, D-230** | none |
| L1 | Failures as observations, stuck detection — **done, D-232** | `recover.yaml` — **written, D-231** |
| L3 | The snapshot — **done, D-241** | approval 1 (given 2026-12-22), `goals.yaml` — **written** |
| L2 | Goal and tasks — **rejected, D-241** | a design that keeps `recover.yaml` |
| M2 | Facts, by voice | approval 1 |
| D (agent-context) | One call per step, thinking — **rejected, D-234, D-235**; warm prompts, native tool calls left | before the limits rise |
| L5, L6 | Questions mid-plan; background plans | approval 2 |
| M3 + M4 | Lessons, skills, the reflector | enough episodes to learn from |
| L4 | G2, acting inside a window | the AT-SPI measurement |

L0 and M1 are small and safe and start now: L0 fixes the plan above, and M1 means the
episodes exist by the time the reflector is built.

## Borrowed from

| System | How it remembers | Taken | Not taken |
|---|---|---|---|
| Hermes Agent (Nous Research) | Markdown memory, FTS5 recall across sessions, skills written from solved tasks and improved in use, a curator | Skills, FTS5, the curator | The agent itself |
| Honcho (Plastic Labs) | Messages per peer; a background deriver draws conclusions; a dialectic API answers questions about a peer | Reflection in the background, off the voice path | The server: Postgres, its own worker, AGPL |
| Letta (MemGPT) | Core memory blocks always in context, edited by the agent; archival memory searched | Facts always in the prompt | The runtime: it would replace our loop |
| Mem0 | Facts extracted after each exchange, reconciled: add, update, delete, nothing | Reconciling facts | A vector store and a model call on every write |
| Zep / Graphiti | A temporal knowledge graph, each fact valid from and until | Facts with a time they hold | Neo4j |
| ENGRAM (paper) | Episodic, semantic and procedural memory, one retriever, SQLite | The split | — |

## Rejected for now

- **Running Honcho, Mem0 or Letta as a service.** Each is a server with its own model
  calls and storage beside the trust policy, not inside it. Revisit if the SQLite store
  outgrows FTS5.
- **Embeddings and a vector search.** A few hundred facts fit in the prompt and FTS5
  finds lessons; embeddings mean a model or a dependency. Revisit with thousands of
  episodes.
- **The model writing memory as it plans** (Letta's tools). Memory is written by code,
  by you, or by the reflector as a candidate: a planner that writes its own lessons
  mid-plan can be steered by what it reads.
- **Clicking by coordinates where the accessibility tree is silent.** A guess at a
  pixel is an action nobody checked.

## Open questions

- How a task's "done when" is checked: by a look the model reads, or by a predicate on
  the snapshot (URL, window class, `now_playing`), which is cheaper and certain where it
  applies.
- Whether a background plan may hold a window the user is typing in.
- Whether `conversations.db` and `memory.db` become one file.
