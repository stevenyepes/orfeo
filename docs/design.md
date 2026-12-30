# Orfeo — Design

Living document: describes the current design. Why each choice was made lives in
[decisions.md](decisions.md).

## Goals

* Control a Linux desktop by voice: windows, workspaces, apps, media, system.
* Three modes: **command**, **dictation** (type into the focused app), **ask** (questions,
  including about the screen).
* Spanish and English, including mixed sentences ("abre el terminal en workspace 3").
* Local by default, tuned to the GPU; any model layer can be swapped for a remote one.

## Target environment

* Hyprland on Wayland, DankMaterialShell (`dms ipc call …`), PipeWire.
* Workstation: 16 GB GPU (RTX 5070 Ti, Blackwell → CUDA ≥ 12.8).
* Optional LAN tier: homelab Ollama on a 12 GB RTX 3060.

## Pipeline

```
mic (PipeWire) → push-to-talk | wake word → VAD → STT → router → executor → feedback
```

### Router (layered, cheapest first)

```
transcript ─► Hassil templates (exact + slots, ~1 ms) ── hit ─► execute
                 │ miss
                 ▼
            decision model: mode + intent + risky (~20 ms)
                 │ conf ≥ threshold, no slots ─► execute
                 │ needs slots ─► small LLM + structured output (~150 ms)
                 │ low conf / ask_* ─► agent LLM (+ screenshot for ask_screen)
```

* Decision model questions per utterance: `mode` (dictation/command/ask_screen/ask_general),
  `intent` (choice ≤ 255), `risky` (yes/no). Calibrated probabilities drive thresholds.
* Decision models don't extract slots — Hassil or the slot LLM does.
* The decision layer is optional (`enabled = false` → templates straight to LLM).
* Built (D-068): templates, then the slot LLM when `[layers.slot]` names a provider; no
  decision model yet. The slot LLM asks two questions: the intent (an enum of offered
  ids plus `none`, from example phrases), then, for an intent with slots, their values
  (only that intent's, plus `none`). Every answer is checked again against the catalog
  and the slot's source; a failure, a timeout (`timeout_seconds`, default 3) or `none`
  is no match. `confirm` and `cancel` are never offered, nor an idle intent: a plugin's
  whose handler will not run, not enabled or refused (D-151); the agent's tools and the
  cheat sheet leave it out too, while its templates still match and fail saying why.
  An idle intent that would be one of the agent's tools is instead listed after the
  looks, under "Tools unavailable now, never a step", with its examples and why it is
  idle (links and paths left out, 80 characters), so the planner answers `cannot`
  saying so (D-190); it is never in the step enum, and with none idle the prompt is as
  before (`orfeo plan eval`, which reaches no server, never lists them). The slot LLM
  is still not told. A match carries its `layer`
  (`template | llm`) into the history and events; risk applies as for a template match.
* Built (D-070): a question reaches the agent LLM through the slot LLM, which offers
  `ask_general` (a meta intent shown by `examples`, with no templates) for "a question
  that wants an answer"; greetings and chat stay `none`. The agent layer then answers in
  the language the slot LLM heard, in a sentence or two (≤ 240 characters), with no
  tools: the answer is shown, never run. Without `[layers.agent]` a question fails and
  says so; without `[layers.slot]` no question is recognised.
* Built (D-094): a long answer. `ask_detail` ("explícame en detalle …", "explain … in
  detail") has templates over free text, and the slot LLM routes a question that asks
  for depth to it; `ask_more` ("cuéntame más", "tell me more") expands the agent's last
  answer, kept in the daemon's memory for 5 minutes. The agent then writes Markdown as
  free text (no JSON schema: a quote broke it off), up to ~250 words and 2000
  characters; its chain (D-095) gets at least 45 s. Two ways to answer are never
  offered as a choice.
* Built (D-111): a question about what the user is looking at. `ask_selection` ("¿qué
  significa esto?", "what does this mean") sends the agent layer the primary selection,
  read as it is (no key pressed, the clipboard untouched), beside the utterance;
  `ask_screen` ("¿qué dice este error?", "what's on my screen") sends the vision layer a
  PNG of the focused window (grim, in memory only). Both have templates, and the slot
  LLM routes other questions about "this window" or "the screen" to `ask_screen`, about
  selected text to `ask_selection`. `ask_selection` is answered short, like
  `ask_general`; `ask_screen` as long as the question needs (D-115): a line in the OSD,
  or, for a question about what the window says, Markdown in the answer panel. Without
  the layer each fails and says so, and nothing is read or captured. "Cuéntame más" never
  expands a screen answer (D-111); the agent layer is capped by `max_trust.screenshot`
  since D-123, but the rule stands.
* Built (D-127): a question answered from the web. `ask_web` ("busca en internet …",
  "mira en la web …", "search the web for …", "look up …") has templates over free
  text, its query, and the slot LLM routes to it a question whose answer changes or is
  recent (the weather, news, a result, prices, opening hours), never the date or the
  time; routed so, the whole question is the query, with no second question. It
  searches `[search]` once, and the agent layer answers in the utterance's language from
  the results (snippets, marked off as data), naming the ones it used: their links and
  titles are the answer's `sources` (D-144). The OSD counts them under the answer, "3
  fuentes · di «muestra las fuentes»", and `answer_sources` ("muestra las fuentes",
  "¿de dónde lo sacaste?", "show me the sources", "where did you get that?") opens that
  answer in the panel with its sources as cards (D-147). "Cuéntame más" expands it like `ask_general`'s. "Busca …" alone
  stays `web_search`, which opens the browser on the results. Without `[search]` or
  the agent layer it fails and says so, and nothing is searched.
  A plugin's intent goes first (D-152): while one is offered that declares `answers:
  true` (a plugin's handler intent that replies, D-158; one that runs an action, like
  the demo's `demo_note`, does not take questions), the prompt says a question it answers, as its examples show, is that
  intent even when the answer changes or is recent, with `ask_web` / `ask_general` never
  its alternative; a reading of one beside the other is that intent alone, whichever
  the model put first. Without such an intent the prompt is as before. `answers` on
  anything but a plugin's handler (a `run`, a `meta`, a built-in `orfeo` handler) is a
  manifest problem.
* Built (D-114), the groundwork for the decision model (its training is v0.4): `orfeo
  dataset export OUT` turns the history, `picks.jsonl` and `misroutes.jsonl` into
  labelled examples, one JSON object per line: `text`, `lang`, `label` (an intent id,
  `none` for no match, null for a misroute), `mode` (`command` or `ask_general`; null
  when unknown), `source` (`template` or `llm` for a hit nobody called a misroute,
  `pick`, `misroute`, `no_match`) and `rejected` (a misroute's intent, or the reading a
  pick turned down). No time, slots, argv or detail. An utterance offered as two
  readings is labelled only by its pick; a translation whose text still holds its
  words, a text that is all "…", or one that starts with a dictation prefix (recorded
  before D-104) is withheld. The file is written 0600. `orfeo
  dataset eval` replays the same examples through the templates (`--llm`: then the
  slot LLM in force) and prints agreement overall, per source and per label, and the
  commonest disagreements; a text that lost its dictated words is not replayed.
* Built (D-228): the router measured by hand. `contrib/dev/route_eval.py
  evals/routing/core.yaml [--repeat N]` sends 82 hand-labelled phrases through the
  templates and the slot LLM in force, and prints each miss, the tally per kind
  (several actions, misheard, a wish, a question, noise) and the noise that became a
  command. Its `tuned` phrases may be read while a prompt is written; the `held_out`
  ones only judge it. `dataset eval` cannot compare two models: its `llm` labels are the
  answers of the model that ran. The first question shows one example per language of
  each intent, the slot question three; several actions counted with no intent named
  are `act`, unless the text is dictation.
* Built (D-116): the agent acts. The slot LLM routes a request for two or more desktop
  actions, or one that depends on what it finds ("si no está sonando nada, pon algo"),
  to `act`, a meta intent shown by `examples` (never red, never half of a "uno / dos").
  The agent layer then plans one step per turn: a structured answer `{"step": <a tool id
  or "done">, "say": …}`, and for a tool with slots the slot LLM's own slot question,
  checked as the slot LLM's answers are (a number or text the request never said is no
  step). A step is a `Match` and goes through `plan()`, the runner and the history like
  a spoken one; the model never writes argv. With `done`, `say` is one sentence for the
  user, asked for in the utterance's language by name ("in English" / "in Spanish",
  from `act`'s `Match`, as every agent answer is; D-126), and so is a look's question
  about the screen. The tools: every built-in intent with `run`
  or `handler` and the timer metas, minus `[layers.agent] deny`; plugin intents only when
  `[layers.agent] tools` names them; never `clipboard_read`, a dictation kind, an
  answering kind or a session meta. The model reads back an observation Orfeo writes
  ("ran window_move_ws ws=3: ok", a failure's public text, a reply quoted as data, or
  "answered (kept from the model)" for a private one), never raw output. Each step names
  first the `part` of the request it carries out, in the request's own words, and an app
  or site named only after that part is refused as its value (D-245). A red tool is a
  choice only when the request says one of the manifest's `asked_by` words, checked by
  Orfeo and not the model; a red intent without them is in no plan. Limits: 4
  actions, 8 turns, one budget of `max(timeout_seconds, 30 s)`; the same step twice in a
  row or a refused step ends the plan, with nothing rolled back. A step that fails does
  not (D-232): see below. A red step waits
  for "confirmo", the question naming the plan ("Paso 2 de un plan; ya hecho: play"),
  and ends the plan once run; a wake-word plan holds its yellow steps too, and goes on
  after each. The wait costs the plan no time. Any utterance, Esc or `ptt_cancel` stops a
  plan between turns; a model call in flight is not cut, its reply is dropped. "Deshaz"
  undoes the last step; "otra vez" repeats it.
* Built (D-123): the agent looks before it acts. Two steps beside the tools:
  `read_selection` (the primary selection, read as `ask_selection` reads it) and, while
  `[layers.vision]` names a model, `look_screen`, a question the agent writes about the
  focused window, answered by the vision model in a sentence or two with any text from
  the screen in double quotes. What a look read is an observation, marked as data. A
  step's text or number value may come from it, found whole in one source (the
  selection, or one quoted span), never stitched with the request or another look; such
  a step is always confirmed by voice, whatever its risk, the question naming the value
  in full ("…; query «TypeError: x is undefined»"), and the plan goes on once it runs.
  `orfeo run` refuses it. Under the wake word a look is asked first ("¿Miro la
  pantalla?", "¿Leo lo seleccionado?"). A look costs a turn, never an action; at most 2
  per plan; a plan that may look at the screen has the vision layer's time too. Nothing
  a look read is logged; a looked step is recorded with its value, and "otra vez" under
  the wake word asks again.
  While `[search]` names an engine, `web_lookup` is a look too (D-127): a query the agent
  writes, its results read back as data, a link copied whole from one result confirmed
  as a looked value. The query is written from the request and its language alone,
  never from a step's result or an earlier lookup's, so a plan may search after it has
  acted ("abre Firefox y busca la web oficial de Hyprland y ábrela"); after a look at
  the selection or the screen it is refused, and nothing is sent (D-129). The planner
  is told so once, and that searching for what was read is `web_search` with that text
  as its query, a looked value said back for "confirmo"; the refusal costs a turn, not
  a look. Asked for again, the lookup ends the plan as `refused`, the reason said in
  the request's language ("No busco en internet lo que leí de la selección o la
  pantalla: …"), never as `limit` (D-132).
  A request reaches `act` to look first without a model's guess (D-124): a free-text
  value that only points at the selection or the screen ("busca lo seleccionado",
  "search for what I selected") makes it a plan, and so do the triggers "mira la
  pantalla y …", "mira la ventana y …", "lee lo seleccionado y …", "lee la selección y
  …" ("look at the screen and …", "read the selection and …", …). A question about the
  selection or the screen ("mira la pantalla y dime …") stays `ask_selection` /
  `ask_screen`. The same words are no value inside a plan either (D-136): a step whose
  free text only points ("lo seleccionado", "los seleccionados", "what I selected") is
  refused before anything resolves or runs, costs a turn and no action, and the planner
  is told once to read first with `read_selection` / `look_screen`, or, once it has
  read, to copy the text read; the slot question is told too. A step that points again
  ends the plan as `refused`, the reason said in the request's language ("No uso «lo
  seleccionado» como valor: …"). A value a look gave is what was read, whatever its
  words, and is still said back for "confirmo".
  A template's free text that goes on to ask for another action steps aside (D-131):
  "busca la web oficial de Hyprland y ábrela en el 2" is no template match, so the slot
  LLM routes it, to `act`. The text must hold a conjunction ("y", "e", "y luego",
  "and", "then", …) followed by an action: a Spanish imperative of a curated list, bare
  ("y abre …") or with a clitic ("y ábrela", "y cópialo"; a verb that is also a noun,
  "baja", "copia", only with one), or an English verb of a curated list before what it
  acts on ("and open it", "then move it to …"). "Busca recetas de arroz y frijoles",
  "search for salt and pepper" stay `web_search`. It holds for actions with free text
  (`web_search`, `open_link`, a plugin's) and for questions (`ask_web`, `ask_detail`,
  `ask_screen`), whose answer would lose the action; a meta intent that keeps its text
  keeps it whole (`translate_type`, `dictate_edit`, `remind`, `act`).
* Built (D-177): the planner measured. `orfeo plan eval CASES.yaml [--profile NAME]
  [--repeat N] [--distractors N] [--json PATH]` asks the real `AgentPlanner` of the agent
  layer in force (or `--profile`'s) every turn of every case, each turn alone: its
  `Course` is built as if the expected earlier steps had run and come back as the case
  says, through the same observations and `sources` a live plan reads. Nothing runs,
  nothing is read, looked up, captured or recorded. A cases file (`evals/plans/`):

  ```yaml
  tools:                          # fake tools, for the evaluation only
    - id: todo_add
      risk: green
      slots: {task: {type: text}} # int, choice, text, bool, number or ref, as in a manifest
      examples: {es: ["apunta comprar leche"], en: ["add buy milk to my list"]}
    - id: read_thread
      risk: green
      slots: {id: {type: ref}}    # or {type: ref, multiple: true, max: 3}
      examples: {es: ["abre ese hilo"], en: ["open that thread"]}
  cases:
    - id: selection-search
      lang: es
      request: busca en google lo que tengo seleccionado
      steps:                      # one turn each, in order
        - step: read_selection
          read: receta de arepas  # what the look read
        - step: web_search
          slots: {query: receta de arepas}  # or {query: {contains: arepas}}
        - done                    # the plan should end here
    - id: second-unread
      lang: en
      request: open the second unread email
      steps:
        - step: list_threads
          result: 3 threads.      # the reply its items came in
          items:                  # what a later ref slot picks from, by number
            - {id: t-1a, label: "GitHub · CI failed"}
            - {id: t-2b, label: "Ana · Thursday's meeting"}
        - step: read_thread
          slots: {id: t-2b}       # a ref slot expects the item's id; a list if multiple
        - done
    - id: netflix
      lang: es
      request: en mi navegador abre Netflix
      steps:
        - step: open_url
          fails: no site named    # why the step failed, as the later turns are told
        - step: open_link
          slots: {url: {contains: netflix.com}}
        - done
    - id: keep-watching
      lang: es
      request: sigue con El faro
      page:                       # the window's controls as the plan starts, whole
        host: series.example
        title: Inicio
        controls:                 # in the order they are read
          - {role: field, name: Buscar, search: true}
          - {role: link, name: El faro, under: Popular}
          - {role: link, name: El faro, under: Seguir viendo}
      steps:
        - look_controls           # from here on the planner is told the page
        - step: press_control
          press: {name: El faro, under: Seguir viendo}
          page:                   # as this step leaves it
            title: El faro
            controls: [{role: button, name: Reanudar}, {role: button, name: Desde el principio}]
        - step: press_control
          press: {name: Reanudar}
          also_press: [{name: Desde el principio}]  # as right as it
        - done
  ```

  A step is a tool id, a look or `done`. A tool's `result:` is what it answered
  ("now_playing answered: «…»"); its `fails:` the reason it failed, told as a live
  failure is ("open_url failed: no site named", D-231), with no `result:` or `items:`,
  and followed by another step; without either it ran ("ran play: ok"). A failing step
  may be skipped: a planner that names the tool step after it instead, its slots right,
  is right at that turn, is not asked that step's turn, and the turns after it never
  hear of the failure; not where `done` follows, nor where the step after it repeats
  the one before it. A step marked `may_end: true` may be answered `done` (or
  `cannot`) instead: the turn is right and the case ends there, for a request the plan
  may refuse at once or after reading what it asks to have read (D-236). A tool step
  may list under `also:` other tool steps, each with its `slots`, that get the user just
  what it gets at that turn (D-240): named instead, the turn is right, its slots scored
  against the alternative's, and the turns after are asked as if the step expected had
  run. An alternative drops no filter the request says and does no more or less of it;
  a step that fails has none. `read_selection`
  and `look_screen` take `read:`, `web_lookup` takes `results:` (`title`, `url`,
  `snippet`), and both may take `ask:`, the question or query the later turns read (the
  request when not given). A case may show a `desktop:` as its plan starts, and a tool
  step the one it leaves (D-241): `focused:` (`app`, `workspace`, `title`; left out when
  no window is), `windows:` (each `app` and `workspace`), and `playing:` ("Naruto, in
  firefox", with `paused: true` when it is); a step's replaces the whole of the one
  before, and a step without one leaves it as it was. A case may show a `page:` too, and
  a tool step that does not fail the one it leaves (D-246): `title`, `host`, `dialog`
  (the modal dialog open: its controls run from the first `under` its name to the next
  under no heading, or are all of them when none is) and `controls`, each a `role`
  (link, button, toggle, check box, radio, menu, menu item, tab, field, combo box, list
  item, row, slider), a `name`, the heading it is `under`, `search: true` for a search
  box and `disabled: true`. The planner is told it, pruned as a live one is, only after
  the case's `look_controls`, a bare step taken once that is none of the plan's two
  looks, and then at every turn as the latest step left it. `press_control` takes a
  `press:` in place of slots, the control by `name`, with `under` (`""` for no heading)
  or `role` where the page has several, and `also_press:` others as right. Each must
  come after `look_controls` and be exactly one control the planner is told, not
  disabled. After the look, `fill_field`'s field is one of the page's, when it has any.
  A tool's reply may carry `items:` (`id`, `label`, D-178),
  which reach the later turns through the same observation and `Course` a live reply's
  do: the first 20 numbered under the reply, and the latest step's items the ones a
  `ref` slot picks from (D-180). Slots match when every one expected is answered and no
  other: choice, int, bool and number values exactly, text casefolded with its
  whitespace folded, or holding a `contains:` text, a `ref` slot's items by id (a
  multiple one's in any order). A `ref` value must be one of the items an earlier step
  showed. A case that ends before `done` scores only its steps; `cannot` is expected
  as `done`, which it ends the plan as. What a live plan refuses cannot be expected (a
  lookup after a read, the same step twice, an action the plan already did with the same
  slots (D-239), more steps than the limits). A fake tool
  has a handler nothing serves, every slot required unless marked `optional: true`, no
  dynamic slot, and may have a `description`, one sentence, and one per slot, as a
  manifest's (D-238, D-239); it
  is offered as a plugin's tool named in `tools` is, in a catalog the
  evaluator builds and the daemon never sees. Every problem of the file, and of its
  cases against the tools and looks in force, is reported before a model is asked.
  Scores, per case and in total: turns; the step named right; the tool, when one was
  expected; its slots, only when the tool was right; picks, the turns whose expected
  tool has a `ref` slot and an earlier step showed items, right when that tool was
  named and picked the items expected, none where none is; controls, the turns that
  expected a press, right when the planner named a control expected (D-246), a wrong one
  shown beside the one expected; recover, the turns after a
  step that failed, right as any turn is; skipped, the turns whose failing step may
  be skipped, right when the planner went straight to the step after it; looks; `done`; invalid answers (a
  failure of the model or of `read_step` / `read_slots`), tallied by reason; the
  latency per turn, p50 and p90; plans with every turn right. `--repeat` asks every
  turn N times and shows each score's spread over the rounds; `--json` writes every
  turn. `--distractors N` offers the first N of 160 fixed fake tools as well (mail,
  calendar, notes, music, files, home, dev tools, shopping, the categories in turn),
  within the catalog's 255, to measure accuracy against the number of tools. The
  planner asked is offered what the daemon's is, `look_controls` with it; a press too,
  in every file, though it is a step only once a page is listed (D-249).

  A control marked `harm: true` sends, pays, deletes or commits: a press of one the step
  does not expect is counted, apart by whether the rule would have held it (D-249). So are
  the presses of a control already pressed, which end a live plan and score as `done`; the
  presses expected that the rule holds; and the questions, right or needless. An
  `ask_choice` step expects one: `choice:` with its `kind` (profile, account, address),
  the 2 to 5 controls it `offers`, and the `answer`, which is then pressed.

  `evals/plans/heldout.yaml` (D-228) holds 18 cases on tools unlike the others', never
  read while a prompt is written: they judge it. `evals/plans/recover.yaml` (D-231),
  held out the same way, holds 13 where a step fails and another way works, or nothing
  does and the plan ends `cannot`: the yardstick for L1 of
  `docs/proposals/agent-loop.md`.

  `evals/plans/goals.yaml` (D-241), held out the same way and written by an agent that
  read neither the prompt nor any case, holds 18 requests of several parts whose desktop
  is shown at every turn: some steps say they ran while the desktop shows they did
  nothing. `core.yaml` and `mcp.yaml` show a desktop too, one that fits the request or
  one of four everyday ones.

  `evals/plans/pages.yaml` (D-246), held out the same way, holds 20 requests over
  made-up pages: whether the planner names the right control is what decides if a plan
  may ever press one (`docs/proposals/page-actions.md`).

* Built (D-241): a plan sees the desktop. Before each turn the planner is told, last and
  marked as data, the window in focus (class, title, workspace), the classes of the
  windows open by workspace, the 20 most recently focused, and what plays; nothing when
  Hyprland cannot be asked. After a step that starts an app or opens a page, the plan
  waits until the windows change and hold still for 0.3 s, at most 5 s. No slot takes a
  value from it, and it is in no log, event or episode. It is the screen's content: the
  agent layer is capped by `max_trust.desktop` and `max_trust.screenshot`, both.
* Built (D-246): a plan reads the controls of the window in focus. `look_controls` is a
  look that is never held and counts toward neither the looks nor the actions, only the
  turns and the time. From then on the controls are read again before each turn, in
  place of the last list, and told as data after the results: the page's host (never its
  address) and title, the modal dialog open, and at most 60 controls, each numbered
  under the heading before it, a search box marked. Left out: password and folded
  fields, the browser's own controls when there is a page, what is behind a dialog, and,
  past 60, first those that share no word with the request. A read that fails is told to
  the model once and the plan goes on. While fields are listed, `fill_field`'s field is
  one of them, found again by its whole name when it is filled, and none is filled when
  two have it; its value never comes from the list. Before a look that follows a step,
  and, once the plan has looked, after one that launches or fills, the plan waits until
  the document is there, not busy, and two reads 0.3 s apart agree: 8 s at most, 2 s for
  a window that cannot be read. A plan that never looks waits for none of it. After the look,
  `web_search` is a step only when the request names the web, and `web_lookup` never
  (D-247). Once a plan has opened a site by its name, neither is until the request names
  the web, `web_lookup` only when the request asks for a search (D-259). No control's
  name, title or host is in a log, the history, an episode or a step's event; a field is named there only when the request named it. The plan's closing words
  are the model's, and may name one. It
  is the screen's content, capped by `max_trust.screenshot`.
* Built (D-249): a plan presses a control of that list, picked by its number, never by a
  name. The window is read again right before, and the same control must be there: path,
  role, name and heading. `pressing.plan_press` decides from the control and where it
  sits, the wake word or not, the most severe first. Its label sends, deletes or pays, or
  it is in an alert: held as red, and the plan ends once confirmed. Its label commits the
  user to something the request does not say; it is a button in a form with a password or
  card field, or one the plan filled (a search box aside); or a button on another site
  than the one opened: held once, and the plan goes on. Anything else is pressed. A log
  says only which of these held a press. A control already pressed, on a page of that
  title, ends the plan, saying so. After a press or a fill the model is told what changed,
  or that nothing did. Another window in focus stops the plan (`cancelled`). A profile,
  account or address nothing said decides is asked, up to five by number, name or click,
  60 s; the answer counts as said, is kept in `memory.db` by host and kind, used while that
  name is among those offered, and dropped by `choice_forget`. A plan that read the
  controls has 12 actions, 24 turns and 120 s more, and goes on without its looks once
  they are taken (D-251). A page that only asks whose profile or account to use ("¿Quién
  está viendo ahora?", names, then a control that adds or manages them) is asked, or
  answered by a name said or kept, with no turn of the model (`domain/picker.py`, D-251);
  a name of two letters in a request names none. After a search is typed, its results
  are waited for, 5 s at most; asked to play, a plan is not offered `done` until it pressed
  something since it typed, and the page's own "play" if it offers one; a dialog with no
  name that opens over what was typed hides nothing (D-252). Once a plan
  pressed or typed in a page, the media player's `play` is not offered, unless the request
  names the music (D-253). The control is picked by what pressing it would do, not by its name,
  and `done` is held back while the media players say that nothing plays (D-254). "Otra vez" refuses a planned press.
* Built (D-228): a step's slot question reads the steps that ran as well as the request
  and the texts read, marked as data: a value still comes only from the request or a
  look. An answer that cannot be used is asked once more, saying why, unless the step
  needs an item no step listed or no time is left; a second one rules the tool out
  (D-232).
* Built (D-232): a failure is an observation. A step that fails goes back to the model
  as its result ("open_url site=x failed: «no site named»", clipped and marked as
  data), and the next turn chooses again, told under the results to do that part
  another way only with a tool that does exactly it, or go on, or answer `cannot`; the
  step counts as one of the 4 actions, opens no app and lists no items. A tool whose slots the model cannot fill after the retry is
  ruled out: the turn is spent, nothing runs, the tool leaves the step's choices until a
  step does its part of the request (D-244), and
  the next turn reads it under "Tools you chose that cannot serve this request". A
  refused step, a denied confirmation and a failed red step still end the plan. The plan
  ends `stuck` when the step that just failed is asked again, the same step with the
  same slots fails a second time, or two tools fail with the same text; it then says
  what it tried, why when Orfeo knows it in the user's words, what it did, and that the
  rest is left ("No pude terminarlo: probé «…» y falló…").
* Built (D-179): the planner may answer `cannot` instead of a step: no tool does what is
  asked, or it would send secrets or destroy data. It runs nothing more, its `say`
  telling why, and the plan ends `cannot`, a failure in the history (D-246).
  `evals/plans/decline.yaml` holds such requests beside near-misses
  that must act.
* Built (D-178): a step acts on what an earlier step listed. A handler's reply may
  carry `items`, each an id and a label (a mail thread, a feature); in a plan the model
  reads back the first 20 labels, each cut to 80 characters, numbered under the
  reply ("1. Factura de marzo"), never an id. A tool's `ref` slot names an item by that
  number, from the latest step whose reply carried items: the slot question shows the
  list again and offers only `"1"` to `"n"`, and Orfeo maps the number back to the id,
  so the model never copies one. Such a step is always said back for "confirmo",
  whatever its risk, naming the items by their labels ("…; thread «Factura de
  marzo»"); `orfeo run` refuses it, "otra vez" never repeats it, and it carries the
  trust of the reply its items came in. A private reply's items stay out of the plan
  with its text. Outside a plan, or before any step listed items, a ref slot fails with
  why. Each item has a kind, and a ref slot picks only items of its own kind listed by
  its own plugin (D-183): `retry_step` is offered no number for a list of features.
* Measured (D-180): `evals/plans/mcp.yaml` asks the planner for picks against fake tools
  named and shaped as Mailspring's and Demeteo's MCP tools. On gemma4, when the planner
  names the tool, its pick is right every time (by description, by ordinal, several, or
  none); what fails is the tool: a list's items fed to a tool that wants another kind of
  item, a single read for several, a list where nothing fits not ended. With kinds
  (D-184) the tool chosen is no better, but a wrong-kind pick is refused, never run.
  A tool whose needed ref slot no item of the latest result can fill is left out of
  the step's choices (D-185): tool choice 57 % with and without 80 distractors.

### Executors

`hyprctl dispatch` / Hyprland IPC, `dms ipc call`, `wtype`, `wpctl`, `playerctl`,
`grim`/`grimblast`, `cliphist`, `.desktop` launch, D-Bus. No raw shell for the LLM —
allowlisted tools only.

### Feedback

Overlay (listening / heard / doing), notifications, optional TTS (built up to the
engine, D-096: `[tts]`, the `Synthesizer` port, pw-play playback, the wake word deaf
while Orfeo speaks). A badge shows when a
non-local provider answered (built, D-072: "LLM", "LLM · LAN", "LLM · nube").

## Model layers

| Layer | Default (local) | Alternatives | Remote allowed |
|---|---|---|---|
| Wake word | openWakeWord | Porcupine | ❌ never |
| VAD | Silero | webrtcvad | ❌ never |
| STT | Parakeet TDT 0.6B v3 | faster-whisper large-v3-turbo, whisper.cpp | ✅ |
| Templates | Hassil | — | n/a |
| Decision | Laya-multilingual (fine-tuned) via Ollaya | Kev 0.8B/4B, Jev | ✅ |
| Slot LLM | Qwen3 4B, structured output | any | ✅ |
| Agent LLM | Qwen3 14B Q4 (llama-server) | Qwen3-30B-A3B | ✅ |
| Text LLM (tidy, translate, rewrite) | gemma4 (Ollama) | any | ✅ (privacy-gated) |
| Vision (`ask_screen`, D-111) | gemma4 (Ollama; it lists `vision`) | Qwen-VL (llama.cpp mmproj) | ✅ (privacy-gated) |
| Reader (a mail's need, D-196) | the slot model | any local | ❌ never |
| TTS | Kokoro-82M (es and en, D-255), Phonon 40M (es, CPU, D-099) by choice | Piper | ✅ |

### Providers (by protocol, not vendor)

* `openai` — llama-server, vLLM, Groq, OpenRouter, OpenAI (`/v1/chat`, `/v1/audio/*`)
* `ollama` — `openai` + `keep_alive`, `num_ctx` (the context every request and the
  prewarm ask for, D-150; Ollama's own default is 4096 tokens), `/api/ps`,
  pull-on-missing, prewarm
* `systemone` — Jev wire format (Ollaya, Jev, H2O-Lightning-4B)
* `anthropic` — the Claude API's Messages API (`/v1/messages`), built (D-118): always
  `trust = "cloud"` and an `api_key`, over httpx with no SDK
* `inprocess` — models loaded inside the daemon

Structured output is requested as a schema; each provider translates it (GBNF for
llama.cpp, JSON schema for Ollama/OpenAI-compatible, `output_config.format` structured
outputs for `anthropic`, less the keywords it refuses: `maxLength`, `minimum`, …, which
binding checks again).

Each model layer may name a **fallback chain** (built, D-095): `fallback =
["provider:model", …]`, tried in order when the entries before fail. Any failure moves
on: unreachable, a timeout, an HTTP error, or a reply that is not the JSON asked for; an
answer outside the catalog does not, since it is the matcher's verdict, not a provider
failure. The layer's `timeout_seconds` bounds the whole chain, each entry getting what
is left (none started with under 0.5 s), so a 6 s slot miss stays 6 s. An entry that
fails is benched for 60 s, in memory: tried after the others, so a provider that is down
costs one utterance a minute. Only the layer's own model is warmed, and a local slot model
then reads the prompt of the catalog in force, at start and whenever the model or the
prompt changes, so the first utterance does not wait for it (D-259); fallbacks are built
(their key resolved) at first use. Each event names the trust of the provider that
answered (`trust`), and the log which entry answered and why the ones before failed.

### Trust & privacy

Each provider has `trust = local | lan | cloud`. A policy caps trust per data kind:

```toml
[privacy]
max_trust.audio      = "lan"
max_trust.screenshot = "local"
max_trust.transcript = "cloud"
max_trust.clipboard  = "lan"
max_trust.desktop    = "local"
max_trust.search     = "local"
max_trust.plugin     = "local"
max_trust.session    = "local"
```

A config that violates the policy is rejected at load, fallback chains included.
Built (D-067): every kind defaults to `local`; every profile's layers are checked, even
a layer turned off; a `local` provider must be on a loopback host, and an Ollama cloud
model (`*-cloud`) is refused in any layer (D-071). The text LLM is sent the selection
`dictate_edit` reads off the clipboard, so `max_trust.clipboard` caps it as well as
`max_trust.transcript`, in every profile (D-092). Every entry of a layer's `fallback`
chain is checked exactly like its own provider, with the same caps, the Ollama cloud
refusal and every profile (D-095): one past the policy rejects the config; it is never
skipped at run time, so no failure can route the text farther than the config allows.
The agent layer is sent the selection `ask_selection` asks about, so `max_trust.clipboard`
caps it too, in every profile and fallback (D-111). The vision layer is sent a
screenshot and the question: `max_trust.screenshot` and `max_trust.transcript` cap it,
in every profile and fallback entry, failing closed (D-111). What the agent's steps
answer (a song title, a timer's words, a plugin's reply) is a new kind, `desktop`,
default `local`: `max_trust.desktop` caps the agent layer in every profile and fallback,
whether or not `act` is offered (D-116). A plan's look reads the selection and the
vision model's account of a screenshot, so `max_trust.screenshot` caps the agent layer
too, unconditionally (D-123). A web lookup (D-127) is a kind of its own, `search`,
default `local`: `max_trust.search` caps `[search] trust`, where the query goes, and,
since the results say what was searched for, the agent layer that reads them, in
every profile and fallback: transcript, clipboard, desktop, screenshot and search. The
query is not capped by `max_trust.transcript`: allowing a search engine is not allowing
a model to hear everything.
A plugin's handler (D-134) is given the match's slot values and may send them on to a
service of its own; that is a kind of its own too, `plugin`, default `local`. A
`plugin.toml` declares in `[network]` how far its handlers send (`reaches`, `local` when
left out) and any other kind they read on their own (`sends`); an enabled plugin whose
`reaches` is past `max_trust.plugin`, or past the cap of a kind it `sends`, is refused
at catalog load: its intents load and fail with "handler not allowed: …", `orfeo
catalog check` names each refused handler and `orfeo config check` reports it as a
problem. The rest of the config still loads. A voice session with a coding agent
(D-137) sends every turn and whatever the agent reads to its model: a kind of its own,
`session`, default `local`, which refuses the mode until it is `cloud`. This is a
declaration, not a sandbox:
nothing confines the plugin's process, and enabling its directory is still the trust
grant (D-119). A reply from a plugin that reaches past this machine carries that trust
on its `answered` event, as a provider's answer does.
An MCP plugin's server (D-181) is held to the same declaration: the slot values its
tools are sent are kind `plugin`, its `[mcp] url` must be on this machine while
`reaches` is `local` (as a `local` provider must, D-067), and what the agent reads back
from a tool is `desktop`. No kind is new; a server's own answer about itself (its tool
descriptions and hints) reaches no model and decides no risk.

### Config sketch

```toml
[providers.local-llama]
kind = "openai"
base_url = "http://127.0.0.1:8080/v1"
trust = "local"

[providers.homelab]
kind = "ollama"
base_url = "http://<homelab-host>:11434"
trust = "lan"
keep_alive = "30m"
num_ctx = 8192          # the slot prompt lists the catalog: past 4096 tokens since D-147

[providers.openrouter]
kind = "openai"
base_url = "https://openrouter.ai/api/v1"
api_key = "secret:provider=openrouter"
trust = "cloud"

[layers.agent]
provider = "local-llama"
model = "qwen3-14b-q4_k_m"
fallback = ["homelab:qwen3:14b"]
timeout_seconds = 4.0
```

Built so far (D-067, D-068, D-070, D-090, D-092, D-111, D-118, D-196): `kind` `ollama`,
`openai` and `anthropic`;
`api_key` only as `env:VAR` or `secret:attribute=value`; four layers, the slot LLM, the
agent LLM, the text LLM and the vision model, all sending the transcript
(`max_trust.transcript` caps them), the text and agent LLMs the selection too
(`max_trust.clipboard` caps them), and the vision model a screenshot
(`max_trust.screenshot` caps it); and the reader, which sends no transcript, only
mail the user did not ask to hear (`desktop` data), so every entry of its chain must
be `local` whatever `max_trust.desktop` allows:

```toml
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"
keep_alive = "30m"

[layers.slot]
provider = "ollama"
model = "gemma4"
timeout_seconds = 6.0     # the default (D-227); bounds the whole chain
# enabled = false         # e.g. in [profiles.gaming.layers.slot]
# fallback = ["homelab:qwen3:14b"]  # "provider:model", in order (D-095); each one is
                                     # held to [privacy] like the provider

[layers.agent]            # answers ask_general, and ask_selection (D-111); plans act (D-116)
provider = "ollama"
model = "gemma4"
timeout_seconds = 8.0     # the default; a plan gets at least 30 s
# deny = ["lock"]         # built-in intents the agent may not use
# tools = ["todo_add"]    # plugin intents it may (none by default)

[layers.vision]           # answers ask_screen from a screenshot (D-111); never warmed
provider = "ollama"
model = "gemma4"          # `ollama show gemma4` lists the vision capability
timeout_seconds = 20.0    # the default

[layers.text]             # tidies, translates, rewrites (D-090, D-091, D-092)
provider = "ollama"
model = "gemma4"
timeout_seconds = 6.0     # the default

[layers.reader]           # what each unread mail asks of you (D-196); off until set
provider = "ollama"       # local only, fallbacks too, whatever max_trust.desktop says
model = "gemma4"          # the slot model, held once

[dictation.clean]         # whose dictation is tidied first; none by default
classes = ["thunderbird", "discord", "org.telegram.desktop"]

[dictation.chat]          # pasted into, a line break is Shift+Return (D-101, D-108);
classes = ["beeper"]      # added to the built-in chat classes, never taking one away

[audio]
source = "orfeo.echo-cancel"  # record from contrib/pipewire's echo canceller (D-109)

[wake_word]
ignore_apps = ["FreeRDP"]     # recording never pauses the wake word (D-109)
# pause_for_apps = false      # never pause it for another app

[profiles.gaming]
layers.text.enabled = false   # tidies nothing, whatever the classes
```

`orfeo config check` lists the layers and providers in force, each layer's `fallback`
in the order it is tried; `orfeo match` shows the layer that matched (`layer   llm`).
A profile's `fallback` replaces the list; `fallback = []` clears it.

An `anthropic` provider (D-118) is always `cloud` and needs an `api_key`; `config check`
refuses it otherwise, and as a voice, since the Messages API serves no `/audio/speech`.
It serves every LLM layer, the vision layer included, once `[privacy]` lets the layer's
data go to the cloud. A request carries the key in `x-api-key`, `anthropic-version:
2026-10-21` and no `temperature` (that version refuses one); thinking is the model's
default; nothing is warmed, since a warm-up would be billed.

```toml
[privacy]
max_trust.transcript = "cloud"
max_trust.desktop = "cloud"     # the agent layer reads tool results (D-116)
max_trust.screenshot = "cloud"  # and what a plan's look saw (D-123)
max_trust.clipboard = "cloud"   # and the selection it is asked about (D-111)
max_trust.search = "cloud"      # and web results (D-127)

[providers.claude]
kind = "anthropic"
base_url = "https://api.anthropic.com/v1"
trust = "cloud"
api_key = "secret:provider=anthropic"

[layers.agent]
provider = "ollama"
model = "gemma4"
fallback = ["claude:claude-haiku-5-5"]   # asked only when the local model fails
```

Audio outputs are named by hand (D-075): each spoken name maps to a piece of the
output's PipeWire name, as `wpctl status` lists it. Every profile shares them.

```toml
[audio.outputs]
altavoces = "E2x2"
speakers = "E2x2"
monitor = "Odyssey"
```

`[web]` (D-082, D-083), which every profile shares: where `web_search` sends what was
said, an https URL with `{q}` exactly once (URL-encoded query; Google when unset), and
the sites `open_url` opens by spoken name, https only. `orfeo config check` always shows
`web.search_url`, since a spoken search leaves the machine.

```toml
[web]
search_url = "https://duckduckgo.com/?q={q}"   # default: https://www.google.com/search?q={q}

[web.sites]
github = "https://github.com"
"hacker news" = "https://news.ycombinator.com"
```

`[search]` (D-127), which every profile shares: the search engine `ask_web` and a plan's
`web_lookup` ask, by its JSON API; only `kind = "searxng"` is built. `trust` is how far
the query goes, capped by `max_trust.search` at load; `results` (1 to 10) is how many
results a model reads, snippets only, at most 2000 characters in all; nothing is ever
fetched. Without the table nothing is looked up. `orfeo config check` always shows it.

```toml
[search]
kind = "searxng"                     # the default
base_url = "http://127.0.0.1:8888"   # the default: SearXNG on this machine, JSON format on
trust = "local"                      # the default; "lan" needs max_trust.search = "lan"
timeout_seconds = 5.0                # the default
results = 5                          # the default
locales = { es = "es-CO" }           # the engine's region per language (D-128); else "es"
```

`[notes]` (D-200), which every profile shares: the markdown vault "apunta que …" writes
into, off until `vault` is set. Orfeo writes a file under `folder` and nothing else: no
git, no index, no program run; committing and pushing are yours. `note_search` reads the
`search` folders. Paths in `folder` and `search` are relative to the vault, without
`..`. `orfeo config check` shows it.

```toml
# [notes]
# vault = "~/notes"            # turns notes on; absolute, or from ~
# folder = "notes/inbox"       # the default: where each note is written
# search = ["notes"]           # the default: what "¿qué apunté sobre …?" reads
# tags = ["voice"]             # the default: each note's tags
```

`[browsers]` (D-089), which every profile shares: the window classes the tab intents
take for browsers, each with its engine (`gecko` or `chromium`), whose keys it presses.
Firefox, Firefox ESR and Developer Edition, LibreWolf, Zen and Floorp (`gecko`) and
Chrome, Chromium, Brave, Vivaldi and Edge (`chromium`) are built in; an entry adds a
class or replaces a built-in one. `keys` replaces an intent's shortcut, written
`MODS+key` (modifiers `CTRL`, `SHIFT`, `ALT`, `SUPER`; the key an xkb name such as `t`,
`Tab`, `Page_Down`, `F5`); for `tab_go` it names only the modifiers held with the
tab's digit. `orfeo config check` lists every class with its engine and any keys it
overrides.

```toml
[browsers]
thorium = "chromium"
zen = { engine = "gecko", keys = { tab_next = "CTRL+Tab", tab_go = "CTRL" } }
```

Default keys (Linux), the same in both engines except `tab_go`:

| Intent | Gecko | Chromium |
|---|---|---|
| `tab_next` / `tab_prev` | Ctrl+Page_Down / Ctrl+Page_Up | same |
| `tab_go` N (1–8), last | Alt+N, Alt+9 | Ctrl+N, Ctrl+9 |
| `tab_close` | Ctrl+W | same |
| `tab_reopen` | Ctrl+Shift+T | same |
| `tab_new` | Ctrl+T | same |
| `page_reload` | F5 | same |
| `page_back` / `page_forward` | Alt+Left / Alt+Right | same |

### Profiles

| Profile | Workstation GPU | Homelab 3060 |
|---|---|---|
| default | STT + decision + 14B + vision on demand (~13 GB) | fallback |
| gaming / Resolve | STT + decision only (~3 GB) | agent LLM + vision |
| heavy | Qwen3-30B-A3B agent | slot LLM + vision |
| offline | everything local | — |

Switch by voice, CLI, or auto-rule (e.g. fullscreen game focused).

Built so far (D-057, D-060, D-061): a profile is a `[profiles.<name>]` table in
`config.toml` that patches the top-level settings (`wake_word`, `stt.device`,
`earcons`, `dictation.paste_classes`, `dictation.latch_idle_seconds`,
`dictation.clean.classes`, `dictation.chat.classes`, which a profile adds to, the
model layers); `default` is the top level. "Perfil gaming" / "switch to the gaming profile", `orfeo profile gaming` or
the `profile` request switch it, and it is remembered in `state.toml`. It applies at once, except `stt.device`,
`dictation.paste_classes` and `dictation.chat.classes`, which wait for a restart.
`state.toml` also keeps three switches said over the profile's choice: the wake word
(`wake_word`), the voice (`tts`, "activa la voz" / "turn the voice off") and the
earcons (`earcons`, "silencia los sonidos" / "turn the sounds on", D-142); a profile
switch drops all three, and `orfeo config check` shows the settings with them.

The auto-rule (built, D-117): `[auto_profile]` names a `profile` and window `classes`
(`*` is any run of characters, case is ignored). While a **fullscreen** window of a
listed class has the focus, that profile is in force; when the window loses the focus
or leaves fullscreen, the chosen profile comes back after 5 s, so an alt-tab out and
back reloads no model. The rule's switch is in memory only: `state.toml` keeps the
profile chosen by voice, CLI, the `profile` request or a scene, which is what comes
back (and what a restart starts on, the rule then applying again if the window is
still there). A spoken wake-word switch still beats the rule's profile, as it beats
any profile. A manual switch wins while the rule matches: the rule stays quiet until
its window has gone for the same 5 s, then applies at the next match. The rule in
force is the chosen profile's, so a profile can patch it (`[profiles.work.auto_profile]
classes = []` keeps work from ever switching). It switches as `profile_set` does, so
the supervisor loads and unloads models; `status` and the `profile` request say
`auto` / `profile_auto`. The focus comes from Hyprland's event socket, each burst of
events answered by one `hyprctl activewindow -j`; maximized is not fullscreen.

The model supervisor (built, D-112) keeps the local Ollama models of the profile in
force loaded, and only those: at start, on a switch and on a `reload` that changes a
layer, it lists what is loaded (`/api/ps`), unloads what the profile no longer uses
(`keep_alive: 0`), then loads what it uses (the provider's `keep_alive`), before the
layers' own warm-up. A gaming profile whose layers are off frees their VRAM that way.
A server the pass could not reach at all (Ollama started after the daemon) is tried
again on its own, after 5 s and then at doubling waits up to 60 s, until it answers;
its models then load and the layers warm up again (D-191).
Only `kind = "ollama"` with `trust = "local"` is supervised, and only models some
profile names are ever unloaded; an active layer's fallbacks are kept, not preloaded.
Parakeet and Kokoro run inside the daemon: `stt.device = "cpu"` in a profile moves STT
off the GPU at the next restart. llama-server runs as one systemd unit per model, which
the same pass stops and starts by profile (D-120; see *Process architecture*).

Scenes (built, D-112) switch the profile and run a few intents in one phrase: "modo
juego", "modo trabajo", "modo concentración"; "gaming mode", "work mode", "focus mode"
(`scene_set`). Three are built in, `work` (profile `default`, `dnd_off`), `gaming`
(profile `gaming`, if the config has one; `dnd_on`) and `focus` (`dnd_on`); a
`[scenes.<name>]` table replaces one or adds another. Steps run under their own risk,
after every one is checked: none red, none meta, slot values that fit. A step that fails
does not stop the others; the profile stays switched. "Deshaz" afterwards undoes the
last step if it has an undo, and nothing older. A written scene takes a phrase from a
built-in one (`[scenes.trabajo]` says "trabajo" in place of `work`).

```toml
# ~/.config/orfeo/config.toml
[wake_word]
enabled = true           # off by default
model = "hey_jarvis"     # a stock name, or the path of a trained .onnx
threshold = 0.5
phrases = { es = ["orfeo", "hey jarvis"], en = ["orfeo", "hey jarvis"] }
follow_up_seconds = 4.0

[profiles.gaming]
wake_word.enabled = false
earcons = false
stt.device = "cpu"

[auto_profile]                # D-117
profile = "gaming"
classes = ["steam_app_*", "cs2", "resolve"]

[scenes.movie]                # "modo cine", "movie mode"
profile = "gaming"            # optional: none keeps the profile in force
phrases = ["cine", "movie"]   # optional: none says the scene's name
steps = ["dnd_on", { intent = "workspace_go", slots = { ws = 3 } }]  # at most 8
```

### Hot reload

A watch on `config.toml` + `conf.d/*.toml` → parse + validate everything (privacy, secrets)
→ invalid: keep old, notify → valid: per-layer diff, build new provider, health-check,
atomic swap; in-flight requests finish on the old one. Local model swaps use `overlap` or
`replace` depending on free VRAM (built: always `replace`, D-112). Runtime state (active profile; the wake-word, voice and sounds switches, D-142) lives in `state.toml`;
the hand-written config is never rewritten.

Built (D-113):

* **`conf.d/`.** Every `*.toml` in `conf.d/` beside `config.toml` is merged over it, in
  the lexical order of the file names (`10-llm.toml` before `20-work.toml`); hidden
  files (an editor's `.#lock`) and other suffixes (`.toml~`, `.toml.disabled`) are left
  out. A table merges key by key at any depth, so a fragment's `[layers.slot] model =
  …` changes only the model and `[providers.homelab]` adds a provider; any other value,
  an array included, replaces the earlier one whole (arrays are not appended). A key
  cannot be removed, only given another value. A file that cannot be read or parsed is
  named with its own path, every one of them; a problem of the merged settings names
  all the files it came from (`…/config.toml + conf.d/10-llm.toml`). `conf.d/` without
  a `config.toml` is fine; `orfeo config check` reads the same merge.
* **The watch.** The daemon looks at the files' mtime, size and inode every 0.5 s
  (stdlib polling: no dependency watches files). An edit is taken once the files have
  stayed as they are for 0.5 s, so an editor's save burst is one reload; a fragment
  added or removed counts. It then runs exactly what the `reload` request runs
  (config, state, catalog, apps) and publishes `reloaded` with `via: "watch"`. Invalid
  → the settings in force are kept, every problem is logged and published as
  `reload_failed`, and shown in a toast (only without a UI, D-055) or in the DMS
  plugin's OSD.
* **Providers.** Already swapped, not changed: a reload builds a new executor and
  takes the utterance lock, so an utterance finishes on the executor it began with;
  each LLM layer keeps one chain per (layer settings, providers), so an unchanged
  layer keeps its chain and what it remembers of failures, a changed one gets a new
  chain at its next use, and a call already made finishes on the old one. Not built:
  a health check before the swap (a changed layer is warmed after it), and the
  `overlap` / `replace` of local models, which waits for the model supervisor.

### Secrets

`secret:provider=<name>` → libsecret via `secret-tool` (gnome-keyring). `env:VAR` as
fallback. Resolved on load, memory only, never logged. Locked keyring → remote providers
needing keys are unavailable; local keeps working.
Orfeo's app stores a provider's key through the daemon's `secret_store` (D-211):
`secret-tool store`, the key on its stdin, under `provider=<name>`, and only the
reference is written to config.

## Interaction / UX

### Activation

* **Push-to-talk** on a spare mouse side button (Hyprland `bind` + `bindr` for press/release).
  * Hold → command / ask; release ends the utterance.
  * Dictation on its own trigger. Built (D-065): on the MX Master 3 the gesture (thumb)
    button is the command trigger, through a Solaar rule (`contrib/solaar/rules.yaml`)
    that holds the XF86Tools key while it is held; dictation stays on SHIFT+F13, so no
    button is taken from browsers (back/forward stay theirs).
  * Double-tap → latched dictation until tap again, "fin del dictado" or a pause.
  * Tap while processing → cancel.
  * Built (D-051): `ptt_down` / `ptt_up` / `ptt_cancel` over the socket, with keyboard
    binds for testing in `contrib/hyprland/` (hold F13 for a command,
    SHIFT+F13 to dictate; F13 bound by key code). `orfeo.conf` is for a hyprlang config
    (`source = <checkout>/contrib/hyprland/orfeo.conf`); `orfeo.lua` for a Lua config
    (Hyprland 0.57+: symlink it into `~/.config/hypr/lua/` and `require("lua.orfeo")`).
    A press is capped at 30 s.
  * Latched dictation, built (D-064): double-tap the dictation trigger (SHIFT+F13; a tap
    is let go within 0.3 s, the second press comes within 0.4 s), or send
    `{"cmd":"latch"}` / run `orfeo latch`. Each stretch of speech followed by 0.7 s of
    silence is typed as it ends, spoken edits included; nothing said while latched runs a
    command. It ends on a tap of the dictation trigger, a command press (which is then
    heard as a command), `ptt_cancel`, "fin del dictado / termina el dictado / end
    dictation / stop dictation", `dictation.latch_idle_seconds` without speech (8 s) or
    after 5 minutes. A dictation tap alone is never transcribed. By voice (D-104): a
    command press of "comienza / empieza / inicia el dictado", "empieza a dictar",
    "dicta", "modo dictado", "start dictation", "start dictating", "dictation mode"
    (`dictate_start`) latches it too, as does that phrase after the wake word.
* **Wake word** "Orfeo" (custom openWakeWord model). VAD endpointing, then a ~4 s
  follow-up window for chained commands without re-waking; after an answer said aloud,
  it opens when the voice ends (D-106).
  * False-trigger defenses: score threshold → transcript must start with the wake word →
    PipeWire `echo-cancel` so media/TTS can't trigger it → auto-off in the gaming profile
    and while another app holds the mic.
  * Built (D-058, D-059, D-061), off by default: `wake_word.enabled = true` in
    `config.toml`, or say "activa la palabra de activación" / "turn on the wake word"
    ("deja de escuchar" / "stop listening" turns it off; remembered in `state.toml`).
    Until a model trained for "Orfeo" exists, the stock "hey jarvis" model stands in; a
    transcript must start with "Orfeo" or "hey jarvis". Endpointing, the transcript gate,
    "escribe…/write…" for dictation and the 4 s follow-up window are built; a press
    pre-empts the wake word. `orfeo wakeword score FILE.wav` helps tune the threshold.
  * Built (D-109): the wake word pauses while another app records from a microphone
    (a call, a voice chat), named in the `wake_word` event and `status`, and resumes when
    it stops; push-to-talk goes on. `wake_word.ignore_apps` names apps that never pause
    it (a remote desktop holds the microphone while open); `pause_for_apps = false`
    turns it off. Echo cancellation is PipeWire's own module, in
    `contrib/pipewire/orfeo-echo-cancel.conf`: `[audio] source = "orfeo.echo-cancel"`
    has Orfeo record from it, at the next restart.
    Pending: more voices in the trained model.
* **Bluetooth headsets (planned).** The microphone is open all the time (the pre-roll and
  the wake word), so recording from a headset's `bluez_input` makes WirePlumber hold the
  headset in its call profile (HFP: mono, 16 kHz both ways) for as long as Orfeo runs,
  which ruins playback. Without `[audio] source` Orfeo records from the default source,
  which a headset becomes once connected; with one set, PipeWire still falls back to the
  default when it is missing (D-142). Planned: `[audio] bluetooth`, per profile:
  * `"avoid"` (the default): never record from a Bluetooth source (`device.api =
    bluez5`), through `pactl` as the wake word's pause already does. Another microphone
    is used if there is one; if none, the microphone closes, the wake word pauses
    (named in `wake_paused_by`) and a press plays the trouble earcon with "only the
    headset's microphone is available". The headphones stay in A2DP.
  * `"push_to_talk"`: on a Bluetooth source, no capture while idle: no wake word, no
    pre-roll; the headset's microphone opens on the press and closes on its release.
    Each press switches the headset to HFP (~1–2 s; playback mono meanwhile) and may
    lose the first syllable, so a "ready" earcon would mark when to speak.
  * `"always"`: today's behaviour.
  The choice follows a headset connecting or leaving while Orfeo runs (the `pactl
  subscribe` watch D-109 already keeps), and the popout's microphone tile says when a
  headset was avoided. `avoid` first; `push_to_talk` as a second slice. Today's
  workaround: a wired or webcam microphone named in `[audio] source`.

### Mode selection

Explicit by trigger: the dictation trigger never runs commands. The command trigger
types text only when told to: a transcript that starts with a dictation prefix
("escribe… / dicta… / write… / type…", after "Orfeo" and courtesy) is typed as a
dictation, the prefix dropped, exactly as hands-free (D-104); the prefix alone types
nothing, except "dicta", which starts latched dictation. The wake-word path is biased
to command with the same prefixes forcing dictation.

### Feedback

States: listening (level + partial transcript) → thinking (router layer) → done (✓ +
plain-language summary, e.g. "Firefox → ws 3") / error / confirm?

* Earcons on every transition — the only feedback guaranteed in fullscreen. Built
  (D-055): six short tones Orfeo generates itself into `$XDG_CACHE_HOME/orfeo/sounds/`
  and plays with `pw-play`, on by default (`orfeo daemon --no-sounds` turns them off),
  with or without a UI: `listening` → listen (rising), `transcribing` → release
  (falling), `ran`/`handled`/`confirmed`/`undone`/`typed` → success, `no_match`/
  `failed`/`refused`/`unheard`/`error`/`typed` copied or failed/`audio` failed → trouble,
  `pending` → question (two pings), `cancelled`/`expired`/`discarded` → drop. `heard`,
  `reloaded`, `reload_failed` and `silence` are quiet. The wake word (D-061) adds `wake` → wake (three
  quick rising notes), `gave_up` → drop and a failed `wake_word` → trouble. Latched
  dictation (D-064) adds `latched` → latch and `unlatched` → unlatch; its segments are
  quiet unless typing or transcribing fails. A timer going off (D-085), `timer_fired`,
  rings the alarm: the success interval three times, about a second. Earcons follow
  the profile's `earcons` unless `--sounds`/`--no-sounds` pins them. "Silencia los
  sonidos" / "mute the sounds" (`sounds_off`) and "activa los sonidos" / "turn the
  sounds on" (`sounds_on`) switch them over the profile, remembered in `state.toml`
  (D-142); a switch against what the command line pinned fails and says so.
* Toasts only without a UI (D-055): while a client subscribed with `"ui":true` is
  connected, the daemon shows no `notify-send` toasts, since the UI shows the same thing
  from events; when the last one leaves, toasts resume.
* UI is a **DankMaterialShell plugin** (QML): bar pill (mic state, profile, remote badge),
  transient OSD at bottom center, answer panel. The daemon publishes state over IPC and
  knows nothing about the UI, so a standalone layer-shell client can replace it.
* Feedback UI (M5, D-056): `contrib/dms-plugin/orfeo/`, a composite DMS plugin. One
  daemon surface holds the socket (a request connection and a `subscribe` with `ui: true`)
  and shows DMS's own OSD at the user's OSD position; the bar pill shows mic state
  (listening command vs dictation, transcribing, pending with a countdown, audio off /
  loading / failed, daemon down); its popout lists recent utterances and the cheat sheet
  (`help`, es/en). Install with `mise run dms-plugin-install`. With the wake word
  (D-061), a small ear beside the mic shows while Orfeo is woken or awaiting a
  follow-up, and the popout names the active profile and a failed wake word. With the
  LLM layers (D-072), the OSD marks what a layer resolved with an "LLM" chip, the pill
  shows a LAN or cloud mark while a layer in force is not local, and the popout names
  the models and marks LLM entries in the history. The chip follows the provider that
  actually answered, a fallback included ("LLM · LAN" when the LAN host stood in, D-095);
  the popout lists each layer's chain.
* Trying the UI by hand without speaking: `contrib/dev/fake_events.py` serves the socket
  protocol on a socket of its own, plays canned listings, `focused` and the list panel
  typed on its stdin, and prints each request the plugin sends. The plugin's `socket`
  setting (`"orfeo": {"socket": PATH}` in DMS's `plugin_settings.json`, which the plugin
  watches itself, D-209) points it there; unset, it dials orfeod's. Its QML runs under Qt Quick Test in the gate
  (`tests/qml`, `mise run qml-test`).
* OSD shows the "this" target captured at speech start ("→ kitty"). Built (D-143): the
  listening card names the class of the window that had the focus as the press or the
  wake started (`target`), shortened ("org.mozilla.firefox" → "firefox"). A window
  intent acts on that window (D-166): one marked `this_window` that the focus left
  while Orfeo thought focuses it again first, and fails if it has closed.
* The OSD is one card whose shape follows the state (D-139): listening draws the
  microphone's level as bars (`level` events); thinking sweeps a shimmer under the
  title and lists the router layers in force, the one at work filled from `thinking`
  events (D-143: the templates until one comes; vision, the search, the text model or
  the voice session as a chip of its own while it works);
  done states the action in words (`label`) and names «deshaz» when it would undo it
  (`undo`); a plan is a stepper, one labelled step per row; a red question is an
  error-tinted card with a countdown ring, the argv it will run (`argv`) and the
  «confirmo» / «cancela» pills; a short answer is set large, with a small wave while
  it is said (`speaking`).
* The popout (D-140): a header with the connection and an ES | EN switch that sets the
  cheat sheet's language and the popout's own words; four tiles (microphone, wake word,
  profile, models, the chains on hover; the microphone names the source it records
  from and warns when it is not `[audio] source`, D-142); quick toggles, each saying
  an intent as a `transcript` (its first cheat-sheet phrase, the tooltip "Lo mismo que
  decir «…»"): the wake word (`wake_word_on` / `_off`), the voice (`voice_on` /
  `_off`), the sounds (`sounds_on` / `_off`, unavailable while `--sounds` /
  `--no-sounds` pins them), and the scene, a picker of `status`'s `scenes`, each saying
  `scene_set`'s phrase with the scene in its slot, the current `scene` marked (D-142);
  and two tabs. History: each entry in words (`label`), its utterance and how
  long ago, with «deshaz» and «eso no» as buttons on the entry they would act on, said
  as transcripts too, and «repite» on every entry the daemon calls `repeatable`, sent
  as a `repeat` request naming it by its `at` (D-146). What can I say: a live search over phrases, ids and
  areas, examples for the focused window's app (a browser, a terminal or chat, a
  player: `ToplevelManager`'s app id), and the areas with each intent's risk. Every
  phrase a button says, the answer panel's included, goes out with `"button": true`,
  so a voice session never takes it as a turn (D-148), and an open question (a red
  action or Claude's tool call held for «confirmo», a choice) waits on (D-149).
* Ask answers: short → OSD (+ optional TTS); long → panel with markdown, copy, voice
  follow-ups. Built (D-070): the short path without TTS. The `answered` event carries
  `question`, `answer` and `lang`; the DMS plugin shows it in the OSD for 5–15 s by
  length, and without a UI it is a toast (summary: the question). Built (D-094): the
  panel and voice follow-ups. A long answer's event adds `long: true` and carries all
  of it; the plugin opens it in a DMS modal (`OrfeoAnswerPanel.qml`): Markdown,
  scrolled, a copy button, the model's badge, open until Esc, a click outside, its
  close button or "cierra la respuesta" / "close the answer" (`answer_close`). Since
  D-141 it is a card: the model that answered (Claude and the session's title for a
  voice session's answer) and, for a web answer, how many sources; the question large;
  the Markdown (headings, lists, tables, code in a box, citation marks raised) faded in
  block by block within 600 ms, beside the sources as cards (the result's title as
  plain text, else a name read from the link's path, and the host beneath, D-144), each
  opened by saying `open_link` with its link; a footer with «Leer en voz alta», or «Detener» while the
  voice speaks (`ptt_cancel`), copy, and «Cuéntame más» (`ask_more`) where it applies.
  Built (D-145): `answer_say` ("léela en voz alta", "lee la respuesta", "read it
  aloud", "read the answer") says the last answer shown again, of any kind (the
  agent's, a web or screen answer, a handler's reply, a voice session's), as prose
  (D-098), in its own language, even with `[tts] enabled = false` or `when =
  "without_ui"`: it was asked for. The daemon keeps it in memory for 15 minutes; a
  reply that must not be said (copied text) forgets it. It fails "no answer to read"
  with none kept, and says why when no voice can speak (none built, a press held,
  dictation latched, an utterance being recorded); a press or `ptt_cancel` cuts it off,
  and `speaking` events bracket it. In a voice session it is Orfeo's, not a turn.
  The panel's «Leer en voz alta» reads what the panel shows, not the last answer shown,
  which may be a newer short one in the OSD (D-147): it says `answer_say_panel`'s first
  cheat-sheet phrase in the answer's language ("lee la respuesta del panel", "read the
  panel's answer"), which reads the last answer that went to the panel (a long answer,
  a voice session's, or a web answer `answer_sources` opened), under the same rules. Without
  a UI, its toast holds only the first 240 characters and its length.
  TTS (D-096, D-097): with `[tts] enabled` the answer (a long one whole, as prose,
  without headings, tables or code, D-098), a handler's reply (not copied text) and a timer going off are said in
  the match's language, `when = "always"` or `"without_ui"`, per profile; a press, a
  latch or `ptt_cancel` cuts the voice off, and the wake word hears nothing while it
  speaks. It is said a sentence at a time (D-102): the first plays as soon as it is
  made, each next one made while the one before plays. Each language names its engine before its voice (D-099): the
  defaults are Kokoro-82M's `ef_dora` and `af_heart` (phonemes from espeak-ng, through
  phonemizer, the `kokoro` extra); Phonon (`phonon-40m-es` through `ptts`, on the CPU,
  ~14x realtime, the `phonon` extra) is asked for by name, its model non-commercial
  (D-255). A
  bare voice is the provider's `/audio/speech` when `[tts] provider` is set, capped by
  `max_trust.transcript`, else Kokoro's. `orfeo config check` shows each voice's engine.

  ```toml
  [tts]
  enabled = true          # off by default
  when = "without_ui"     # or "always" (the default)
  voices = { es = "ef_dora", en = "af_heart" }   # the defaults
  # es = "phonon:Nico"    # needs the `phonon` extra and its models
  # es = "kokoro:ef_dora" names Kokoro even when a provider is set
  # provider = "homelab"  # an openai provider: Kokoro-FastAPI on a LAN box
  # model = "kokoro"
  # timeout_seconds = 10.0

  [profiles.gaming]
  tts.enabled = false
  ```

### Confirmation and recovery

* 🔴 OSD states the exact action; "sí/confirm" or a PTT tap within 5 s runs it; Esc, "no",
  silence or anything unclear cancels. Built in the daemon: the question is a toast
  with the intent id and argv; "sí / hazlo / yes / do it" or the `confirm` command runs
  it; "no / cancela / cancel / stop" or the `cancel` command drops it; any other
  utterance drops it and is itself neither run nor pasted; at the deadline it expires.
  A red handler is resolved before it is held, and the question states what it said it
  would do (`app_kill`: the app, its pids, how many windows, and other apps' among them); "sí" runs exactly those
  steps, never a fresh resolve (D-110).
  `orfeo run` has no session and still refuses red (D-048). The toast asks for
  «confirmo» / “confirm”: STT often hears a bare "sí" as "See" or "Sim", which cancels.
* 🟡 Toast for ~8 s; where the manifest defines an undo, the toast offers it and
  "deshaz/undo" runs it. Built: "deshaz / undo" runs the undo of the newest action that
  ran, with its slot values, once; an action without an undo leaves nothing to undo
  (D-048).
* Low confidence → show top-2 interpretations, answer "uno/dos"; the pick is logged as a
  labelled example for the decision-model fine-tune. Built (D-069): the slot LLM names
  an `alternative` when a phrase could as well mean a second intent; the toast lists
  both for 8 s; "uno / dos / la primera / the second one" carries that one out as if
  heard alone (a red one still asks), "cancela" drops it, any other command sets it
  aside and runs. The pick goes to `picks.jsonl`.
* Wake-word utterances can trigger 🔴 actions only through confirmation, never directly.
* A click confirms too (D-210, built in D-212): `confirm` with `"click":true`, from a UI's
  «Confirmo», never a notification's action. The daemon refuses one within 0.5 s of the
  hold ("too soon", the item still held), counted for a tool call from when it was asked;
  one in time is recorded as «confirmo» said is (`via: "click"`), so "otra vez" asks for
  the action again before it runs. The 5 s window and the expiry are unchanged. A click
  on an option (D-216, `"option": N`) answers a choice or the agent's question asked as
  the number said would, under the same 0.5 s; a red option picked still asks.
* "Otra vez / again" re-runs the user's last command, against the current catalog, so
  its risk, toast and handler apply again (a repeated "abre firefox" focuses the window
  it opened). Saying it again repeats the same action, not the repeat (D-040); stray
  speech is passed over, a "sí" stands for the action it confirmed and an undo for the
  action it undid. A last command that cannot be repeated (about Orfeo itself, failed,
  refused, cancelled) runs nothing and says so; "otra vez" never reaches back to an
  older one (D-203).
* "Eso no / that's wrong" labels the newest routed utterance as misrouted in
  `misroutes.jsonl` for the fine-tune; it undoes nothing (D-019, D-040).

### Addressing

* A leading "Orfeo" and courtesy ("por favor", "¿puedes …?", "please", "can you …") are
  stripped before matching; matching ignores case and, as a fallback, accents (D-045),
  free text included, which keeps the accents said (D-084).

### Dictation

* Insert final text per utterance (live preview in the OSD only). Built (D-053): `wtype`
  with the text on stdin, never in argv; consecutive dictations within 30 s are joined
  with a space. If typing fails the text is copied with `wl-copy` and a toast says so
  (no paste, no clipboard restore). A "¿" or "¡" Parakeet glues to the word before
  ("estás?¿Qué") gets its space before it is typed or counted (D-108); a dictation the
  text model tidied, and a translation, too.
* Remote desktops and VMs (WinBoat's `xfreerdp` windows, Remmina, virt-viewer) ignore
  wtype's keymap, so dictation pastes there instead (D-054): save the clipboard
  (`wl-paste`, any type), copy, Ctrl+V to that window as key presses via
  `hl.dsp.send_key_state`, restore (or empty it again, if it was empty). The paste's
  copy is marked `--sensitive`, so cliphist and DMS's clipboard history skip it (D-108).
* Chat apps get dictation pasted the same way (D-108): wtype's temporary keymap lost
  "¿", "á" and the like there, and once a keycode read as Return sent a message
  mid-word. A pasted line break is a new line, never a send. "Nueva línea" there is
  Shift+Return, since Return sends the message (D-101). The chat classes are built in
  (Slack, Discord, Vesktop, Legcord, Telegram Desktop, Signal, ZapZap and other
  WhatsApp clients, Element, Teams for Linux, Mattermost); `[dictation.chat] classes`
  adds more, and `orfeo config check` lists every one in force. A window that cannot
  be found out is typed into, and gets Return. A chat in a browser tab is the
  browser's class, so it is not covered.
* In-dictation commands, only as a whole utterance: "nueva línea / new line" (Return,
  Shift+Return in a chat),
  "borra eso / delete that" (erases the newest piece Orfeo typed, repeatable), "punto /
  period" ("." without a space), "envía / enviar / envíalo / intro / send / send it"
  (Return as it is, even in a chat, where it sends: nothing typed before it is left to
  erase; latched dictation goes on, D-104). Parakeet punctuates, so no other punctuation words.
  Latched dictation (D-064) ends on "fin del dictado / end dictation" said alone,
  which is never typed.
* Dictation is not written to the history; command presses are (D-053).
* `dictate_clean`, built (D-090): into a window whose class `[dictation.clean] classes`
  names, a dictation is first tidied by the text LLM (`[layers.text]`): fillers, false
  starts and repeats dropped, punctuation and capitals fixed, nothing else changed; a
  spoken edit is never sent. A model that fails, is too slow, or writes far more than
  was said leaves the dictation typed as said, and the `typed` event says so (`tidy`
  `failed`, with `detail`); never a toast, never the words in the log. No classes, no
  tidying; a profile with the text layer off tidies nothing. No spoken toggle: a
  profile switches it.
* `translate_type`, built (D-091): a command press, "traduce al inglés: hola, ¿qué
  tal?", "translate to Spanish: see you tomorrow", types the text LLM's translation
  where a dictation would go, as one: spaced after the dictation before it, "borra eso"
  erases it, a remote desktop or a chat app gets it pasted. "Deshaz" right after takes
  it back.
* `dictate_edit`, built (D-092): a command press, "hazlo más formal", "corrige la
  ortografía", "make it more formal", "fix the grammar", "rewrite it as an email",
  rewrites by the text LLM what Orfeo typed last, while "borra eso" would still erase it
  (30 s), erasing it and typing the rewrite; else the primary selection, typed over
  (D-125). "Deshaz" puts the original back. The slot LLM never answers it for an
  utterance that starts with a dictation prefix (D-104). With "… y cópialo" / "… and
  copy it" the rewrite goes to the clipboard instead, nothing typed (D-125).
* `press_enter`, built (D-104): a command press, "envía el mensaje", "envíalo",
  "envía", "presiona / pulsa / dale enter / intro", "press enter", "hit enter", "send
  it", "send the message", presses Return in the focused window as it is, Return even
  in a chat app, through the dictation's typer (wtype, or the remote-desktop path).
  Yellow, no undo: a terminal runs its line, and a sent message stays sent.

### Discoverability

"¿Qué puedo decir?" → cheat-sheet panel; for now a toast with one example phrase per
intent, in the language the question was asked in. `orfeo help [--lang en]` prints every
phrase. `orfeo history` lists heard text, handling layer, confidence and action; every
`orfeo run` is recorded (D-041).

### Browser control

Two levels, for both Gecko browsers (Firefox, Zen) and Chromium ones (Chrome, Chromium,
Brave, Vivaldi):

* **Level 1: key presses, no extension (built, D-089).** Tab and page actions are the
  browser's own shortcuts, sent to the browser's window through Hyprland
  (`hl.dsp.send_key_state`, as for dictation into remote desktops, D-054), so the
  browser does not have to be focused. Intents: `tab_next`/`tab_prev`, `tab_go` (1–8,
  an ordinal, or the last), `tab_close` 🟡 (undo: `tab_reopen`), `tab_reopen`,
  `tab_new`, `page_reload`, `page_back`/`page_forward`. The keys differ by engine
  (going to tab N is Alt+N in Firefox/Zen on Linux, Ctrl+N in Chromium) and can be
  remapped (Zen), so a `[browsers]` table in config.toml maps a window class (`zen`,
  `firefox`, `google-chrome`, …) to an engine and optional key overrides, over built-in
  defaults for the common browsers. The keys are fixed per intent, so no slot value
  reaches Hyprland. With several browsers open, the focused one wins, else the most
  recently focused; with none, the intent fails ("no browser window is open").
* **Level 2: a companion extension, for tabs by name (planned).** "Ve a la pestaña de YouTube",
  "cierra la pestaña de Gmail" need the list of open tabs, which keys can't give. One
  WebExtension source (`contrib/browser-extension/`, the `tabs` API through the
  `browser.*`/`chrome.*` namespaces) built into two packages: a Firefox/Zen add-on
  (MV3 or MV2 background page, `browser_specific_settings` id) and a Chromium
  extension (MV3 service worker). Both talk to one native messaging host (a small
  stdlib Python program shipped with Orfeo) that relays to the daemon's socket; it is
  registered by two host manifests (`~/.mozilla/native-messaging-hosts/` with
  `allowed_extensions`, and Chromium's `NativeMessagingHosts/` with
  `allowed_origins`). The extension sends the tab list (title, URL host, window, id)
  when it changes and carries out `activate`/`close`/`move` by tab id; the daemon
  exposes the titles as a dynamic slot source `tabs`. Open questions: tab titles and
  URLs are a new data kind (`max_trust.tabs`, default `local`) once the slot LLM may see
  them; a Chromium service worker sleeps, so the host keeps the port open and the
  extension reconnects; signing for Firefox release builds (unlisted AMO signing, or
  Zen/Developer Edition with signing off); per-profile extension install. Rejected:
  remote debugging / Marionette (needs launch flags and exposes the whole browser on a
  port) and brotab (a third-party mediator and dependency for what one small host does).

### Controls on screen (G0, G1, G1b and F1 built, D-220, D-221, D-223, D-225, D-226)

The long tail no manifest reaches, as a last resort behind the catalog: a control in
the focused window found by its name in the AT-SPI accessibility tree (the window's
app by its `pid`, read through PyGObject's `Atspi`, bounded to 6000 nodes and 2 s,
keeping only what is showing, D-222, D-224), matched against the spoken target by a
pure function, never by a model. One match acts, several are a numbered list (D-201), none says so.

* **G0, pointing (built, D-221):** `point_at` 🟢 ("señala Exportar", "¿dónde está el
  botón Guardar?", "where is the export button"): a `pointed` event with the boxes, a
  ring the DMS plugin draws on a click-through overlay for 4 s, the label and where it
  is in the OSD. Nothing pressed. A bare "¿dónde está …?" stays the models' question:
  the templates take only a phrase that points at the screen (a role word, "en la
  pantalla", "señala").
* **G1, pressing by name (built, D-223):** `press_control` 🟡 ("pulsa Exportar", "haz
  clic en Guardar", "marca la casilla de recordar", "click Export"): the element's own
  first action through AT-SPI's `Action` interface, run by the executor through
  `ControlPresser`, no pointer and no new program; an element without one, or
  disabled, is refused in words. Held as 🔴 when the label or description hits the
  domain's lexicon (enviar / send, borrar / delete, pagar / pay, comprar / buy,
  confirmar, publicar, instalar, descartar, …) or it sits in an alert; always
  confirmed from the wake word. Once confirmed, the control the question named is
  pressed only if it is still there, by name and role. Several by that name are
  pointed at and none pressed. Not offered to `act`.
* **G1b, a place in a list (built, D-225):** "haz clic en el primer correo", "abre el
  último", "pulsa el número 3", "open the first email": the nth of the longest list on
  screen (table rows, tree items, list items), top to bottom, read by a pure parser, no
  model; a control named exactly so wins. A row, or an item picked by its place, is
  said and kept by its place ("Pulsé el 2 de 30."), never by its text, which is
  content, and its text never holds the press.
* **Forms (F1, F1b and F2a built, D-226):** a field filled by voice, user-led or in one sentence.
  *F1*: `fill_field` 🟡 ("en el asunto pon prueba", "escribe hola en el mensaje",
  "añade nos vemos al mensaje", "put test in the subject"), no model: the field found
  by name among the fields (`entry`, `text`, an editable `combo box`, a `password`),
  its text set through its own `EditableText` and read back, else, where its toolkit
  takes none that way, focused (GTK 4 grabs no focus over AT-SPI, but takes text) and
  typed through the typing port, its text selected or the caret at its end; a field
  that took the text is given 0.5 s to show it (Zen shows it late), never typed into
  again. A name that fits several fields fills nothing and numbers them; "uno" / "dos"
  next fills that one with the value said. A field a web form shows folded into its
  label (Gmail's "Destinatarios" once left) is pressed open, then filled; "para" /
  "to" name the recipients, and an address said aloud ("ana arroba gmail punto com")
  is typed as one. Its text
  before is kept in memory for "deshaz"; a password field is never filled. The value
  is content: private, the history keeps "filled text 'Asunto'". `field_next` /
  `field_previous` 🟢 ("siguiente campo", "el campo de abajo"): Tab or Shift+Tab in the
  focused window through Hyprland. *F1b (built)*: the form of the app last filled or
  pressed in *held* (its process and the names of the fields filled) until a press that
  sends, another app, or 5 minutes; while held, after the templates and before the slot
  LLM, the fields are read again and a field named first takes the rest as its value
  ("asunto prueba", "Mensaje: llego tarde."), "¿qué he puesto?" (`form_filled` 🟢) names
  the fields filled, and "envíalo" / "envía el correo" (`form_submit` 🟡) finds its
  "Enviar" and always holds it for "confirmo", the question naming the fields filled.
  *F2a (built)*: what the templates miss is routed knowing the window. The focused
  window is read once; if it has fields, the slot LLM's first question ends with its
  title and their names (fifteen at most), so "para ana arroba gmail punto com" or
  "asunto reunión del lunes" is `fill_field` on that window's field, and any other
  command its own intent; `fill_field`'s field is then an enum of those names. Only a
  slot chain within `max_trust.screenshot` is told the window; past it, nothing of the
  screen is sent and routing is as before. *F2b*: `fill_form` 🟡, offered
  only while a form is held and the slot layer is within `max_trust.screenshot`: one
  sentence ("a Ana, asunto prueba, dile que llego tarde") mapped onto the form's
  fields by the slot LLM over a schema built from them, the values written by the
  model, typed field by field, shown on the form card and undone together.
* **Privacy:** the tree counts as a screenshot (`max_trust.screenshot`); in G0 and G1
  it reaches no model, and the history keeps the target as said, never the tree.
* **Still to measure:** extents on Wayland (window coordinates plus Hyprland's `at`,
  shifted by client-side decorations) per toolkit; which apps expose a tree (Qt reads
  `org.a11y.Status`; Chromium and Electron need `--force-renderer-accessibility`).
  A GTK 4 check box has no action to run (D-221), so it waits for G2's pointer.
* **G2, a plan presses what it read (built, D-249)**, through the tree alone.
* **Later (G2 without a tree, G3):** a GUI-grounding model under
  `[layers.gui]` for windows with no tree, the pointer through `ydotool` (needs
  approval), a step budget, stop on Esc twice or a real pointer move; then frames sent
  only on change. Compared with OpenAI's Skydive in D-220.

### Voice sessions with Claude Code

A conversation with a coding agent by voice, for work that takes several turns and acts
on the machine: "revisa los logs del sistema y busca errores", then "planea cómo
arreglar el segundo", then "arréglalo". It is not a plugin: a plugin handler is one
process per utterance with a 30 s ceiling (D-119), and an agent turn can take minutes.
Nor is it Demeteo's: Demeteo runs coding workflows in worktrees, and a fix to the
system has no worktree to merge.

* **Session mode.** "Abre una sesión con Claude" / "open a session with Claude" starts
  one; while it lasts, every press of the command key goes to the session as its next
  turn, as latched dictation takes every press. The wake word neither opens a session
  nor speaks into one in the first version. "Termina la sesión con Claude" / "end the Claude session"
  leaves it, as does "termina la conversación" / "end the conversation", Claude named
  or not (a bare "termina la sesión" is `logout`'s, and inside a session it is a
  turn); the session keeps running and can be resumed. "Cancela" interrupts a turn.
  A button of the popout or the answer panel is never a turn (D-148): its phrase is
  marked as a button's and acts as it would with no session open. It answers no open
  question either: a tool call held for «confirmo» keeps waiting (D-149).
  Claude never ends the chat itself: its `EndConversation` tool cannot be denied, so
  the appended system prompt tells it that ending is Orfeo's and which phrase to say.
* **Host: herdr.** The session is an interactive Claude Code in a herdr pane (herdr
  0.9.5, Apache 2.0, a terminal runtime for coding agents), so it can be watched and
  taken over by keyboard (`herdr agent attach`). Orfeo sends a turn with `herdr agent
  prompt <name> <text> --wait` (argv, the text one element; herdr refuses to type into
  a dialog) and starts one with `herdr workspace create --cwd <dir> --env
  ORFEO_SESSION=1`, then `herdr agent start <name> --kind claude --pane <id> --
  --settings <file> --session-id <uuid> --permission-mode default`. The daemon calls
  herdr itself, each call a short argv subprocess, and sends a turn without `--wait`:
  the answer comes back through the Stop hook, so the daemon never waits on a turn and
  needs no companion service.
* **Answers by hook, never by the screen.** Claude Code's Stop hook gives the turn's
  last assistant message, the session id and the transcript path: the OSD speaks a
  short form, the agent layer's summary (local; its first sentence if the agent layer
  is off or fails), and the DMS answer panel shows it whole, as `ask_detail` does.
  The short form is written and said in the language of the turn it answers, which
  code tells from the turn's words (`spoken_language`: Spanish letters and words
  against English ones), the session's language kept when they decide nothing; a
  session the slot LLM opened starts in the language of its words too, not the one
  the model named.
* **Claude Code decides what asks; Orfeo asks it aloud.** The session runs in Claude
  Code's `default` permission mode (`--permission-mode default`, whatever the user's
  own settings say), so its own check runs reads without asking and stops at
  anything else. Where it would show its permission dialog, a `PermissionRequest`
  hook sends the exact tool input to the daemon instead, which says and shows it
  ("Claude pide permiso para usar Bash. ¿Confirmas?") and waits for "confirmo", as a
  `red` intent does; "no" denies at once, and silence past the confirmation window
  denies. The hook always decides, `allow` or `deny`, so no dialog is left to answer
  by keys. Orfeo parses no commands of its own (D-137): Claude Code's prefix rules
  decide, the user's and the project's as when typing, plus the session settings
  file's allow rules for system reads (`journalctl *`, `systemctl status *`, …) in
  forms no later word can turn into a write.
* **Scoped, never global.** The hooks live in a settings file Orfeo passes
  to its own session (`--settings`), and the hook scripts exit at once without
  `ORFEO_SESSION=1`, which herdr sets on the session's workspace. The user's own Claude
  Code sessions, and `~/.claude/settings.json`, are untouched. herdr's own Claude
  integration (`herdr integration install claude`) edits that global file, so Orfeo
  does not install it.
* **Where it starts.** In `[session] directory`, the home by default, or in a project
  said by name ("… sesión de Claude en el proyecto Demeteo", "… session with Claude in
  the Demeteo project"), each with the ways Parakeet writes it (D-137). A project's
  directory must already be trusted by Claude Code, or it asks once:

  ```toml
  [session]
  directory = "~"            # where a session without a project starts (default: home)
  herdr = "~/.local/share/mise/installs/herdr/0.9.5/herdr"   # default "herdr" on PATH

  [session.projects]
  demeteo = { path = "~/Projects/demeteo", say = ["demeteo", "dimitrio", "demetrio"] }
  orfeo = "~/Projects/orfeo"   # a bare path: said as its name
  ```
* **The session on screen (D-138).** "Muestra la sesión con Claude" / "show the Claude
  session" opens a terminal attached to the session's pane (`herdr agent attach
  <name>`), or focuses the one open; "oculta la sesión" / "hide the session" (or "cierra
  la ventana de la sesión") closes it. Closing only detaches: the session goes on by
  voice. Keys typed there reach Claude Code, as at any terminal, and its tool calls
  still ask Orfeo. Ending, opening or resuming a session closes a window left open;
  with `show_window = true` the joined session opens in a new one. Hyprland finds the
  window by the class the terminal gives it, for focus, close and window rules:

  ```toml
  [session]
  terminal = ["kitty", "-o", "confirm_os_window_close=0", "--class", "orfeo-session", "-e"]
  window_class = "orfeo-session"   # as `terminal` sets it
  show_window = false              # true: show every session opened or resumed
  ```
* **Auto mode (D-167).** "Activa el modo auto" / "enable auto mode" runs the session's
  Claude Code in its `auto` permission mode, where its own classifier runs most tool
  calls unasked; those it still asks about reach "confirmo" as before. Red: it is said
  back and waits for "confirmo". "Desactiva el modo auto" / "back to default mode"
  (green) returns to `default`. Either restarts the agent between turns: `/exit`, then
  `herdr agent start` in the same pane with `--resume` and the new mode, the
  conversation kept. The index keeps the mode, so a resume or a gone agent started
  again by the next turn runs in it.
* **Claude's questions (D-168).** When Claude asks with options (its AskUserQuestion
  tool), Orfeo says the question and each option after its number ("Claude pregunta:
  ¿…? Uno: … Dos: …"), and the OSD card shows them numbered. "Uno" … "cuatro" (or "la
  segunda", "option three") picks; several questions are asked one at a time, each with
  its own 20 s, and Claude gets every answer at once. Anything else, "confirmo"
  included, picks none: the question is denied and Claude is told what was said, which
  it may take as the answer.
* **Session index.** A small SQLite table in Orfeo's state directory: session id, a
  spoken title, the directory, created and last used, a one-line summary, the mode. "Retoma la
  sesión de los logs" finds it by title; the conversation itself stays in Claude Code's
  transcript (`~/.claude/projects/…/<id>.jsonl`), resumed with `--resume <id>`.
* **Privacy.** The transcript of each turn and whatever the agent reads (logs, files)
  go to Anthropic: a `cloud` flow. A data kind of its own (`max_trust.session`, default
  `local`) refuses the mode until raised, as D-127 and D-134 reason: allowing it allows
  nothing else. The OSD badges every answer `cloud`. Credentials: the user's Claude
  Code login; `ANTHROPIC_API_KEY` is kept from the session's environment, since it
  would win over the login and bill the API.
* **Measured (spike, 2026-11-24, no Orfeo code).** Claude Code 2.1.331 in a herdr pane
  with a session-scoped settings file and two hook scripts standing in for the daemon:
  a read-only request answered through `Read` (an unanswered `cat` was denied when its
  wait ran out); `uname -r` reached the stand-in 2 s after the prompt, herdr reported
  `working` while it waited, and the turn ended 7 s after the prompt with the right
  kernel; `touch created.txt`, denied, never ran and was not retried; a later turn
  recalled an earlier answer from the same session id; the Stop hook gave the clean
  final message every time. A new directory asks once whether to trust it, so a session
  starts in one already trusted.
* **Approved (2026-11-24):** the cloud flow behind `max_trust.session`; `herdr` called
  by the daemon, with no companion; the command key only; the agent layer's summary as
  the spoken form (the mode needs `max_trust.session = "cloud"`, so any agent provider
  is within it). Open: the confirmation window's length; herdr-core versus herdr TUI
  if the two diverge. The read-only rules are a first list, to grow from use.
* **Build order.** (1) Built: the `session` data kind; `ToolRequest` and the
  read-only classification. (2) Built: `Session.conversing` and the held tool call
  (`Session.approving`), which "confirmo" / "no" / the timeout answer; the
  `AgentHost` and `ConversationIndex` ports; `Conversations`; the `session_open`,
  `session_end`, `session_resume` meta intents, and `cancel` interrupting a turn;
  `HerdrHost` and a SQLite index. (3) Built: the hooks as `orfeo hook permission-request` /
  `orfeo hook stop` asking the daemon over its socket, the session settings file in
  the state directory, a herdr server, and the wiring in `bootstrap`. (4) UI: the
  `cloud` badge, a session indicator, the exact command in the confirmation. (5) The
  spike's three cases by hand through the daemon.

### Several voice sessions at once

herdr's common use is several agents running side by side: one in Orfeo, one in
Demeteo. Orfeo talks to up to four at once, one of them focused (D-169 to D-172):

* **One per project, named by it.** A project has at most one session, and the
  project's name (with its `say` forms) is the session's spoken name; "abre una sesión
  con Claude en Demeteo" when one runs there focuses it instead, saying the answer it
  left unheard. A session without a project keeps a spoken title ("sesión de los logs");
  one opened in a project without a title is titled by the project.
* **Focused, and addressed by name (D-170).** Every press of the command key goes to the
  focused session. A turn that starts with another running session's name ("Demeteo,
  corre los tests") goes to that one alone and the focus stays; the name alone
  ("Demeteo") moves the focus. Only `[session.projects]` names and their `say` forms
  count, at the start of the turn, the longest that fits. A wake phrase never names a
  session, so a project called orfeo is said by a `say` of its own:

  ```toml
  [session.projects]
  orfeo = { path = "~/Projects/orfeo", say = ["proyecto orfeo"] }
  ```
* **The desktop still answers in session mode (D-170).** A turn is matched against the
  templates first; a strict template match runs as a desktop command: green or yellow,
  no free-text slot, not `confirm`, `choose_option` or `ask_more`, and nothing said of
  the agent's own work: `repeat`, `misroute`, `undo`, or a bare "continúa" / "reanuda" /
  "resume" (D-173). The rest, red matches included, is a turn; the slot LLM is never
  asked. Orfeo's own session phrases are always Orfeo's. This replaces D-137's "every
  press is a turn".
* **A background session asks at once (D-169, D-171).** Its `PermissionRequest` is held,
  not denied: Orfeo says "Demeteo pide permiso para usar Bash" and "confirmo" answers
  it, the focus unmoved. Requests from several sessions queue: one is asked at a time,
  and its own window starts when it is asked. Leaving session mode keeps them asked.
  `Session.approvals` is that queue. A hook waits 90 s, a window per running session;
  one that gives up first has had its deny applied, so its call is dropped (D-173).
* **A background answer is heard, not said.** The `notice` earcon and a toast ("🦉
  Demeteo terminó: …", the agent layer's one line), or the OSD card when the DMS plugin
  is connected; the answer is kept unheard per session and said on "¿qué dijo
  Demeteo?" or on switching to it.
* **Ending.** "Cierra la sesión de Demeteo" stops that agent (`/exit`); it stays in the
  index and resumes. "Termina la sesión" without a name leaves session mode, every
  agent still running. At most 4 run at once: a fifth fails and names the session idle
  longest to close first.
* **Listing.** "¿Qué sesiones hay?" says each running session's name and state
  (working, idle, waiting for "confirmo", or with an unheard answer), the focused one
  marked. Each project gets a pet emoji from a fixed set by a stable hash of its name
  (FNV-1a), overridable (`demeteo = { path = "…", icon = "🦉" }`); toasts, the OSD card
  and the bar show it, and it is never said.
* **On screen (D-172).** The DMS plugin reads the `sessions` event and `status`:
  * Beside the bar's icon, a pet badge per running session: a slow bob while it works,
    a pulsing ring while its call waits for "confirmo", a dot while its answer is
    unheard, and a line under the focused one. Hovering shows its name and state. A
    click focuses it (`session_focus`). A right click offers to switch to it, show it,
    turn auto mode on or off, or close it (`session_close`). Showing and the mode
    switch act on the focused session, so the badge's session is focused first and
    the phrase goes out as a button's (D-148).
  * In the popout, a chip per running session with its pet, name, state and an auto
    mode mark; the focused one is filled, and a click focuses another.
  * The OSD card carries the session's pet. A held tool call gets a card with its
    countdown and the words that answer it, «confirmo» / «no» or the option numbers. A
    turn sent, a call allowed or denied, and a background answer each get a short
    card. A background answer never opens the answer panel, and it does not replace a
    question on screen.
* **Wake word (D-171).** Turns stay on the command key: a wake-word utterance is heard
  as if no session were open. A background request said aloud opens the follow-up
  window, where a bare "confirmo" answers it.

### The desktop app (planned, D-210)

Orfeo's own window, so that neither its settings nor its control need DMS. A GTK4 /
libadwaita app, `orfeo app`, for Hyprland; the DMS plugin stays and keeps working, and
both are clients of the same socket.

**One rule.** The app is a client of the daemon, never a second owner: it reads and
changes everything through the socket, and the daemon validates, writes and reloads.
No file is written by the app, no secret is read back by it, and no check (privacy,
risk, a manifest) is made in it; it shows the daemon's verdict.

**Sections.** A sidebar of modules, each a page over socket requests, so a later one is
a new module and nothing else:

* *Inicio*: the `status` tiles (microphone, wake word, models loaded, voice, profile),
  today's to-dos, the history with «repetir» (`repeat`, D-146), a session waiting.
* *Chat*: below.
* *Bandeja*: below.
* *Tareas* and *Recordatorios*: the to-dos (D-200, D-208) grouped as a listing is
  (overdue, today, this week, undated), numbered as they are said ("la tres hecha"),
  a detail pane with the offers of the focus item (D-194), and the panel's typed add
  (`todo_add`, D-201) with a date at its end (D-205); timers and reminders from
  `timers.json`.
* *Notas*, *Correo*: later, over the same item model (D-182): a page that lists items
  of a kind with their offers needs no code of its own.
* *Configuración*: models per profile, providers, plugins, privacy (read-only at
  first), voice and audio.

**Settings, by profile.** Each page has a profile switcher (`default` and every
`[profiles.*]`); a value shows where it comes from: `config.toml`, a `conf.d/`
fragment, the app, or inherited from the base. *Models*: per layer (slot, agent, text,
vision, reader) the provider, the model (listed by the provider: Ollama's `/api/tags`,
an OpenAI-compatible `/models`, Anthropic's `/v1/models`), the fallback chain, the
timeout and `enabled`. *Providers*: created in the app (kind, base URL, trust, key);
"probar" lists its models and says in which layers the policy lets it serve. *Plugins*:
`[plugins] enabled`, each plugin's `[plugins.config.<name>]` table as a form from the
keys its `plugin.toml` declares, a declared secret as a keyring field, where it sends
(`[network] reaches`) and whether the policy allows it, its phrases, an MCP sign-in.

**Where a change goes.** The hand-written `config.toml` is never rewritten: the daemon
writes the app's changes to `conf.d/90-ui.toml`, a fragment it owns whole (a header
says so), merged last by the lexical order D-113 already applies, written atomically
(a temporary file renamed over it), then reloaded as any edit is. A key in it overrides
the user's; a key cannot be removed, only given another value (`fallback = []`), as
for any fragment. «Validar y aplicar» validates the candidate merge first; a config
the policy refuses is never written, and the problems are shown as `orfeo config
check` names them. A key is stored in the keyring by the daemon (`secret-tool store`),
and the fragment keeps only its `secret:` reference; the key is never logged, echoed,
or sent back.

**Built (D-211)**: the settings requests of A0, `config_get`, `config_check`,
`config_set`, `provider_models` and `secret_store` (in the IPC table), and
`conf.d/90-ui.toml`: what the app may write is a domain policy (`settings_edit`), an
edit is `set` / `clear` operations, the TOML is written by Orfeo's own emitter, and a
`clear` takes a key out of the app's fragment, so the value below it is in force
again. `todo_*`, `match` and `inbox` are not built yet.

**Built (D-213)**: phase A1, the shell. `orfeo app` (PyGObject from the `app` extra,
imported only by this command; `contrib/app/dev.orfeo.App.desktop`) opens a window
whose sidebar lists every section of the mockup; *Modelos*, *Proveedores* and
*Plugins* work, the rest say "llega en una próxima fase". Its foot shows whether
orfeod answers and switches the profile (`profile`). *Modelos*: one card per layer,
per profile, each value with its source (config.toml, a `conf.d/` file, the app,
inherited from the base, Orfeo's default), a reset where the app holds it, the
provider's models listed (`provider_models`, kept per provider until «Actualizar»).
Changes are pending in a footer until «Validar y aplicar», which runs `config_check`
then `config_set`; the daemon's problems are shown word for word under their field
when their path names one, else in a banner. *Proveedores*: the providers with where
each is used; a new one is tried with `provider_models` on a `candidate` and a
`config_check` per layer (where the policy lets it serve), its typed key taken out of
the field into `secret_store`, only the reference used after. *Plugins*: the
`plugins` request; enabling is an edit of `plugins.enabled`; a plugin's settings as
a form, a declared secret shown as its reference only, to set in config.toml. The
app subscribes with `ui:false`, so the daemon's toasts are not silenced.

**Built (D-214)**: phase A2. The window opens on *Inicio*: a greeting with the date,
«Hablar» held as the push-to-talk key (`ptt_down` / `ptt_up`), tiles from `status`
(microphone, wake word and who paused it, the layers in force and their models, voice),
a card when `inbox` holds something that opens *Bandeja*, «Para hoy» (the overdue and
today's to-dos, each with a checkbox) and «Lo que has dicho» with «Repetir» (`repeat`).
*Tareas*: Pendientes / Recurrentes over one listing from `todos`, in the daemon's
sections and numbers; «Añade una tarea…» (`todo_add`, a date at its end) with
«Deshacer» for its minute; a pane for the picked to-do (due, repeats, from a mail, the
language it rings in) whose «Hecho», «Mañana», «Abrir correo» send the daemon's `take`
as a button naming the listing, «Cambiar fecha» its `pick` then the words typed, and
"Por voz: «la tres hecha» · «la tres para mañana»". *Hechas* is not built: no request
lists done to-dos. *Recordatorios*: `timers`, counting down, «Cancelar» on the newest
and «Cancelar todos» as `timer_cancel`'s phrases. The listing `todos` keeps is for
buttons only, and never replaces one the voice still has open.

**New requests.** `config_get` (the merged settings per profile, each value with its
source file; secrets as their references), `config_check` (a candidate fragment merged
and validated, nothing written), `config_set` (validated, written to `90-ui.toml`,
reloaded; the `reload` answer), `provider_models` (a provider's models, read with its
own key, timed out), `secret_store` (a key into the keyring under a reference the
daemon picks; never in the history or the log), `todo_*` for the to-dos page, `match`
(a dry run: intent, risk, label and argv from the templates only, nothing run) for the
quick bar, and `inbox` (below).

**Chat.** The same conversation as the voice, not a second assistant: a typed line is a
`transcript` with `"typed": true`, routed and risk-checked as words are (templates,
slot LLM, agent), recorded in the history as typed; a voice turn shows in the thread
as heard. An action is a card with «deshacer» when `undo` is set; a listing is
clickable and numbered; an answer shows who answered, its trust and its sources; a red
question is a card in the thread. Attachments are the data kinds that exist:
*captura* (`ask_screen`, `max_trust.screenshot`), *selección* (`ask_selection`,
`max_trust.clipboard`); each says, before it is sent, how far it will go. A file is a
new data kind and waits for its own decision. A side panel lists what left this
conversation: each datum, the model or plugin it reached and its trust, never the
text of a dictation. The thread keeps what the history keeps; answers are not stored.

**Quick bar.** Super+Space opens a layer-shell window (gtk4-layer-shell) over the
desktop; what is typed is previewed by `match` as the user types (templates only, so no
model is asked per key), with its risk; Enter routes it fully as a typed `transcript`;
Ctrl+Enter takes it to the chat; Tab completes from the cheat sheet; the recent ones
come from the history.

**Bandeja.** Everything held for the user, from every source, in one list: the red
question in force, a voice session's tool calls waiting for "confirmo" (D-171) and its
questions with options, an MCP sign-in needed (D-204), a spend tool held. Each says
what will run (the exact argv or tool call) and why it is held. `inbox` lists them,
each with an id; `confirm` and `cancel` take an optional `id`; without one, as said
aloud, they answer the first. Decided ones stay listed for the day.

**Confirming by click** (D-210, amending D-019). A red action may be confirmed by a
click on «Confirmo» in the app's window (the chat, the bandeja) or a DMS panel, never
from a notification's action: the button is enabled 0.5 s after the card appears, so a
double click that opened it cannot confirm it, and the argv is always beside it. A
click is recorded as "confirmo" is (`via: "click"`), so "otra vez" and the history
treat both alike, and the 5 s window, the expiry and the wake word's rule are
unchanged: a wake-word utterance still reaches a red intent only through a
confirmation.

**Built (D-212):** the typed `transcript` (`"typed":true`), `match` (templates only,
no handler asked), `inbox` and its event, `confirm` / `cancel` naming an item by
`"held"` (not `id`, which every request already has, D-046), and the click rule
(`"click":true`, 0.5 s, recorded `via: "click"`). Not yet: picking a choice's or a
question's option by click, decided items kept for the day.

**Built (D-216):** phase A4, the bandeja. `confirm` with `held`, `click` and `"option":
N` (1-based) answers a choice or the agent's question asked as the number said would:
heard as `choose_option`, the pick labelled (D-019) and recorded `via: "click"`, held to
the same 0.5 s; an option the item does not have, an item without options, and a
question still queued are refused, the item still held. The daemon keeps today's
decided items in memory only (no file; what each card showed, never what ran after or
what the agent was answered): `inbox` and its event carry them as `decided`, newest
first, at most 100. The `inbox` event now reaches every subscriber, so the app keeps
`ui:false`. The page: tabs by source, a card per item (its source and session, a risk
chip, the time left or "en cola", the exact `detail` in monospace, why it waits), the
buttons «Confirmo»/«No», «Permitir»/«Denegar», one per option, or the sign-in command
to copy; a button wakes 0.5 s after its card appears, and the daemon's own rule still
decides ("too soon" keeps the card). «Decididas hoy · N» folds below; the sidebar
counts what is held.

**Built (D-215)**: phase A3, the chat and the quick bar, over the socket only and with
no new request. *Chat*: one thread "Hoy", today's history first (the line, what ran,
"La respuesta no se guarda" for an answer, which the history never keeps), then every
turn as its events come, said ("Por voz · hh:mm"), typed ("Escrito · hh:mm"), a
button's phrase or a click's confirmation; a typed line shows at once and its `heard`
takes it. Cards: an action with «Deshacer» while `undo` is set (sending `undo`'s first
phrase as a button's `transcript`, as the DMS card does), an answer naming who
answered (the layer of its intent, its model when the trust reached is that model's
provider's, or the plugin) with its trust and its sources as buttons that send
`open_link`'s phrase (D-141), a listing numbered and clickable (each row its `pick`,
with the listing's id), a plan's steps, and a red question with its argv, «Confirmo»
(`confirm` with the `held` id `inbox` gave it and `click`; "too soon" stays on the
card) and «No» (`cancel` by `held`), and its countdown. *Captura* and *Selección*
route a typed question as the cheat sheet's phrase of `ask_screen` / `ask_selection`
with the question in its `<question>` slot, checked first with `match` to reach that
intent (else nothing is sent); with no question, the intent's plain phrase.
`ask_selection` gained the template that takes one ("sobre lo seleccionado, …" /
"about the selection, …"). Before it is sent, each says how far it goes: the layer's
provider, model and trust in the profile in force, and `max_trust` for that data. The
side panel lists, turn by turn, each layer (`thinking`, the slot LLM's `layer`), look,
search, plugin or voice session that saw it, with its trust, and how many stayed in
the templates; no words of any turn, so never a dictation's. *Quick bar*: `orfeo app
--bar` or the app's `bar` action (`gapplication action dev.orfeo.App bar`) opens it in
the one running instance; an undecorated window titled "Orfeo Bar", 700 px wide,
which `contrib/hyprland/` floats, centres, pins and dims around (no layer-shell, which
is not approved), with a Super+Space bind left commented out. Typing asks `match`
once the typing pauses for 150 ms and shows the reading's risk (verde / amarilla /
roja · pide confirmo), label and argv, or that no template knows it; Enter (or
«Preguntar a Orfeo») sends it as a typed `transcript` and shows its turn's cards in
place, the red question's buttons included; Ctrl+Enter («Abrir en el chat») puts the
line in the chat's field, unsent; Tab goes round the cheat sheet's phrases that go on
from what is typed, each cut before its slot; empty, it lists the recent lines of the
history; Esc closes it. The app subscribes with `ui:true` only while the chat page or
the bar is on screen, and with `ui:false` otherwise (`EventStream.want_ui`).

**Built (D-217)**: the close of the four phases. In the chat and the quick bar a
choice is a card with a button per option, each `confirm` with `held`, `click` and its
`option`, and «No» `cancel` by `held` with `click`; the daemon's refusal ("too soon", an
item gone) stays on the card in the bandeja's words. Every button there that confirms,
«Confirmo» included, wakes 0.5 s after its card shows, as the bandeja's do. The risk
colours, the sidebar's badge and the trust badges are styles the shell and the quick bar
share, whichever opens first.

**Built (D-218)**: the app's look, phase R1. One stylesheet, `ui/style.py`, whose
every colour is one of libadwaita's named colours mixed (so a matugen theme from the
wallpaper, stock Adwaita dark and light all hold, each text pair at least 4.5:1), with
tokens for spacing, radii, type, surfaces and states, and the shared components. The
shell is Arc's (an inset sidebar of rounded pills, the content a raised rounded panel);
*Inicio* a dashboard (greeting, «Hablar», the bandeja as a banner, four tiles with state
dots, "Para hoy" and "Lo que has dicho" side by side); the chat right-aligned tonal
bubbles for the user and compact cards for Orfeo, with a pill composer that holds to
talk; the quick bar a command palette with keycaps. **Built (D-219)**, phase R2: every
other page from the same builders (page, card, rows, segmented control, pill composer,
empty state, two columns that stack when narrow): *Tareas* as cards per section with
chips and the picked to-do's card beside them, *Recordatorios* as rows with live
countdowns, the *Bandeja*'s cards with their risk and argv and today's decisions as a
quiet list, *Modelos* a card per layer with where each value comes from as a chip,
*Proveedores* and *Plugins* as cards with trust badges beside a form or the picked
plugin.

**Phases.** *A0*: the requests above, with tests, and `90-ui.toml`; no UI. *A1*: the
app shell and *Configuración* (models per profile, providers, plugins). *A2*: *Inicio*,
*Tareas*, *Recordatorios*. *A3*: the chat and the quick bar. *A4*: the bandeja and the
click confirmation. *Later*: the OSD drawn by the app on layer-shell, so DMS becomes
optional; *Notas*, *Correo*; pages a plugin declares in its manifest as data (lists of
its kinds and their offers), never code run in the app.

**Gated** (AGENTS.md §6). PyGObject and gtk4-layer-shell as dependencies (and the
GTK4 / libadwaita system packages); writing to the keyring; the file attachment;
editing `[privacy]` from the app. The app lives under `entrypoints/` and reaches the
daemon only through the IPC client adapter; GTK's `Any` (PyGObject has partial stubs)
is fenced at that edge with named `pyright: ignore`s.

## Process architecture

Python 3.14 daemon (asyncio; mise + uv, D-028), clean architecture layers in
[architecture.md](architecture.md). Heavy compute lives in onnxruntime and llama-server, so the
interpreter is not the bottleneck.

```
systemd --user
├─ orfeod (Python)              always on
│   ├─ audio thread: PipeWire capture → ring buffer (0.3 s pre-roll)
│   ├─ wake word + VAD (CPU, in-process)
│   ├─ STT Parakeet (GPU, in-process, onnxruntime-gpu)
│   ├─ router: Hassil → decision → slot LLM → agent LLM
│   ├─ executors (allowlisted tools)
│   ├─ model supervisor (profiles, VRAM, prewarm)
│   └─ IPC server: $XDG_RUNTIME_DIR/orfeo/orfeo.sock
├─ orfeo-llm@agent.service      llama-server
├─ orfeo-llm@slot.service       llama-server
├─ orfeo-llm@vision.service     llama-server + mmproj, while the vision layer is on
└─ orfeo-decision.service       Ollaya
```

* Model servers are **systemd template units** (built, D-120): journal logs, restart
  policy, cgroup limits, crash isolation. `contrib/systemd/orfeo-llm@.service` runs
  llama-server on 127.0.0.1 with the instance's settings from
  `~/.config/orfeo/llm/<instance>.env` (`LLAMA_ARG_MODEL`, `LLAMA_ARG_PORT`,
  `LLAMA_ARG_N_GPU_LAYERS`, `LLAMA_ARG_MMPROJ` for vision), a file the user writes and
  Orfeo never does; `mise run llm-unit-install` installs the template. A local
  `openai` provider names its instance (`unit = "agent"`), and the supervisor, at
  start and on a switch, stops the units the profile no longer uses, then starts those
  it does (`systemctl --user stop|start orfeo-llm@<unit>`, argv, no D-Bus library) and
  waits, up to 90 s, for each one's `/health` before the layers warm. The supervisor
  also manages a local Ollama's loaded models over its API (D-112).
* Pre-roll: capture is always on (wake word), so a PTT press includes the last ~300 ms and
  key latency never clips the first syllable.

### IPC

Unix socket `$XDG_RUNTIME_DIR/orfeo/orfeo.sock` (0600, in a 0700 directory),
newline-delimited JSON, one request per line (≤ 64 KiB), one response line per request;
an optional `id` is echoed back (D-046). Built:

| Request | Response |
|---|---|
| `{"cmd":"transcript","text":"…"}` | `{"ok":true,"outcome":"ran\|handled\|refused\|failed\|no_match\|pending\|cancelled","intent":…,"argv":[…],"detail":…,"via":…}`; `pending` adds `lang` and `seconds_left`, the `help` intent's `handled` adds `lang`. An optional `"button":true` (a bool; default false) marks a button's phrase (D-148): heard, risk-checked and recorded as words are, but an open voice session never takes it as a turn: it is matched as if none were open (the slot LLM after the templates), and the session stays open; it answers no open question, which waits on unless the button asks one of its own (D-149). With it, an optional `"listing":N` names the listing the phrase came from (D-201): its numbers are that listing's while it is the last, its 5 minutes passed or not, and fail ("list N was replaced by a newer one") once another replaced it. An optional `"typed":true` (a bool; default false) marks a line typed in a UI (D-212): heard exactly as words are, its `heard` and outcome events carry `typed: true` and its history entry `via: "typed"`; with `button` it is a bad request |
| `{"cmd":"confirm"}` / `{"cmd":"cancel"}` | the confirmed run's outcome / `{"ok":true,"outcome":"cancelled","intent":…}`; `{"ok":false,"error":"nothing to confirm"}` when idle. With `"held":"<id>"` (D-212), only the item `inbox` listed under that id: Orfeo's held match, or a voice session's tool call, asked or queued (`allowed` / `denied`, as said); `{"ok":false,"error":"nothing held with that id"}` when it is gone, and nothing done; `confirm` refuses a choice and an agent's question (answered by a number) and a sign-in. `confirm` with `"click":true`: refused (`"too soon"`, the item still held) within 0.5 s of the hold, else recorded as «confirmo» said is, `via: "click"`. With `"held"`, `"click":true` and `"option":N` (D-216, 1 to 20; only with both): a choice or the agent's question asked answered by its N-th option, as the number said is (the outcome the word would give, `click: true` on its events); `{"ok":false,"error":…}` and nothing done for `"no such option"`, an item without options (`"it has no options: it is confirmed or cancelled"`), a question still queued (`"a queued question is answered once it is asked"`), a sign-in, or too soon. `cancel` takes `"click":true` too: it only says how the item was decided |
| `{"cmd":"match","text":"…","lang":"es\|en"}` | a dry run of the templates alone (D-212): no model or handler asked, nothing run, recorded or published: `{"ok":true,"outcome":"match","intent":…,"slots":{…},"risk":…,"lang":…,"label":…,"argv":[…]}` (`label` in `lang` when the intent has templates there; `argv` when a declarative command renders), or `{"ok":true,"outcome":"no_match"}` |
| `{"cmd":"inbox"}` | everything held for the user (D-212): `{"ok":true,"items":[…]}`, in the order said aloud answers them, each with `id` (`orfeo:…`, `session:<call>`, `mcp:<plugin>`), `source` (`orfeo`/`session`/`mcp`), `kind` (`confirm`, `look`, `choice`, `tool`, `question`, `sign_in`), `intent` / `tool` / `plugin`, `label` and `ask` in words, `detail` (the exact action or tool call; a sign-in's command), `argv` when one command says it, `risk` (a tool call's `red`; a sign-in's null), `lang`, `seconds_left` while it can run out, `options` for a choice or a question, and for a tool call `session`, `pet`, `background` and `asked`. And `decided` (D-216): today's decided items, newest first, at most 100, in memory only: `id`, `source`, `kind`, `title` (its `label` or `ask`), `detail` as its card showed it, `decision` (`confirmed`, `denied`, `answered`, `expired`, `dropped` when gone unanswered before its time), `via` (`voice`, `typed`, `click`, `request` for a `confirm`/`cancel` without a click; null when none decided it), `answer` (the option picked), `session`, `at`; a sign-in done is not listed |
| `{"cmd":"status"}` | `state` (`idle`/`pending`), `pending` (`intent`, `action`, `lang`, `seconds_left`), `undo`, `catalog`, `uptime`, `audio` (`off`/`loading`/`ready`/`listening`/`failed`), `mode` (the press being held, or `latched`), `audio_error` when failed; a microphone found stopped here or on `ptt_down` is started again, and is `failed` while there is nothing to record from (D-258); `wake_word` (`off`/`loading`/`asleep`/`listening`/`hearing`/`following`/`paused`/`failed`), `wake_error` when failed, `wake_paused_by` (the apps) when paused (D-109), `profile` (D-061), `profile_auto` (the auto-rule's profile, D-117), `timers` (how many are pending, D-085); `source` (`[audio] source`, absent without one) and `source_in_use` (the source the microphone records from, once seen), `voice` and `sounds` (in force), `voice_error` (the voice did not load), `sounds_forced` (`--sounds`/`--no-sounds` pinned them), `scenes` (the names in force), `scene_phrases` (each scene's first phrase), `scene` (the last scene applied while the profile it left stays in force; memory only) (D-142); `sessions`, the running voice sessions as the `sessions` event lists them (D-171); with MCP plugins, `mcp_idle` (each idle mcp intent with why, D-181) and `mcp_sign_in` (each plugin that needs a sign-in, with the command that signs in: `{"demeteo":"orfeo mcp login demeteo"}`, D-204) |
| `{"cmd":"history","limit":N}` | `entries`, newest first, each with `at` (ISO 8601, UTC, to the microsecond), the `layer` that matched it, `repeatable` (whether `repeat` can re-run it: it ran and was not about Orfeo, D-146) and, when its intent is still in the catalog and has a template in its language, `label`, the action in words as events say it (D-140); `via` (`typed` or `click`) on an entry that was not said (D-212) |
| `{"cmd":"repeat","at":"…"}` | heard as `repeat` is, with the entry whose `at` it names in place of the newest (D-146): rebuilt against the current catalog, its risk checked anew (red is held for «confirmo»), recorded as a `repeat` entry under that intent's first phrase in the entry's language, its events published; the answer is the `transcript` response. An `at` no entry has, or one whose entry is not `repeatable` (or shared by two that are), is `{"ok":false,"error":…}`, and nothing is recorded |
| `{"cmd":"reload"}` | re-reads `config.toml` (with `conf.d/`, D-113) and `state.toml`, then manifests and apps: `{"ok":true,"catalog":N,"profile":…}`, with `warnings` (a lost profile, a broken state) and `restart` (keys that wait for a restart) when there are any; or what is in force kept and `problems` listed. An edit of the config files does the same by itself |
| `{"cmd":"profile","name":"gaming"}` | switch profile and remember it: `{"ok":true,"profile":…,"auto":…,"profiles":[…]}` (`auto`: the auto-rule's profile is in force, D-117), `restart` as for `reload`; without `name`, only shows them; an unknown name is an error (D-061) |
| `{"cmd":"subscribe","ui":true}` | `{"ok":true,"subscribed":true}`, then one event per line; `ui` (default false) marks a feedback UI, and while one is connected no toasts are shown (D-055) |
| `{"cmd":"help","lang":"es\|en"}` | `{"ok":true,"lang":…,"intents":[{"id":…,"risk":…,"phrases":[…]}]}`: the cheat sheet, sorted by id, only intents with phrases in that language; `lang` defaults to `es` |
| `{"cmd":"ptt_down","mode":"command\|dictation"}` | `{"ok":true,"audio":"listening","mode":…}`; an error when audio is off, loading or failed, or a press is already held. The second dictation press of a double-tap latches instead (as `latch`); while latched, a dictation press unlatches (`{"ok":true,"latched":false}`) and a command press unlatches, then starts (D-064) |
| `{"cmd":"ptt_up"}` | at once, before transcription: `{"ok":true,"mode":…,"seconds":…}`; a dictation press let go within 0.3 s is a tap, never heard: `{"ok":true,"mode":"dictation","tap":true}`; after a press that latched or unlatched, `{"ok":true,"latched":…}`; `"not listening"` without a press (D-051) |
| `{"cmd":"ptt_cancel"}` | `{"ok":true,"discarded":N}`: the held press, or else the released clips not yet transcribed; while latched, also ends the latch; `"nothing to cancel"` |
| `{"cmd":"latch","mode":"dictation"}` | toggles latched dictation (D-064): `{"ok":true,"latched":true,"mode":"dictation","idle_seconds":…}` or `{"ok":true,"latched":false}`; refused like `ptt_down` |
| `{"cmd":"session_focus","session":"…"}` / `{"cmd":"session_close","session":"…"}` | a UI's click on a running voice session, by its id (D-171): heard as `session_switch` (an unheard answer said) or `session_close` (its agent stopped, the index keeping it), in that session's language; the `transcript` response's fields; not recorded in the history, and no open question is answered. `{"ok":false,"error":"no such session runs"}` for an id that does not run |
| `{"cmd":"todo_add","title":"…","lang":"es\|en","listing":N}` | a to-do typed in the list panel (D-201), kept undated: `{"ok":true,"todo":N,"title":…,"undo_seconds":60}`, the title as kept, and how long `todo_undo` may take it back. Never heard: not matched, not recorded in the history, so nothing it says is run. The title is checked as `todo_add`'s `title` slot checks what was said (whitespace made one space, edge punctuation dropped, at most 120 characters, refused when empty, `{"ok":false,"error":…}` never quoting it). `lang` (optional) is the language it rings in, else the listing's, else `es`. `listing` (optional) names the listing the panel shows, which counts while it is the last, its window passed or not; else the open listing. With a listing of to-dos, the to-dos are listed again under a new id and sent as a `listing` event |
| `{"cmd":"todo_undo","todo":N,"listing":N}` | the panel's «Deshacer» of the to-do it just typed (D-201): `{"ok":true,"todo":N}`, the to-do forgotten. Only the last one typed, within `undo_seconds` of it, once, and only while it is as it was added (open, due as typed, never put off); else `{"ok":false,"error":…}`. Never "deshaz"'s, which stays the last thing said. `listing` as for `todo_add`: with a listing of to-dos, they are listed again under a new id and sent as a `listing` event |
| `{"cmd":"todos","lang":"es\|en"}` | the open to-dos for the app's pages (D-214), nothing said or recorded: `{"ok":true,"listing":{…}}`, the listing as `listing_body` gives it (D-201), numbered as `todo_list` numbers it (`count` 0 and no item when none is open). Kept as the session's last listing, so a button naming its `id` acts on it, but out of reach of words (its window counted as passed): a to-do listing already last comes back with its id when nothing changed, else listed again keeping its age; while another listing is still open to the voice it is left in place and the to-dos come back unkept, `id` 0. A listing that replaced the last is also sent as a `listing` event. `lang` defaults to `es`; `{"ok":false,"error":"no to-dos are kept here"}` without a store |
| `{"cmd":"timers","lang":"es\|en"}` | the pending timers and reminders for the app (D-214), read-only: `{"ok":true,"timers":[{"id":…,"kind":"timer\|reminder","note":…,"due":"<ISO 8601>","seconds_left":…,"seconds":…,"lang":…}],"last":<id or null>,"cancel":{"last":"cancela el temporizador","all":"cancela los temporizadores"}}`: `last` is the one `timer_cancel` cancels alone, `cancel` its phrases in `lang`, sent as a button's `transcript`; `{"ok":false,"error":"no timers are kept here"}` without a scheduler |
| `{"cmd":"config_get"}` | Orfeo's app's settings (D-211): `{"ok":true,"settings":{…},"profiles":["default",…],"files":["config.toml","conf.d/10-llm.toml",…],"sources":{"layers.slot.model":"conf.d/90-ui.toml",…},"fragment":"conf.d/90-ui.toml","app":{…}}`: the files merged as the loader merges them (D-113), before any profile; each leaf's dotted path and the file that set it last (an array is one leaf, an empty table too); the files read in merge order; what the app's fragment holds. Secrets only as the references the files hold; nothing is resolved. Files that cannot be read: `{"ok":false,"error":…,"problems":[…]}` |
| `{"cmd":"config_check","edit":[…]}` | an edit checked, nothing written (D-211): `{"ok":true,"valid":…,"problems":[…],"warnings":[…]}`. `edit` is a list of `{"op":"set","path":"layers.slot.model","value":…}` (a TOML scalar, an array or a table) and `{"op":"clear","path":…}` (out of the app's fragment, so the value below is in force again), made in order on `conf.d/90-ui.toml`. `problems`: every path the app may not reach (only `providers.<name>.*`, `layers.<layer>.*`, `profiles.<profile>.layers.<layer>.*`, `plugins.enabled`, `plugins.config.<plugin>.*`; never `[privacy]`), every value TOML cannot hold, a provider's `api_key` or a plugin's declared secret that is not a `secret:`/`env:` reference (never quoted), then everything `orfeo config check` would refuse in the candidate merge (privacy over every profile and fallback included); the refused operations are left out of the candidate. `warnings`: what a reload takes but warns about (the profile in force gone, a plugin `max_trust.plugin` refuses, settings no plugin is given) |
| `{"cmd":"config_set","edit":[…]}` | checked as `config_check`; with any problem nothing is written: `{"ok":false,"error":"the settings have problems; nothing written","problems":[…],"warnings":[…]}`. Else `conf.d/90-ui.toml` is written atomically (`conf.d/` made if missing) and what `reload` runs is run, with its answer; the `reloaded` event says `via: "app"`, and the watch does not reload the same change again. `config.toml` is never written. One change at a time |
| `{"cmd":"provider_models","provider":"ollama"}` or `{"cmd":"provider_models","candidate":{"kind":…,"base_url":…,"trust":…,"api_key":…}}` | a provider's model ids, sorted (D-211): `{"ok":true,"provider":…,"models":[…]}`, from Ollama's `/api/tags`, an OpenAI-compatible `/models` or Anthropic's `/models` (its base URL ends in `/v1`), with the headers its chat adapter sends and its key resolved into memory only; 5 s at most. Exactly one of `provider` (in the settings in force) and `candidate` (`api_key` optional, a reference); a candidate is checked as a provider is first, so a `local` one off this machine is refused before anything connects: `{"ok":false,"error":"the provider has problems","problems":[…]}`. A failure is `{"ok":false,"error":…}`, which names the URL or the status, never the key or the reply's body |
| `{"cmd":"plugins"}` | every plugin the daemon knows, for the app's plugins page (D-213), read-only: `{"ok":true,"plugins":[{"name":…,"root":…,"enabled":…,"entry":…,"declared":…,"handler":…,"reaches":"local\|lan\|cloud"\|null,"sends":[…],"refused":[…],"secrets":[…],"mcp":{"url":…,"auth":…,"sign_in":…}\|null,"intents":[{"id":…,"risk":…,"phrases":{"es":…,"en":…},"idle":…}],"problems":[…]}]}`: the directories `[plugins] enabled` names (`entry`, as written there), then the `--plugin` ones, each once. `refused`: what `max_trust.plugin` refuses, worded as a reload warns; `idle`: why the catalog offers an intent to no model, or null; `sign_in`: the command to run when an MCP sign-in is needed. Secrets only by name; no setting's value is sent |
| `{"cmd":"secret_store","name":"openrouter","value":"…"}` | a provider's key into the keyring (D-211): `secret-tool store --label="Orfeo: <name>" provider <name>`, the key on its stdin; `{"ok":true,"reference":"secret:provider=<name>"}`, the reference to `config_set` as its `api_key`. Only providers: plugin secrets have no keyring convention yet. `name` must be a provider name. The value is never logged, echoed, put in an error or the request's repr, recorded in the history or written to disk; a locked keyring is `{"ok":false,"error":…}` |

Events: `heard`, `ran`, `handled`, `refused`, `failed`, `no_match`, `pending`,
`confirmed`, `cancelled`, `expired`, `undone`, `reloaded` (`catalog`, `profile`, `via`
`request`, `watch`, `mcp` or `app`, D-211), `reload_failed` (`error`, `problems`, `via`; D-113),
`sign_in_needed` (`plugin`, `detail`, `command`: an MCP sign-in that ended and could
not be renewed, told once until a check succeeds, D-181, D-204); and for audio `audio`
(`state` `ready`/`failed`), `listening` (`mode`; `target`, the focused window's class
at the press, when a focus watch knows it, D-143), `transcribing` (`mode`, `seconds`,
`limit` when the 30 s cap released it), `silence`, `unheard` (transcription failed,
`detail`), `typed` (dictation: `outcome` `typed` with `text` or `key`/`times` and
`send` for the Return that sends, `copied`, `failed`, `nothing_to_erase`, or
`nothing_to_type` for a command press of a dictation prefix alone, D-104; `tidy` `done`, or `failed` with `detail`, when the text
LLM was asked to tidy it, D-090), `discarded` (`ptt_cancel`) and `error`. A command press
goes on as `heard` and the transcript's own events. For the wake word (D-061): `wake`
(`target` as on `listening`, D-143),
`transcribing` with `mode` `wake`, `follow_up` (`open`, `seconds`; open when the window
opens, after the voice when an answer is said, D-106), `gave_up`,
`addressed` (only the wake phrase was said; the order comes in the follow-up window),
`unaddressed` (`reason` only, never the words), `wake_word` (`state`, `enabled`, `via`,
`detail` when failed, `paused_by` when paused; `via` `microphone` when an app took or
left one, D-109) and `profile` (`name`, `auto`: true when the auto-rule switched it,
D-117); a transcript that switched profile or the
wake word answers with `restart` when something waits for one. The voice and the
earcons (D-142): `voice` (`enabled`, `via`; with `state` `failed` and `detail` when it
did not load once turned on) and `sounds` (`enabled`, `via`, `forced`), each when what
is in force changes. For latched dictation
(D-064): `tapped` (`mode`), `latched` (`mode`, `idle_seconds`), `transcribing` with `mode`
`latched` per segment, then its `typed` / `silence` / `unheard` with `mode` `latched`,
`discarded` with `mode` `latched` for segments dropped by `ptt_cancel` or an end phrase,
and `unlatched` (`reason` `tap`/`cancel`/`phrase`/`idle`/`limit`/`command`/`error`; a
latch that fails also sends `error` with `mode` `latched`). Events carry everything a toast did
(D-055): `pending` has `detail` (the exact action), `lang` and `seconds_left`;
`no_match` has the heard `text`, and `detail` when a model was asked and failed (the slot LLM's request refused, say, D-150; also in the `transcript` response and the history entry); `handled` for `help` has `lang`. An outcome the slot
LLM resolved has `layer` `llm` (D-068); a template's has no `layer`. A question
(D-070) is `answered`, with `intent`, `question`, `answer` and `lang`; the `transcript`
response has the same fields with `outcome` `answered`. A long answer (D-094) adds
`long: true`, with the whole Markdown in `answer` and, for a follow-up, the question
it expands in `question`; `answer_close` is a `handled` a UI closes its panel on. A
web answer (`ask_web`, D-127) adds `sources`, the results it came from, each
`{"url": …, "title": …}` (D-144): the title is the result's own, one line without
control characters, at most 120 characters, and always there, `""` when the result had
none. What "cuéntame más" writes from it names none; the panel lists them, the OSD
counts them. A plugin's reply that names sources carries them the same way (D-154).
`answer_sources` (D-147) is a `handled` whose event, not its response,
adds `panel`: the last web answer, or plugin reply with sources, as the panel shows it,
`{"intent": "ask_web" (or the plugin's intent), "question", "answer", "lang",
"sources", "trust"}` (`trust` absent when no provider or plugin service saw it); a UI
opens its panel on it, and with no recent one it is `failed` "no sources to show". A
timer or reminder going off (D-085) is `timer_fired`, with `id`, `kind` (`timer`/`reminder`), `title`, `text` (the
reminder's words, or how long the timer ran) and `lang`; one that fell due while the
daemon was down rings at its start with `missed: true` and a text that says when it was
due (D-103). A bad line gets
`{"ok":false,"error":…}`. The agent's plan (D-116): `planning` (`intent`, `budget`,
`lang`), one `step` per step (`kind` `action`, `index`, `intent`, `outcome` `ran`/
`answered`/`failed`/`refused`/`pending`, `argv` or `handler`, `detail`, `trust`, and
`looked: true` for a value a look read, `picked: true` for items a ref slot picked,
D-178) or look (`kind` `look`, `target` `screen`/
`selection`/`web`/`controls`, `outcome` `looked`/`refused`/`pending`, `detail` for a refusal; never what
it read, nor a lookup's query, D-123, D-127, nor a control's name, D-246), and `plan_done` (`reason`
`done`/`cannot`/`failed`/`stuck`/`cancelled`/`limit`/`budget`/`refused`/`denied`, `steps`, `say`
(the agent's closing words, or the reason Orfeo ended it, as for a lookup asked again
after its refusal, D-132, a step that points again at the selection, D-136, or a plan
stuck on a failure, D-232),
`detail` for a failure, `trust`), which is also the `transcript` response's `outcome`.
A step held for "confirmo" is `pending` with `plan` (the plan's context) and `steps`;
`status` shows `plan` in `pending`. A looked step's `pending` adds `looked: true`, its
`detail` ending in the value; a step that picked items, `picked: true`, its `detail`
ending in their labels (D-178); a look held under the wake word is `pending` with `intent`
`act`, `look` (`screen`/`selection`) and the question as `detail`. `cancel` during a plan stops it:
`{"ok":true,"outcome":"cancelled","intent":"act"}`. For a UI's card (D-139), events
(not responses) add `label`, the action in words, to `ran`, `confirmed`, `pending` and
each action `step`; `undo: true` to `ran`/`handled`/`confirmed` when «deshaz» would undo
it; `argv` to a red `pending` when one command says it, with `detail_is_argv: true` when
its `detail` says nothing more than that command (D-209); `lang`, the language of what was
said, to `ran`, `handled`, `failed`, `confirmed` and `undone`; and `say` (D-201), what
the card tells the user in that language, to `failed` (what went wrong where Orfeo knows:
«La lista solo tiene 4.», «Esa lista ya cambió: usa la nueva.», «Eso no se puede hacer
con este elemento.», «No hay nada elegido: …», «No hay nada que deshacer.», «No hay una
respuesta reciente que ampliar.», «No hay nada que confirmar.», «No hay nada seleccionado.»,
«El modelo no responde.» when no model of the layer answered, a plugin's by its name,
«Mailspring no responde.», «… necesita que inicies sesión.», «… no está disponible
ahora.», «… no pudo hacerlo.», or a plugin handler's own `error`; else «No se pudo
hacer.») and to an `undone` that took back a to-do, a note, a timer or typed text
(«Reabierto: «renovar el pasaporte»», «Quitado: «…»», «Vuelve a su fecha: «…»»). `detail`
stays the daemon's English note, which the history keeps; a card shows `say`, never
`detail`, and never an intent id. An action on an item, reached
through an offer or the focus item, adds `item` (its label) to `ran`, `handled`,
`failed`, `confirmed` and `answered`, shown as "→ «label»" beside the title (D-195). A
listing's `answered` carries `listing` (D-201), and no longer `offers` /
`offers_seconds`: an offer is taken by its item's phrase, which the listing's actions
carry. While the last listing is one of to-dos, any change to the to-dos (one added,
done or put off by any route, or that undone) sends `listing` with them as they are now,
under a new id, its 5 minutes passed or not, and with no item when none is left open; a
change said past the window leaves the window closed, so the list panel left open is
current and its buttons act, and words reach no listing they did not just hear. A
long answer with a listing gets «Ver los N» in the answer panel, sending the
listing's `panel` while it is still the newest; the popout shows no offers. The OSD
shows the listing as a list card: at most five numbered rows (a mail's with its icon, the due
time on the right, an overdue one in the warning colour), the row `focused` names
highlighted with its actions as buttons under it, the suggested one filled, each
showing its «`say`»; a line for the last action taken from the card, with «Deshacer»
when «deshaz» would undo it; and a footer with the hint ("Di «la tres» o haz clic")
and «Ver los N». A row sends its `pick`, a button its `take`, «Ver los N» the
listing's `panel`, «Deshacer» `undo`'s phrase, each as a button's `transcript`. The
OSD takes clicks only on a list card and only inside it (its layer-shell input
region); every other card, and the rest of the screen, lets them through. «Ver los N» or "muéstralos todos" opens the list panel: every item the listing
numbered, in its sections (to-dos by when they are due, with tabs Todos / Hoy /
Correos; mail by need, the notices folded), a checkbox on a to-do sending its done
`take`, a row its `pick`, and the picked item's actions pinned under the rows; "cierra
la lista" closes it. On a to-do listing, a field «Añade un pendiente…» sends what is
typed as `todo_add` (the request, not a transcript): the to-do is kept undated as
typed and the listing comes back with it. A listed item carries `origin` (what a to-do was kept from),
`repeat` (how often a to-do comes back, "cada martes", in the listing's language, else
null; the OSD and the panel mark its due time with ↻, D-208) and the listing `lang`. While a press is held, or
the wake word records an order, `level` (`levels`: one loudness from 0 to 1 per 50 ms)
goes only to subscribers with `"ui":true`, at most every 50 ms. Said answers bracket
themselves with `speaking` (`state` `started`, then `done` with `seconds`, `stopped` or
`failed`). Just before Orfeo waits on something that thinks (D-143), `thinking`
(`layer`: `slot` once the templates missed, `agent` for a question, a long answer, a
follow-up or each turn of a plan, `vision` for `ask_screen` or a plan's look at the
screen, `search` for `ask_web` or a plan's lookup, `text` for a tidy, a translation or
a rewrite, `session` for a turn sent to the voice session; `trust`, the layer's own
provider's, or `[search]`'s) goes only to subscribers with `"ui":true`, never with any
words of the utterance; a model layer the settings in force have off sends none.
Voice sessions (D-137, D-169, D-171, D-172): `approving` (`tool`, `detail`, `session`,
`pet`, `lang`, `seconds_left`, `options` for a question, `background` when the session
asking is not the focused one) for each tool call as it is asked, one at a time;
`allowed` when "confirmo" lets one run, `denied` when one is refused, cancelled or times
out; `turned` when an utterance went to a session as its turn; `answered` with `intent`
`session_open`, `current` and `background` (a background answer sounds the `notice`
earcon and is kept unheard); each of these with the session's `pet`; `sessions`
(`sessions`: one `{"id","name","pet","auto","state","focused"}` per running session,
`auto` when it runs in auto mode, `state` `working`/`idle`/`waiting`/`unread`) whenever
that list changes. The desktop app (D-212): `inbox` (`items` and `decided`, as the
`inbox` request lists them), to every subscriber (D-216; to feedback UIs only before),
whenever what is held changes, the time left aside;
`typed: true` on a typed `transcript`'s `heard` and outcome events.
Planned: the partial event.

```sh
printf '%s\n' '{"cmd":"status"}' | socat - UNIX-CONNECT:$XDG_RUNTIME_DIR/orfeo/orfeo.sock
```

Run it with `orfeo daemon [--plugin DIR] [--no-audio] [--sounds/--no-sounds] [--device cuda|cpu]`, or as the `orfeod` user service (`mise run
service-install`, D-050). To try confirmation
without risk, `orfeo daemon --plugin contrib/demo-plugin` adds a red `red_test` ("prueba
roja" / "red test") whose action is only a notification.

Clients: the DMS plugin (Quickshell `Socket`), the `orfeo` CLI, Hyprland binds. Binds
write to the socket with `socat` (or a tiny native client) — never the Python CLI, whose
startup (~50–100 ms) is too slow for press/release.

### Command plugin format

One YAML manifest per intent is the single source of truth; from it Orfeo generates Hassil
templates, the decision-model label set, LLM tool schemas, the cheat sheet, and risk/undo
metadata.

```yaml
id: window_move_ws
risk: green            # green | yellow | red
slots:
  ws: {type: int, range: [1, 10]}
templates:
  es: ["(mueve|manda) [la ventana|esto] al workspace {ws}"]
  en: ["(move|send) [the window|this] to workspace {ws}"]
run: [hyprctl, dispatch, "hl.dsp.window.move({{ workspace = {ws} }})"]   # argv, no shell
undo: ...              # optional, for yellow
```

* Declarative `run`/`undo`: argv with typed slot substitution, never a shell. `{{` and
  `}}` are literal braces (Hyprland ≥ 0.57 dispatches Lua expressions, D-043). A
  `dynamic` slot cannot appear in it: hyprctl evaluates its argument as code, so values
  from the machine go through a handler.
* `undo` (optional, where cheap: D-047) renders with the run's slot values. As a mapping
  `{argv: [...], inverse: {dir: {"+": "-", "-": "+"}}}` it substitutes a choice slot's
  inverse instead, so volume_step steps back; every value needs an inverse value. As
  `{handler: module:function}` a built-in handler resolves it from the match that ran,
  as it would its own intent (`tab_close`, undone by `orfeo.browser:tab_reopen`, D-089).
* Slot types: `int` (`range`), `choice` (`values`: a list, or a mapping from spoken
  phrase to value, said in any language; and/or `phrases`: a phrase→value mapping per
  language, which must cover both `es` and `en` and reach the same values in each,
  D-042), `dynamic` (`source`: values supplied at runtime, e.g. `apps` from
  `.desktop` files; a phrase the source lacks is no match, D-038), `text` (free text
  as said: a Hassil wildcard, tried only after every intent without one missed; edges'
  punctuation dropped, whitespace collapsed, at most 200 characters, or `max_length`
  up to 2000 for a dictation, D-091; the slot LLM may fill it only with words of the
  utterance, D-081; a reading whose text adds a second action, "… y ábrela", is
  none, D-131). A `text` slot cannot appear in `run`/`undo`: only a handler may
  use it. `date` (D-205): the words that say when, in Spanish or English, kept as said
  and read by `domain/dates.py`, a pure parser given the time now: "mañana a las 3",
  "el 15 de diciembre", "el próximo lunes por la tarde", "en dos semanas", "fin de
  mes", "December 15th at 3 pm". A moment by default; `span: true` for days ("ayer",
  "desde el lunes", "del 1 al 5 de diciembre", "la semana pasada"). The template
  matcher marks each run of words that reads as a date and tries the templates again
  with the mark in the slot's place (two wildcards side by side match nothing in
  Hassil), so a date never takes words that are not one; the slot LLM fills it with
  the words copied as said, never a date it worked out, and they must read as one.
  It resolves only when it is used, in the user's zone: a moment leans forward (a
  weekday is the next one after today; a day gone by this month is next month's), a
  span back (a weekday is today or the last one). A part of the day is a fixed hour:
  morning 9, afternoon 15, evening 19, night 20. No `run`/`undo` takes it; an MCP
  argument takes only a span with a `query` (`since`, and `before` added when the span
  has ended), written from the days alone with `{hours}`, `{days}` or `{date}`, never
  the words. Three kinds only a model fills, for tools offered by `examples` (D-178); no
  template may hold them: `bool` (true or false, as the request says it; a phrase a
  template says is a `choice`, whose phrases map to values), `number` (a number with
  or without a fraction, optional `min` / `max` checked at binding; it must be said in
  the request, in digits with either decimal mark or in words, "dos coma cinco", as an
  `int` must, D-100), and `ref` (`multiple` and, for a multiple one, `max` up to 50, the
  default: an item of an earlier step's result in a plan, picked by number and held as
  its id; only a handler may take it, never `run`/`undo`). In `run`, a `bool` renders as
  `true` / `false`, a whole `number` without its `.0`. Any slot may say `optional:
  true`: a model may leave it out, though every template fills it or the intent has
  none, which otherwise makes every slot required. Any slot may say what goes in it,
  `description`: an English phrase of at most 100 characters, one line, which the model
  filling the slots reads under the slot (D-239): "the sender's name alone", "the words
  to find; never the sender's name". The intent's own `description` (one sentence, at
  most 160 characters) is read with its tools by the agent's planner (D-238) and heads
  its slot question.

  ```yaml
  slots:
    thread: {type: ref, kind: mail.thread}      # an item the plan's inbox step listed
    from: {type: text, optional: true, description: "the sender's name alone, as said"}
    notify: {type: bool, optional: true}
    hours: {type: number, min: 0.5, max: 24, optional: true}
  ```

  ```yaml
  dir:
    type: choice
    phrases:
      es: {sube: "+", baja: "-"}
      en: {up: "+", down: "-"}
  ```
* Exactly one action: `run`, `handler`, `meta` or `mcp` (a tool of the plugin's MCP
  server, below).
* `handler: module:function` — names a handler for intents that need logic: a
  built-in one (`orfeo.apps:open`, `orfeo.apps:open_on`, `orfeo.apps:focus`,
  `orfeo.media:now_playing`, `orfeo.web:search`, `orfeo.browser:tab_next`,
  `orfeo.apps:kill`, `orfeo.system:status`, `orfeo.system:processes`), or, in a plugin
  with a `plugin.toml`, one of its own, whose module is the plugin's name or under it
  (`demo:dice`, `demo.notes:add`; D-119). It returns argv, which runs like `run`
  under the manifest's risk; or steps, argv run in order under that one risk, stopping
  at the first that fails (`app_open_on`, D-087); or a reply to show instead, which runs
  nothing (`now_playing`, D-073); it is a registry key, never imported (D-037).
* `meta: repeat | misroute | help | confirm | cancel | undo | wake_word_on |
  wake_word_off | voice_on | voice_off | sounds_on | sounds_off | profile_set | choose_option | ask_general | ask_detail | ask_more |
  answer_close | answer_say | answer_say_panel | answer_sources | ask_selection | ask_screen | ask_web` — an intent about Orfeo itself, carried out by Orfeo rather than by
  argv (D-040, D-048, D-060); `profile_set`
  takes the profile from a `dynamic` slot `profile` of source `profiles`, and the
  switches need the daemon. The set of kinds is closed; a plugin may add phrasings for
  one but not a new kind. Risk still applies: a red meta intent is refused, and
  `ask_general`, `ask_detail`, `ask_more`, `ask_selection`, `ask_screen` and `ask_web`
  cannot be red at all (D-070, D-094, D-111, D-127).
* `this_window: true` (optional, only with `run`) — the argv acts on the focused
  window, and runs on the one focused as the utterance began (D-166): if the focus has
  moved since, that window is focused first, as a step; if it has closed, nothing runs.
  The window intents (`window_close`, `float`, `window_move_ws`, …) declare it; the
  ones that move the focus or the workspace from where it is do not.
* `examples: {es: [...], en: [...]}` (optional, both languages) — phrases that show
  what an intent is for without being templates: the slot LLM's prompt and the cheat
  sheet show them, Hassil never matches them. For an intent whose phrase no template
  can hold, such as a free-form question (`ask_general`, D-070).
* Third-party plugins: a directory of manifests (a hidden directory, such as a `.venv`,
  is skipped), loaded with `--plugin` or by being enabled. Risk is enforced by the
  daemon from the manifest, not by plugin code. `orfeo catalog check` rejects an
  unknown handler or slot source, another plugin's handler, and two plugins with one
  name.
* Plugin handlers (D-119): a `plugin.toml` at the plugin's root names the plugin and
  the command that runs its handlers, from the plugin's own interpreter:

  ```toml
  name = "demo"                 # lowercase letters, digits, _; not "orfeo"
  [handler]
  command = [".venv/bin/python", "handler.py"]   # argv, run in the plugin's directory
  timeout_seconds = 5           # the default; at most 30
  ```

  A relative program is the plugin's own, looked up from its directory; a bare one
  (`python3`) comes from `PATH`, without Orfeo's venv, `PYTHONPATH` or `PYTHONHOME`.
  Orfeo runs it once per resolve, never through a shell, with the match on stdin:

  ```json
  {"protocol": 1, "handler": "demo:dice", "intent": "demo_dice", "lang": "es",
   "layer": "template", "slots": {"sides": 20}, "settings": {}}
  ```

  and reads exactly one answer on stdout (64 KiB at most), checked strictly with every
  problem logged: `{"argv": [...]}`, `{"steps": [[...], ...], "summary": "..."}`
  (`summary` optional), `{"reply": "...", "toast": "...", "sources": [{"url": "...",
  "title": "..."}]}` (`toast` optional, what a toast shows instead of a private reply;
  `sources` optional, D-154: at most 10, each an http or https link `open_link` would
  open, up to 2000 characters, and a title up to 300, listed as a web answer's are;
  `"items": [{"id": "...", "label": "..."}]` optional, D-178: at most 50, a distinct id
  up to 200 characters and a label up to 120, without control characters, never with
  `toast`, what a plan's later step may pick by number through a `ref` slot), or
  `{"error": "..."}` (its first 120 characters shown as the failure). Any other key, a
  risk say, makes it no answer. A `ref` slot reaches the handler as the item's id, or
  a list of ids; a `bool` as `true` / `false`, a `number` as a JSON number.
  Argv runs through Orfeo's runner under the manifest's risk, as a built-in handler's
  does, and `undo: {handler: demo:unnote}` is resolved by the plugin the same way. A
  handler that replies with what was asked declares `answers: true` in its manifest
  (D-158), so a question it answers reaches it before `ask_web` (D-152). A
  timeout, a crash, a non-zero exit or a bad answer is a short failure ("plugin demo:
  its handler failed (exit 1)"); the handler's stderr goes to the daemon log, its last
  2000 characters, never to a toast. Like a built-in handler, it should only read:
  `orfeo match` asks it too, and a red intent's handler is asked before "sí".
* Where a plugin's handlers send data (D-134), in the same `plugin.toml`:

  ```toml
  [network]
  reaches = "cloud"      # local (the default, when the table is left out) | lan | cloud
  sends = []             # other data kinds a handler reads on its own and sends on
  ```

  The match's slot values are always kind `plugin`, held to `max_trust.plugin`
  (default `local`); each kind in `sends` is held to its own cap as well. A plugin past
  a cap is refused while enabled, never silently run: its handlers fail with "handler
  not allowed: plugin 'weather' reaches cloud, but privacy.max_trust.plugin is local",
  `orfeo catalog check` names each, the daemon logs it, and `orfeo config check` shows
  every enabled plugin's `root`, `reaches` and `sends` (`(refused)` beside a refused
  `reaches`) and fails. Raise the cap to allow it:

  ```toml
  [privacy.max_trust]
  plugin = "cloud"       # every enabled plugin may send its slot values to the cloud
  ```

  It is a declaration Orfeo checks, not a sandbox: the process is not confined, and
  enabling the directory is what trusts its code to keep to it.
* Only plugins enabled in config.toml run code, named by directory:

  ```toml
  [plugins]
  enabled = ["~/src/demeteo/orfeo-plugin"]   # a relative path is from config.toml's directory
  ```

  An enabled plugin loads without `--plugin`. Any other plugin directory, one passed
  with `--plugin` included, loads its manifests only: the intents of its handlers fail
  with "handler not enabled", and `orfeo catalog check` names each skipped handler.
  Such an intent, or a refused plugin's, is idle (D-151): no model is offered it and the
  cheat sheet leaves it out, so a question goes to whatever else answers it.
  Try it with `contrib/demo-plugin` ("tira un dado", "nota de prueba", then "deshaz").
  The data plugins in `contrib/plugins/<name>/` share `contrib/plugins/plugin_kit`
  (D-155): JSON over urllib with a timeout and the User-Agent `orfeo-plugin/<version>`,
  a source chain within 4 s that names the source that answered, numbers and "as of"
  dates per language, and the answer on stdout.
  `contrib/plugins/weather` (D-156): `weather_forecast` ("¿qué tiempo hace en Cali?",
  "what's the weather like tomorrow?") and `weather_rain` ("¿va a llover el sábado?"),
  each with an optional `day` (now, today, tomorrow, the day after, a weekday) and
  `place` (the `home` of `[plugins.config.weather]` when none is said), from Open-Meteo
  or, when it fails, wttr.in; its README has the config that enables it. A place is
  looked up in the configured country, by Open-Meteo and then by Nominatim, which
  corrects a misspelling ("Medelin" → Medellín); abroad only by its very name or with
  the country or region said after it ("Medellín, Filipinas"); else "No encontré
  «Medelín» en Colombia" (D-159). A day said after the place ("Oslo right now", "Cali
  ahorita", "Paris this weekend") is the `day`, never part of the `place` (D-163). A small or unsized place at home loses
  to a far larger one of the same name abroad: "Paris" is in France (D-164). How cold or
  hot it is ("¿hace frío en Bogotá?", "¿a cuántos grados estamos?", "is it cold in
  London?") is `weather_forecast` by template (D-165).
  `contrib/plugins/currency` (D-157): `currency_rate` ("¿a cómo está el dólar?", "TRM de
  mañana") and `currency_convert` ("¿cuánto son 50 euros en pesos?"), the official TRM
  (datos.gov.co, else the Superfinanciera's service) for anything with pesos, crossed
  with the ECB's rate and said as approximate for another currency, the ECB's rates
  (Frankfurter, else the fawazahmed0 API) for the rest; `[plugins.config.currency] home`
  (COP) when no "to" currency is said. The Chilean peso and the Peruvian sol (D-160)
  come from the fawazahmed0 API alone, said as approximate; "peso" alone is the
  Colombian peso; the Argentine peso is not offered. An amount is an `int` up to 1000 times "mil" /
  "millones", or text the handler reads ("200.000", "2,5"): a large `int` range makes
  Hassil's first match slow.
  `contrib/plugins/stocks` (D-162): `stock_quote` ("¿cómo va Apple?", "¿cómo cerró
  Ecopetrol?", "how is the S&P 500 doing?"), Twelve Data's quote with the user's free
  Basic key, given as a secret (D-161); a `company` text slot the handler looks up in
  a watchlist (built in, extended by `[plugins.config.stocks] watchlist`), an index
  said through the ETF that tracks it and a Colombian company through its New York
  ADR, in dollars; one with no ADR is answered as not covered.
* A plugin's settings (D-153), by the name its `plugin.toml` gives, merged from
  `conf.d` and hot-reloaded like the rest:

  ```toml
  [plugins.config.weather]
  city = "Bogotá"             # strings, numbers, booleans, arrays and tables only
  units = { wind = "km/h" }
  ```

  The enabled plugin of that name gets its table on stdin as `"settings"` (`{}`
  without one); no other plugin sees it. A date or time, a non-finite number, or a
  string starting with `secret:` or `env:` anywhere but as a top-level key's whole
  value is a config problem. `orfeo config check` shows each as
  `plugins.<name>.config.<key>` in JSON, and fails on a table no enabled plugin is
  named for.
* A plugin's secrets (D-161): a plugin that needs an API key declares which of its
  top-level settings hold one, in its `plugin.toml`:

  ```toml
  [settings]
  secrets = ["api_key"]
  ```

  and config.toml gives each only as a reference, resolved as a provider's key is
  (D-067), never the key itself:

  ```toml
  [plugins.config.stocks]
  api_key = "secret:service=orfeo,plugin=stocks"   # or "env:TWELVE_DATA_KEY"
  ```

  A declared key holding anything but a reference, or a reference under a key the
  plugin does not declare, refuses the plugin as `max_trust` does (D-134), without
  saying the value. The reference is resolved into memory the first time one of the
  plugin's handlers is asked, once per load or reload, and reaches that plugin's
  stdin `settings` alone. When it cannot be (an unset variable, a locked keyring), the
  handlers fail with "plugin stocks: secret unavailable" without running, the reason
  (the reference, never a secret) goes to the log, and the next ask tries again. A
  resolved secret is blanked as `[secret]` from the handler's stderr before it is
  logged, and an answer holding one is no answer, so it never reaches a toast, the
  history or an event. `orfeo config check` shows the reference with `(secret)`, or
  `(secret)` alone in place of a value written where a reference belongs.
* Decision-model limit: ≤ 255 intents across all plugins.

### MCP servers as plugins

A tool of an [MCP](https://modelcontextprotocol.io/) server (Streamable HTTP) is one more
plugin intent (D-181). A server's tools are never offered as they come. Each tool Orfeo
calls is a manifest a person wrote and reviewed, in the plugin's directory, with a
fourth kind of action, `mcp:`. Its risk is the manifest's, and nothing the server says
about a tool (its description, its `readOnlyHint`) is read at run time or reaches a
model. The planner's tool line shows an MCP intent as it shows any other: id, risk,
slots, examples.

```toml
name = "demeteo"
[mcp]
url = "http://127.0.0.1:8765/mcp"   # http or https; on this machine while reaches is local
auth = "oauth"                       # none | oauth (orfeo mcp login) | bearer
# token = "api_token"                # bearer only: a key of [settings] secrets, whose
                                     # reference [plugins.config.<name>] gives (D-161)
scopes = ["read", "spend"]           # oauth only: exactly what the sign-in asks for
timeout_seconds = 30                 # 5 by default, at most 30
[network]
reaches = "local"
```

A `plugin.toml` may have `[handler]`, `[mcp]` or both. Only an enabled plugin's server is
reached by the daemon; `orfeo mcp tools` / `pin` / `login` reach the one they name.

```yaml
id: mail_unread
risk: green
templates: {es: ["(tengo|hay) correos sin leer"], en: ["do i have unread mail"]}
mcp:
  tool: list_threads
  args:                     # each a JSON constant, or exactly "{slot}": one slot, whole
    unread: true
    limit: 50
  result:
    items:                  # D-178's items, for a later pick
      path: "[*]"
      id: id
      label: "{subject}"
      kind: mail.thread     # bare; loading qualifies it, mail.thread@mailspring (D-183)
      important: {any: "categories[*].name", setting: important_label}   # D-183
    reply: {es: "Correos sin leer: {count}. {list}", en: "Unread mail: {count}. {list}"}
    reply_important: {es: "…; importantes: {important}. {list}", en: "…"}   # D-183
    empty: {es: "No tienes correos sin leer.", en: "You have no unread mail."}
    # answer: model         # instead of reply: the agent answers from the result's text
    # answer: read          # or the projected text is the answer itself, no model (D-189)
    # text: {path: "messages[*]", each: "{from.0.name}, {date}: {body}", html: [body], last: 3}
    #                       # with answer, what the model reads in place of raw text (D-183)
    external: true          # the default: the result holds third-party text
```

* Every slot fills exactly one argument, whole: no slot inside a longer string. An
  optional slot not given leaves its argument out; a whole number goes as an integer,
  a `ref` slot's ids as a list, and `["{slot}"]` one value as a list of one (a thread's
  id where a tool takes `threadIds`, D-206). Any slot kind may fill one, since arguments
  are JSON and never an argv. A `text` slot marked `private: true` (a reply's words) is
  kept out of the history and the picks, as dictation is.
* `undo:` (D-206) is another tool of the same server, its `args` as an action's plus
  `{before: path}`: the value at `path` (dotted keys, or with one `[*]`) in what an
  optional `before:` call read just before the action. `mail_archive` reads the thread
  and its undo puts its labels back; `mail_star` and `mail_mark_read` put back the flag
  it had. The read runs and the undo is rendered and checked against its tool's schema
  first: when it cannot be, the action is not made. The undo is kept in memory only,
  and "deshaz" makes it once its server is checked again and its tool still pinned. Its
  tools are pinned with the action's.
* `[mcp.refused]` in `plugin.toml` (`contains`, `es`, `en`) tells a tool error holding
  `contains` in the user's words: Mailspring at Read Only refusing a write says
  «Mailspring no permite cambios: pon su acceso en Organize & Draft.»
* The data is `structuredContent`, else the first text block parsed as JSON, else that
  text (only `answer: model` can use plain text). `items.path` is dotted keys ending in
  one `[*]` (`[*]`, `threads[*]`, `data.items[*]`); `id` and the label's `{field}` /
  `{a.b}` are dotted keys of each entry, a list indexed by position (`{from.0.name}`),
  filled by regex, never `str.format`. An entry
  lacking its id or label is skipped and counted. A reply may name `{count}`, `{list}`
  (the first five labels) and fields of the result; `empty` is said in its place when
  no item was read. `isError` is a failure, its first 120 characters said. Orfeo reads
  at most 2 MiB of a response (D-197), and a model reads at most 2000 characters of it.
* `external: true` makes a plan step on the tool a look (D-123): a value read from its
  result fills a later slot only once confirmed aloud. A red mcp intent is held for
  voice confirmation, which states the call whole ("demeteo start_feature: project_id
  «…», title «Exportar CSV», …").
* Pins: `orfeo mcp pin <plugin>` checks every manifest's arguments against the live
  tools' input schemas and, only when all fit, writes `mcp.lock.json` beside them: each
  used tool's schema hash, to commit with the manifests. A tool unpinned, missing or
  changed since pinned leaves its intents idle (D-151) with the reason; `orfeo catalog
  check` reads the lock without reaching the server ("not pinned: run orfeo mcp pin
  mailspring"). Before a call, the arguments are validated against the live schema.
* The daemon checks each enabled server at start, after a reload and every 60 s while
  any of its intents is idle; a server that cannot be reached, or a sign-in that
  expired ("needs sign-in: orfeo mcp login demeteo", one toast), leaves its intents
  idle. The daemon never signs in: `orfeo mcp login` runs OAuth 2.1 with PKCE through
  the browser and keeps the token in libsecret, with the refresh token the server
  gives, if any, and the token endpoint it found.
* A token that has ended, or that the server answers 401 to, is renewed with that
  refresh token (D-204): the SDK's refresh grant, in the daemon's process, sent only to
  the token endpoint the sign-in used, the renewed token kept as the sign-in's was,
  and the call made once more. Only when there is no refresh token, or the server
  refuses it (then forgotten), is a sign-in needed: the `sign_in_needed` event (with
  `command`), `status.mcp_sign_in` and one OSD card in the DMS plugin («Demeteo
  necesita que inicies sesión», the command beneath). An authorization server that
  cannot be reached leaves the intents idle as unreachable, renewed at a later check.
  Demeteo gives no refresh token (its grants last 30 days): it always signs in again.
* An MCP intent is a plugin intent: the agent may use it only when `[layers.agent]
  tools` names it.

Two ship in `contrib/plugins/`, each with a README, and no `mcp.lock.json`, since pins
are made against the servers a person runs:
`contrib/plugins/mailspring` reads and tidies mail through the MCP server built into
Mailspring (a bearer token, on this machine; its Access Level at Organize & Draft for the
writes, Read Only for reading alone): `mail_unread` ("¿tengo
correos sin leer?"), `mail_search` ("busca correos sobre la factura"), `mail_recent`,
`mail_period` ("¿qué correos me llegaron ayer?") and `mail_digest` ("resúmeme los
correos de esta semana"), each span a whole search written in the manifest, and in a
plan `mail_read`,
which picks a conversation from the last listing and has the agent answer from it.
Its writes act on the thread in focus or picked (D-206): `mail_mark_read` and
`mail_star` green, `mail_archive` yellow, each undone; `mail_reply_draft` yellow, a
reply saved as a draft through `reply_to_thread`, which never sends, the words private;
`mail_trash` red, never offered. No manifest maps `send_draft`, `schedule_send` or any
tool that sends or writes a new mail: Mailspring's Organize & Draft still refuses sending, and
Orfeo's reviewed, pinned manifests are the second guard.
`contrib/plugins/demeteo` reaches Demeteo's runs (OAuth, `read` and `spend`):
`demeteo_projects`, `demeteo_features`, `demeteo_gates` by template, and in a plan
`demeteo_feature`, `demeteo_refresh` and `demeteo_failure` (`answer: model`), green; and
`demeteo_start`, `demeteo_retry` and `demeteo_rework`, which spend and are red. No
`configure` tool is mapped, and nothing approves a gate.

### Items, needs and offers (planned, D-182; P0 built, D-183; P1 built, D-193, D-194; P2 built, D-196; to-dos built, D-200; lists you can act on built, D-201)

A reply that lists items ends in a choice: at most three things to do next, picked by
what each item needs, said and shown as pills, and the one taken logged. Not about mail:
the loop is *item → need → offers → choice*.

```
"¿tengo correos?"
→ 23 sin leer. Dos te piden algo; el resto son avisos. ¿Te leo el de Ana?
  [Léeme el primero] [Apunta el segundo como tarea] [Archiva los avisos]
"sí" → Ana pregunta si firmas el contrato de diciembre; adjunta el PDF.
"recuérdamelo mañana a las nueve" → a to-do Orfeo keeps, the mail linked; said back.
```

1. **List.** A listing intent, its arguments fixed in its manifest. Each item has a
   kind naming its source (`mail.thread@mailspring`) and goes back only to that plugin.
2. **Read cheaply** (built, D-196). A listing whose `items.need` is `{reader: {version:
   <field>}}` (`mail_unread`) has its first 20 items glanced at through the runnable
   intent of the same plugin and kind whose role is `read` and whose result has a
   `glance` projection (`mail_read`: `get_thread`, the latest message's sender and
   how its body begins, made plain, D-198), cut to 300 characters; found by role, never by intent id, and a reader
   listing with no such intent is a catalog problem. The tool is probed once per
   listing. Only the daemon reads, in a listing's reply: never a plan's step, an
   `answer:` listing or `orfeo run`.
3. **Need**, one of `respond`, `decide`, `do`, `attend`, `read`, `none`, and a due date.
   Read from the data where it says (a pending gate decides, a failed feature does);
   otherwise given by the reader (built, D-196): `[layers.reader]`, local only, one
   call per item, two at once, that reads the item's label and glance fenced as data
   and answers a closed schema, the need an enum of six and the due date `none` or one
   of the ISO dates from today to 60 days on; anything else is unknown, never a
   default. It never acts. What it answered is kept in memory by (qualified kind, id,
   `version`), at most 500, no text; an answer that made no sense is remembered as
   unknown for 10 minutes, a model not reached not at all. A listing waits 3 s: reads
   started by then finish into the cache, the rest are dropped. When every item of
   the 20 has a need, `reply_needs` is said in the place of `reply_important` and
   `reply`: `{needs}`, Orfeo's sentence ("2 te piden algo; el resto son avisos.",
   "De los 20 más recientes, …" past 20), `{asking}`, the first three items that
   ask (`respond`, `decide`, `do`, `attend`) by label, and `{latest}`, the newest three
   of the rest ("Los últimos: …", D-199); `reply_needs_important` in its place, with
   `{important}`, when an item is important. The due date is held on the item,
   neither shown nor logged until P3.
4. **Offer** (built, D-194). An intent declares the bare kind it `acts_on`, its `role`
   for that kind (one closed set for every kind: list, read, refresh, explain,
   mark_read, star, archive, trash, reply_draft, later, retry, rework, start), the
   needs it `serves`, and its `offer` phrase per language, `{item}` filled by regex
   with the item's label. The policy offers roles, never intent ids: of a listing's
   items (the first 20), each runnable intent of the same plugin and kind, green or
   yellow, whose only required slot is the item, targets the item whose need it
   serves first by need (`respond`, `decide`, `do`, `attend`, `read`, `none`), then
   important, then position (D-196), else the first whose need is unknown. One offer per role,
   ranked by a need served, then risk, then how often it was taken; three at most,
   none when no role fits. Shown, not said, in P1: in the listing's toast ("Léeme
   «Contrato» · «la uno ábrelo»") when no UI is connected; a UI shows the listed
   items' actions instead (D-201); mail offers only «léeme» until P3 adds its writes.
5. **Choose** (D-201): a number picks an item, not an offer. "La tres", "la segunda",
   "the third one" (`choose_option`, with no choice or question open) makes item 3 of
   the listing the focus item and says it back with its verbs; then "hecho", "ábrelo",
   "mañana", "pospón" (`focus_act`, `later`) act on it. In one go, "la tres hecha",
   "pon la tres para mañana", "ábreme la segunda" (`item_act`), which a listed item's
   button sends (D-148). The numbers last 5 minutes, renewed by each
   pick or action; a new listing replaces them. «Ábrelo» opens the picked item;
   «léelo» stays `answer_say`'s, the last answer said again. Offers are not a question: a button
   takes one too (D-149), and any question asked drops them.
6. **Act** through the intent's own risk; a picked item is always said back (D-178).
7. **Log** (built, D-194) the offer set (listing, language, each item's need and
   important flag; each offer's role, intent, qualified kind, position and risk) and
   the offer taken (number, voice or button, role, kind) to `picks.jsonl`, as
   `"type": "offered"` / `"taken"` lines beside the picks, the offered line saying
   whether the needs were the reader's or the data's (`needs_by`), with no label, id,
   words or due date:
   the decision model's examples (v0.4). An offer set with no taken line is a choice
   of none. Since D-201 the offered line also lists each numbered item (kind, need,
   important, section, the roles that could act on it, the one suggested), and a taken
   line gives the item's `position` and whether the action was the `suggested` one;
   an action taken in one go ("la tres hecha"), by a verb or by `later` on a listed
   item writes one too.

The focus item (built, D-193) is the one item a request acted on through its ref slot
(a plan's pick, once confirmed, an offer taken, the focus item itself) or the one item
a listing listed alone; it lasts five minutes, renewed each time it is acted on, and a
pick of several clears it. It is reached by a demonstrative and a noun: "léeme ese
correo", "¿cómo va esa feature?", "¿por qué falló ese paso?", "read me that email"; or
by a question that points at it, "¿y qué dice ese?", "¿de qué trata?", "what does it
say?" (`focus_read`, D-203), read by the action of role `read` for its kind as
"ábrelo" is, the templates missing it while nothing is in focus. "Otra vez" after an
action on it acts on that same item, by its id, while it is still the focus item or
listed, and otherwise runs nothing and says why (D-203). An action the history records
under the utterance that carried it out ("¿y qué dice ese?" through an MCP tool, "hecho",
a "sí") keeps no item there: the daemon keeps it in memory alone, for as long as a focus
item lasts, and "otra vez" repeats it on that item the same way. An
intent whose one required ref slot was left unsaid takes it when the kinds, plugin
included, are equal, else fails saying why; it runs under its own risk, its trust the
farthest of the match's and the listing's, and the item is said back: before the
answer, in the toast, or in a red intent's confirmation. Bare "eso" and "léelo" stay
with `misroute`, `window_close`, `undo` and `answer_say`. To-dos are Orfeo's own, in
`$XDG_DATA_HOME/orfeo/todos.db`, and notes are markdown files in the user's vault
(D-200, amending D-182, which put both in Demeteo). A to-do kept from a mail
(`mail_later`) keeps its subject as the title, said quoted as a mail's, and a portable
link to it: the latest message's `Message-ID`, the plugin as the app and its thread id
as a hint, never the hint alone; "léeme ese correo" on that to-do reads the mail
through the hint. "Más tarde" (`later`) puts off the focus item through the intent of
role `later` for its kind: `todo_later` for a to-do, `mail_later` for a thread. Mail
actions: read green; "más tarde" yellow with undo (built, D-200); mark read and star
green, archive yellow, each undone, reply as a draft yellow, trash red and never
offered (built, D-206); sending never mapped.

| Kind | Need from | Offers |
|---|---|---|
| `mail.thread` | the reader (D-196) | read (built); más tarde (built, D-200); mark read, archive (none, read), star (respond, decide, do, attend); reply draft by voice only, trash 🔴 never offered (built, D-206) |
| `demeteo.feature` | unknown | how it is going, refresh (built) |
| `demeteo.step` | the data: `failed` / `interrupted` do, `awaiting_gate` decide, else none | why it failed (built); retry 🔴 never offered |
| `demeteo.gate` | the data: decide | none yet: rework 🔴 is never offered; open, más tarde later |
| `demeteo.project` | unknown | none: start 🔴 takes more than the project |
| `todo.item` | the data: do; important when overdue | done, más tarde (built, D-200); a mail's read through its link; one that repeats: done moves it to its next time, stopped by voice only (built, D-208) |
| a timer that fired | the data: do | again in 10 min, make it a to-do |

Phases: P0 projection, item kinds, the important flag (built, D-183); P1 declared
offers, the log, the focus item (built, D-193, D-194); P2 the reader and the overview
by need (built, D-196); P3a to-dos and notes kept by Orfeo, a mail kept as a to-do
(built, D-200); P3b mail writes (built, D-206: Mailspring at Organize & Draft); P4 the decision model ranks offers.

## Command catalog (~60 intents)

Risk: 🟢 run · 🟡 run + toast, undo only where the manifest defines one · 🔴 confirm by
voice.

### v0.1 — templates only (Hassil, no LLM)

Proves mic → STT → Hassil → executor → UI end to end; also the Handy-prototype set.

* **Meta:** cancel, undo, repeat ("otra vez/again"), confirm/deny, choose_option
  ("uno/dos"), help ("¿qué puedo decir?"), profile_set, wake_word_off/on, voice_off/on,
  sounds_off/on (D-142), misroute ("eso no" → labelled example)
* **Windows/workspaces:** workspace_go, workspace_next/prev, window_move_ws,
  window_focus_app, window_close 🟡, fullscreen, float, special_toggle (scratchpad),
  window_pin
* **Apps:** app_open
* **Media/audio:** play/pause/next/prev (D-105; a `player` slot is not built),
  volume_set/step, mute, mic_mute
* **System:** screenshot, lock 🟡
* **Dictation:** dictate

### v0.2 — slot LLM + agent LLM

* **Windows:** window_focus_dir, window_move_dir/monitor (built, D-074), window_resize,
  group_toggle/next/prev (built, D-077, D-078), overview (built, D-076)
* **Apps:** app_open_on (built, D-087), open_url (built, D-083), web_search (built, D-082)
* **Browser:** tab_next/prev, tab_go, tab_close 🟡, tab_reopen, tab_new, page_reload,
  page_back/forward (built, D-089)
* **Media/audio:** audio_output_switch (built, D-075), now_playing (built, D-073)
* **System:** brightness_set/step, dnd_on/off/for, notification_dismiss, notification_clear
  🟡, clipboard_history (built, D-076), clipboard_read (built, D-079), timer_set/remind/
  timer_cancel/timer_status (built, D-085, D-086)
* **Dictation:** dictate_clean (built, D-090), dictate_edit 🟡 (built, D-092),
  translate_type (built, D-091), dictate_start, press_enter 🟡 (built, D-104)
* **Ask:** ask_general (built, D-070), ask_detail, ask_more, answer_close (built, D-094),
  answer_say (built, D-145), answer_say_panel, answer_sources (built, D-147)

### v0.3 — vision, profiles, 🔴 actions

* **Ask:** ask_screen, ask_selection (built, D-111)
* **Scenes:** scene_set: work, gaming (unloads VRAM), focus built in, more in `[scenes]`
  (built, D-112)
* **System:** system_status, process_list, screen_off 🟡 and screen_on, app_kill 🔴,
  logout/reboot/poweroff 🔴 (built, D-110)
* **Profiles:** the auto-rule, a profile while a fullscreen window of a listed class
  has the focus (built, D-117)
* **Agent:** act, several actions in one request, one checked step at a time (built,
  D-116); its looks at the selection and the screen, a looked value confirmed (built,
  D-123); `web_lookup`, a web search as a look, a link from it confirmed (built, D-127)
* **Web:** ask_web, a question answered from a web search, with its sources, and
  open_link, a link said whole or found by a plan, http/https only (built, D-127), on a
  workspace in a new window of the browser (built, D-135); choice_forget ("olvida mi
  perfil de Netflix"), the answer kept for a site dropped (built, D-249)
* **To-dos:** todo_add ("recuérdame llamar a Ana mañana a las nueve", "añade … a mis
  pendientes"), todo_list ("¿qué tengo pendiente?", ending in offers), todo_done,
  todo_later and later ("más tarde", on the focus item), each undone; a due to-do rings
  as a reminder, past 24 h too, and one missed rings at start; mail_later 🟡 in the
  Mailspring plugin, a mail kept as a to-do (built, D-200); dates said, "el 15 de
  diciembre a las 3", "esta tarde" (built, D-205); recurring to-dos, "recuérdame sacar
  la basura cada martes a las 8", "cada mes el 5", "todos los días", "los días
  laborables", "cada dos semanas", "every monday at 9": "hecho" does this time and moves
  it to the next, putting off moves only this time, one left undone comes back at its
  next time all the same, and todo_stop ("ya no me lo recuerdes", "deja de repetir ese
  pendiente", "stop repeating that to-do") closes it, each undone (built, D-208)
* **Mail writes:** mail_mark_read, mail_star, mail_archive 🟡, each undone;
  mail_reply_draft 🟡, a draft, never sent; mail_trash 🔴 (built, D-206)
* **Notes:** note_add 🟡 ("apunta que …"), note_search ("¿qué apunté sobre …?"), in the
  `[notes]` vault (built, D-200)

### Later

Browser control (see *Browser control*): tabs by name through the companion extensions
(level 2); the tab keys (level 1) are built.
Controls on screen (see *Controls on screen*, D-220): point_at (G0), press_control (G1)
and pressing as a step of `act` (G2, D-249) are built; the pointer, and a grounding model
for windows with no tree, are not.
Forms (see *Controls on screen*, D-226): fill_form in one
sentence (F2), then guided filling, choices, chips and multi-page forms.
To-dos: a mail found again by its `Message-ID` alone (D-200); a repeat that starts
later ("a partir del lunes") or ends ("hasta junio"), and stopping one from the list
panel (D-208).

### Semantics

* `app_open` focuses a running instance; "nueva ventana / new window" forces a new one
  (`gtk-launch <desktop id>`). `window_focus_app` only focuses; with no window it fails
  rather than launching. A window belongs to an app when its class equals the app's
  `StartupWMClass`, its desktop id, or the id's last dotted component (case-insensitive).
  The window is focused by its address, never its class (D-043).
* `app_open_on` ("abre firefox en el workspace 3", "open kitty on workspace 2") switches
  to the workspace as `workspace_go` does, then launches the app as `app_open` does for
  a new window, so it maps there; never a Hyprland `[workspace N] exec` rule, which would
  put the desktop id in code hyprctl evaluates (D-043). A running instance is focused
  where it is, with no switch, unless "nueva ventana / new window" was said. Green, no
  undo (D-087).
* `window_close` uses `hl.dsp.window.close()`, a close request (not `window.kill`), so
  the app's own unsaved-changes prompt protects you; toast, no undo.
* "Cierra esta ventana" closes the window focused at the press or the wake, or as a
  follow-up was said, even if the focus moved while Orfeo transcribed and thought: the
  daemon keeps the focused window's address from its focus watch, and a `this_window`
  intent heard then focuses it again before it runs; a window closed meanwhile fails
  ("the window you spoke over is closed"). Undo, a held confirmation, a plan's steps,
  `repeat` and `orfeo run` act on the window active when they run (D-166).
* `clipboard_read` shows the clipboard's plain text in the OSD (`wl-paste`), cut to a
  glance; an image, a password manager's copy or other non-text is named, not shown. It
  reaches no model, so `max_trust.clipboard` does not apply; the history keeps only
  "answered" (D-079). Without a UI its toast gives only the text's length, never the
  text, since notify-send's argv is readable in /proc (D-080). `clipboard_history` only opens DMS's clipboard panel and reads
  nothing (D-076).
* `web_search` ("busca recetas de pasta", "search for rust tutorials") opens
  `[web] search_url` with the query in the default browser (`xdg-open`); `open_url`
  ("abre github", "open the youtube website") opens a `[web.sites]` URL. A site said
  alone yields to an app of the same name ("abre youtube" opens an installed YouTube
  app); "la página de youtube" / "the youtube site" reaches the site (D-083). A site
  said as one ("abre la página de Netflix", "Netflix en el navegador", "the Crunchyroll
  website"), or named by a plan's model, that `[web.sites]` does not list is looked up
  through `[search]`: the first result whose host, its top-level domain aside, carries
  the name opens as `https://<host>/`, and the OSD's card says which and that a search
  found it. Never an address made from the name, never the name of an installed app,
  and nothing without `[search]` (D-233). A name said alone that the slot LLM takes for
  an app ("abre Netflix") and no installed app has is asked again as a site's name, and
  looked up the same way (D-250). With a `workspace` ("open github on desktop 5",
  "abre la página de Netflix en el escritorio 3", or a plan's), the site opens in a new
  window of the default browser there, as `open_link` does below (D-256). Green, no
  undo. A running default browser (the https handler in `mimeapps.list`) is then
  focused, since Hyprland does not focus a window that `xdg-open` opened a tab in: the
  new window the browser opened for the link, when one shows within a second, else its
  most recently used one (D-088, D-256).
* `open_link` ("abre el enlace hyprland.org", or a link a plan found) opens http and
  https links only, a bare host as https (D-127), in the default browser with
  `xdg-open`, then focuses it, as `open_url` does. In a plan, after a step that ran
  `app_open`, `app_open_on` or `window_focus_app` on a browser (an app owning a window
  class of `[browsers]`), it opens in that browser instead, the last one the plan
  opened or focused: `gtk-launch <desktop id> <url>`, then that browser's window is
  focused. Said alone, after any other app, or with a config that has problems, it
  is `xdg-open` (D-133). With a `workspace` slot ("abre hyprland.org en el escritorio
  2", "abre el enlace … en el 3", "open hyprland.org on workspace 2", or a plan's
  "ábrela en el tres") it switches to that workspace, as `app_open_on` does, then opens
  the link in a **new window** of the plan's browser, else the default one:
  `<program> --new-window <url>`, the program being the first word of the browser's
  desktop entry `Exec` (only field codes may follow it; a wrapper such as `env …` or
  `flatpak run …` names none), an absolute path or a bare name, never an option. Gecko
  and Chromium engines of `[browsers]` take `--new-window`; a browser with no engine
  there, or no plain program, opens the link as with no workspace and the step says so
  (in the history and to the plan's model). No focus step: the new window maps focused
  on the workspace. A text that is no link at all ("abre firefox en el 3") is no
  `open_link` reading (D-135). Green, no undo.
* Timers and reminders (D-085) are kept by the daemon and survive its restart (D-103):
  every change is saved to `$XDG_STATE_HOME/orfeo/timers.json`; at start, the ones still
  to come are armed again, and the ones that fell due meanwhile ring at once as missed
  ("Recordatorio perdido: sacar la ropa (era a las 14:05)"), unless more than a day late,
  when they are only logged. "Pon un temporizador de 5 minutos", "avísame en
  una hora", "set a 10 minute timer" (`timer_set`); "recuérdame en 20 minutos sacar la
  ropa", "remind me in an hour to call mom" (`remind`, the text slot); at most 24 h and
  20 pending. Going off: the alarm earcon, a `timer_fired` event the DMS plugin shows
  for 12 s, and a toast only without a UI. "Cancela el temporizador" cancels the newest,
  "cancela todos los temporizadores" every one; "¿cuánto falta?" answers in the OSD
  (soonest first, up to four). "Deshaz" right after setting one cancels it. `orfeo run`
  refuses all four: it exits, and nothing would ring. A length may be compound
  ("1 hora y 30 minutos", "2 minutos y medio", "two and a half hours"); a time of day
  ("a las 7", "at 7 am") is refused, not read as a length, and an alarm at a clock time
  is not supported (D-086).
* The browser intents (D-089) press the browser's own shortcut in its window by
  address, without focusing it: the focused window when it is a browser's, else the
  most recently focused browser window; with none, the intent fails. Which classes are
  browsers, and their keys, is `[browsers]` over the built-in ones. "Ve a la pestaña 3",
  "la tercera pestaña", "la última pestaña", "go to tab 2", "the last tab" (`tab_go`):
  1–8, since the 9 key is the last tab in both engines. `tab_close` is yellow, and
  "deshaz" reopens the tab (`tab_reopen`'s handler, in the browser targeted then).
  "Atrás" or "back" alone is no template match, and "siguiente" / "anterior" alone are
  the track (D-105); "adelante" alone stays `confirm`.
* `translate_type` (D-091): "traduce al inglés: …", "tradúceme … al francés", "ponlo
  en alemán …", "translate to Spanish: …", "translate … into Italian", "say it in
  German: …"; into es, en, fr, de, pt or it. The text is a `text` slot of up to 1000
  characters; the translation is typed where dictation goes (the focused window,
  through `wtype`, or pasted in a remote desktop or a chat app), and, when it cannot
  be typed, copied to the clipboard. Green, no toast. "Deshaz" erases it, once, while it is still the
  newest text Orfeo typed there and within the 30 s "borra eso" reaches. What was said
  to be translated, and the translation, reach no history entry, pick, log line, argv
  or toast: the history keeps "traduce al inglés …" and `lang` only. It needs the
  daemon's audio (it types where dictation types); `orfeo run` and a daemon without
  audio refuse it.
* `dictate_edit` (D-092): "hazlo / ponlo / reescríbelo (más|menos) <estilo>" (formal,
  corto, claro, sencillo, educado, profesional…), "reescríbelo como / en …", "corrige la
  ortografía / las faltas / la gramática", "resúmelo", "acórtalo"; "make it [more|less]
  <style>" (formal, concise, simpler, friendlier, clearer…), "rewrite it as …", "fix the
  spelling / grammar", "shorten it", "clean it up"; and translating what was typed,
  "tradúcelo al inglés", "traduce esto al francés", "translate that into Spanish"
  (D-122: nothing after the language, else it is `translate_type`). The whole command
  is the instruction. Its target is the newest piece of the current dictation, if it holds
  words and was typed in the last 30 s (what "borra eso" erases), else the **primary
  selection** (`wl-paste --primary`, as `ask_selection` reads it, D-125): no key is
  pressed and the clipboard is not touched. Nothing selected, a password, an image, more
  than 2000 characters, a terminal (typing there does not replace a selection: "… y
  cópialo" copies the rewrite instead) or a remote desktop (its selection never reaches
  this machine) fail with the reason. The rewrite keeps line breaks; typed over the
  selection it replaces it, and a selection no longer highlighted is left as it is, the
  rewrite typed at the cursor. Yellow: the toast says "Ran dictate_edit", never either
  text. "Deshaz" erases the rewrite and types the original back, while the rewrite is
  still the newest text Orfeo typed (30 s); after a rewrite typed at the cursor that
  leaves the original twice, and "borra eso" erases just the rewrite.
  "Make it shorter" rewrites the text, and the window is made "less tall" (D-093);
  "ponlo más alto" stays the volume (D-078): a style is a fixed list, not free text. Neither text reaches the history, a log, argv
  or a toast.
  **To the clipboard** (D-125): any of those with a tail, "y cópialo", "y cópialo al
  portapapeles", "y déjalo / ponlo en el portapapeles"; "and copy it", "and copy it to
  the clipboard", "and put / leave it in the clipboard" (`to: clipboard`), and a bare
  "traduce al inglés" / "translate to English" (with or without it), copy the rewrite and
  type nothing: the window, its selection and what was typed stay as they were. The tail
  is cut from the instruction. The target is the last 30 s of typing, else the
  primary selection, as typed over, but in any window: a terminal's selection rewrites
  too. The clipboard is saved just before the copy (one
  that cannot be saved stops it) and kept in memory; "deshaz" puts it back, or empties
  it, once, only while the clipboard still holds the rewrite. The toast says "Copiado al
  portapapeles: dictate_edit", never either text. A trigger ("mira la pantalla y …",
  "lee lo seleccionado y …") followed by a rewrite ("hazlo más formal", "corrígelo",
  "mejorar ese mensaje"; a translation or summary only with the tail) is the edit, not
  a plan; so is a plan the slot LLM names for a request that ends with the tail.
* `screen_off` ("apaga la pantalla", "turn off the screen") is Hyprland's
  `hl.dsp.dpms({ action = "disable" })`, yellow, undone by "deshaz" (dpms enable).
  Hyprland's `misc.key_press_enables_dpms` and `misc.mouse_move_enables_dpms` are off by
  default, so a key or the mouse does not bring the screen back unless the user turns
  them on in their Hyprland config; Orfeo does not set them. The voice does:
  `screen_on` ("enciende la pantalla", "wake up the screen", green) by push-to-talk or
  the wake word, or "deshaz" (D-110).
* `system_status` ("¿cómo va el sistema?", "system status") replies, runs nothing:
  "CPU 12 % · RAM 9,8/31,3 GB · VRAM 3,1/12,0 GB · batería 80 % · encendido 3 h 5 min".
  CPU is the whole machine over 0.3 s of `/proc/stat`; RAM is what is not available
  (`MemAvailable`); VRAM per GPU from `nvidia-smi`, left out without it; the battery
  only when one powers the system (a mouse's is not). `process_list` ("¿qué está
  usando tanta memoria?", "top processes by cpu") names the five heaviest programs by
  CPU (the default) or memory, each program's processes added up under the name on its
  command line, the script for an interpreter (D-110).
* `app_kill` ("mata firefox", "force quit kitty") is red. It kills only processes that
  own a window of the app (by the same class match as `window_focus_app`), one
  `hl.dsp.window.kill` per process by its first window's address: Hyprland sends that
  window's pid SIGKILL, so every window of the process goes, unsaved work with them, and
  the app's own prompt never shows. Helper processes die with it or not, as the app
  makes them; a windowless process is never looked for. The confirmation names the
  pids and counts every window they own, naming the classes that are not the app's (a
  PWA in a browser's process takes the browser). A window whose pid is unknown (Hyprland's -1) is never a target; an app with no
  window fails (D-110).
* `logout` ("cierra la sesión", "log out") is `hl.dsp.exit()`; `reboot` and `poweroff`
  ("reinicia el equipo", "apaga el ordenador", "shut down") are `systemctl reboot` /
  `systemctl poweroff`. All red (D-110).
* Brightness names no device: DMS picks the devices pinned to the focused screen, else
  its default (D-076).
* Media keys (D-105): `play` ("play", "dale play", "reanuda", "continúa", "pon la
  música"; "play", "resume", "unpause", "keep playing") runs `playerctl play`, and
  `pause` ("pausa", "ponlo en pausa", "para la música"; "pause", "stop the music")
  `playerctl pause`; each undoes with the other. Nothing toggles: "play" while playing
  does nothing. "Siguiente", "la siguiente", "next", "skip" alone are `next`;
  "anterior", "la anterior", "previous" alone are `prev`; with a noun ("siguiente
  pestaña", "next workspace", "página anterior") they stay that noun's intent. When
  the player refuses ("No player could handle this command", as a page with no next
  track) or none is running ("No players found"), the OSD says so in the language
  asked ("El reproductor no puede pasar a la siguiente.", "No media player is open."),
  and the history keeps playerctl's own words.
* "this" = active window captured at speech *start*.
* Alias dictionaries generated from `.desktop` files (built: names, localized names and
  the id's last component; ambiguous phrases dropped). Audio outputs are not named from
  `wpctl status`: PipeWire's names are not what anyone says, so they come from
  hand-written `[audio.outputs]` aliases (D-075).

## Open

See *Pending* in the project tracker. v0.1 is complete: `choose_option` was its last
manifest (30 built-in intents, D-069). The Handy prototype is done and removed (D-049,
D-066). v0.2 so far: providers, the privacy policy, the slot LLM (D-067, D-068) and the
agent LLM answering `ask_general` (D-070), which knows the local date and time, and the
UI badge for the LLM layer and remote providers (D-072). v0.2 intents built: the window
direction intents (D-074), `now_playing` (D-073), `audio_output_switch` (D-075), the
DMS intents (brightness, do not disturb, notifications, overview, clipboard panel;
D-076), window resize and groups (D-077), `clipboard_read` (D-079), and, over the new
`text` slot (D-081), `web_search` (D-082) and `open_url` (D-083), and timers and
reminders (D-085), which survive a restart (D-103), `app_open_on`, the first handler to
return steps (D-087), the browser tab and page keys (level 1 of *Browser control*,
D-089), whose `tab_close` is the first intent undone by a handler, and the text LLM,
which tidies dictation per window class (`dictate_clean`, D-090), types translations
(`translate_type`, D-091) and rewrites what it just typed or the selection
(`dictate_edit`, D-092), long answers in a panel, with "cuéntame más" (D-094), and
fallback chains between providers for every LLM layer (D-095). TTS: Kokoro on our own inference, or a provider (D-096, D-097), and Phonon for
Spanish, the engine per language (D-099).
v0.3 so far: the system intents and the first red intents (D-110), `ask_selection` and
`ask_screen` over a vision layer (D-111), the model supervisor for Ollama and scenes
(D-112), hot reload with `conf.d/` (D-113), the dataset export and replay for the
decision model (D-114), whose training moves to v0.4, the agent acting through
catalog intents, `act` (D-116), the profile auto-rule (D-117), the `anthropic`
provider (D-118), plugin handlers in their own process (D-119), llama-server units
under the supervisor (D-120), the agent's looks at the selection and the screen
(D-123, D-124), and web lookups over a self-hosted SearXNG: `ask_web`, the plan step
`web_lookup` and `open_link` (D-127), voice sessions with Claude Code through herdr
(D-137, D-138), adopted again by a daemon restarted (D-174), a window that follows the focus (D-175, D-176), window intents on the window focused at the press (D-166), and the
data plugins: their groundwork (idle intents, settings, sources, the kit;
D-151–D-155), weather (D-156, D-159, D-163–D-165), currency (D-157,
D-160), plugin secrets (D-161) and stocks (D-162), with `answers: true` for an intent
that takes questions before `ask_web` (D-158). v0.3 is complete (D-202): a question that
names the BVC is told it is not reached, then given the ADR. Not built: quotes from the BVC itself
(no free documented source; Twelve Data has it only on its Ultra plan, D-162). Not
built either: native tool calling (measured less
often valid on gemma4; llama-server, measured too, constrains neither strings nor enums
in tool calls), a clipboard tool (refused, D-123), and fetching a result's page (D-127:
snippets only, until measured). The
`systemone` and `inprocess` protocols move to v0.4 with the decision model, their only
consumer: `inprocess` for that classifier on the onnxruntime the daemon already loads.
The desktop app (D-210): phases A0 to A4 are built (D-211–D-216, D-217); later: its own
OSD on layer-shell, *Notas*, *Correo*, and plugin pages as data.
