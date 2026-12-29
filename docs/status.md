# Status

What Orfeo does today, by version, and what is not built. The D-numbers are entries in
[decisions.md](decisions.md).

**Current phase: v0.1, v0.2 and v0.3 are complete (D-202).** Built: the domain model, the YAML manifest loader, the
Hassil template matcher, a dry-run CLI (`orfeo catalog check`, `orfeo match`), and an
argv executor (`orfeo run`; `red` refused), built-in handlers that return argv
(`app_open`, `window_focus_app`), the utterance history (`orfeo history`; every
`orfeo run` is recorded), the cheat sheet (`orfeo help`), the `repeat` / `misroute` /
`help` meta intents, and the daemon (`orfeo daemon`: Unix socket IPC, a session with
`red` confirmation and undo, a systemd user unit), and the
push-to-talk pipeline over the speech ports (pre-roll recorder, VAD trim, command and
dictation presses, `wtype` typing with a `wl-copy` fallback, Hyprland binds in
`contrib/hyprland/`), the microphone, VAD and STT adapters behind those ports, and the
daemon side of feedback (earcons, a `help` request, no toasts while a UI is subscribed)
and the DMS plugin UI, `config.toml` / `state.toml` with profiles (`orfeo config check`,
`orfeo profile`, the `profile_set` meta intent), and the wake word: an openWakeWord
port, endpointing and the follow-up window, wired into the daemon, off by default
(`wake_word_on` / `wake_word_off`), paused while another app records from a microphone
(`pactl subscribe`; `wake_word.ignore_apps`) and fed an echo-cancelled source when
`[audio] source` names one (`contrib/pipewire/`), and latched dictation (double-tap,
`orfeo latch`).
v0.2: providers with trust and the privacy policy in `config.toml` (Ollama and
OpenAI-compatible, over httpx), the slot LLM after the templates (`[layers.slot]`), and
`choose_option` ("uno / dos" between two readings the slot LLM names, labelled in
`picks.jsonl`), and the agent LLM (`[layers.agent]`) answering `ask_general`, a question
the slot LLM routes, in the OSD (`answered` event) or a toast, and at length
(`ask_detail`, "cuéntame más" / `ask_more`) in the DMS plugin's answer panel; the first v0.2 intents
(window direction, `now_playing`, whose handler replies instead of running,
`audio_output_switch` with `[audio.outputs]` aliases, brightness, do not disturb,
notifications, the overview and the clipboard panel over `dms ipc call`, window resize
and groups, `clipboard_read`, which shows the clipboard's text and reaches no model,
over a free-text `text` slot, `web_search` (`[web] search_url`) and `open_url`
(`[web.sites]`), timers and reminders kept by the daemon in `timers.json`, which
survive a restart (one due meanwhile rings at start, as missed), ringing as
a `timer_fired` event, and `app_open_on`, whose handler returns steps: switch to the
workspace, then launch; the browser tab and page intents, `tab_next`, `tab_go`,
`tab_close` (undone by `tab_reopen`) and the rest, which press the browser's own keys
in its window through Hyprland, per engine in `[browsers]`); and the text LLM
(`[layers.text]`) tidying dictation in the windows `[dictation.clean]` names
(`dictate_clean`), typing a translation where dictation goes (`translate_type`), and
rewriting what it just typed, or the selection, as a spoken instruction asks,
translating it too (`dictate_edit`, capped by `max_trust.clipboard` too; "… y cópialo"
copies the rewrite instead and "deshaz" puts the clipboard back); the text of all three kept out
of every record; dictation and Return by voice: "escribe …" on the command key typed
as dictation, `dictate_start` latching it, `press_enter` and "envía" in dictation
pressing a Return that sends even in a chat app; and fallback chains between providers for every LLM layer
(`fallback = ["provider:model"]`, each entry held to the privacy policy); and TTS
(`[tts]`: the engine per language, `voices = { es = "ef_dora", en = "af_heart" }`:
Kokoro on our own onnxruntime inference by default, Phonon through `ptts` on the CPU for
Spanish by choice (`"phonon:Nico"`), or a provider's `/audio/speech` for a bare voice; pw-play playback,
espeak-ng phonemes, the wake word deaf while Orfeo speaks).
v0.3 so far: the system intents (`system_status` and `process_list`, which reply,
`screen_off` / `screen_on`, and the first `red` intents, `app_kill`, `logout`, `reboot`,
`poweroff`, whose handler is resolved when held so the confirmation states what will
run); `ask_selection` (the primary selection to the agent LLM, capped by
`max_trust.clipboard`) and `ask_screen` (a screenshot of the focused window to the
`[layers.vision]` model, capped by `max_trust.screenshot`, never expanded by "cuéntame
más"); the model supervisor for Ollama (prewarms the active profile's local models,
unloads the rest on a switch) and scenes (`scene_set`: work, gaming, focus, more in
`[scenes]`); hot reload on a change to `config.toml` or `conf.d/*.toml` (polled); and
`orfeo dataset export` / `eval`, the groundwork for the decision model, and `orfeo plan
eval`, the agent's planner measured turn by turn against a cases file, nothing run; the agent
acting through catalog intents (`act`: several actions in one request, one checked
step at a time, its tool results capped by `max_trust.desktop`, yellow steps confirmed
when the wake word started it) and looking before it acts (`read_selection`,
`look_screen`: a value read there fills a slot only once confirmed aloud; the agent
layer capped by `max_trust.screenshot` too; reached by "mira la pantalla y …" / "lee lo
seleccionado y …" or a query that only points, "busca lo seleccionado"); the profile auto-rule (`[auto_profile]`: a
profile while a fullscreen window of a listed class has the focus, held in memory only);
the `anthropic` provider (the Messages API over httpx, always `cloud`); plugin handlers
in a process of their own, only for plugins `[plugins] enabled` names (`plugin.toml`,
JSON on stdin and stdout; `[network]` declares how far a handler sends
data, refused past `max_trust.plugin`); llama-server units (`orfeo-llm@<name>`) the supervisor
starts and stops by profile through `systemctl --user`; and web lookups through the
SearXNG `[search]` names (its JSON API over httpx; `trust` capped by `max_trust.search`,
which caps the agent layer too): `ask_web` ("busca en internet …" / "look up …", or a
question about something current the slot LLM routes), answered from the results'
snippets in the OSD with the links it used as `sources`, which the panel lists;
`web_lookup`, a plan step that searches and counts as a look, a link read in its
results held for "confirmo"; and `open_link`, which opens an http or https link and
nothing else; and `answer_say`, the last answer shown said again on request, even with
tts off (`answer_say_panel` the panel's), and `answer_sources`, a short web answer
opened in the panel with its sources; and voice sessions with Claude Code through herdr
("abre una sesión con Claude"; a tool call Claude Code asks permission for held for
"confirmo"; "activa el modo auto", red, restarting it in Claude Code's auto mode; a
question Claude asks with options said aloud and answered by number; up to four at
once, one per project and named by it, a background one's tool calls queued for
"confirmo" and its answers kept unheard, each shown by its pet in the DMS bar); and
the data plugins in `contrib/plugins/`, on a shared standard-library kit (`plugin_kit`):
weather (Open-Meteo, else wttr.in; a misspelled place corrected through Nominatim), currency (the official TRM for pesos, the ECB's rates for the rest)
and stocks (Twelve Data's free plan: US shares, and Colombian companies through their
New York ADRs; the BVC itself is not covered, and a question that names it is told
so before the ADR), each given its own
`[plugins.config.<name>]` table, a key it declares secret resolved from the keyring into
its stdin alone, and naming its sources; an intent marked `answers: true` takes its
questions before `ask_web`, and an intent whose plugin cannot run is offered to no model;
and MCP servers as plugins (D-181): each tool a reviewed manifest whose action is `mcp:`,
pinned in `mcp.lock.json` (`orfeo mcp tools` / `pin` / `login`), with Mailspring's mail
and Demeteo's runs in `contrib/plugins/`, Demeteo's spend tools red; and the first phase
of answers that end in a choice (D-182, D-183): every item has a kind (`mail.thread`)
qualified by its plugin, which a ref slot must name to pick it, a result projected to
text for the model (`mail_read`'s last messages, HTML made plain), and Gmail's
important mail first and counted (`important_label`); and its second phase (P1): the
focus item ("léeme ese correo", D-193) and offers (D-194): a listing ends in up to
three numbered things to do next to its items, declared by each intent (`acts_on`,
`role`, `serves`, `offer`) and chosen by what the items need where the data says,
taken by its item's phrase ("la dos ábrela") or a button for 60 s, and logged with what was taken
in `picks.jsonl`, without labels, ids or words; and its third phase (P2, D-196): the
reader (`[layers.reader]`, local only, fallbacks too) reading what each of the first
20 unread threads asks from a glance at its latest message, and the overview by need
("2 te piden algo; el resto son avisos."), the offers led by what asks; and P3a
(D-200): to-dos Orfeo keeps in `todos.db` (`todo_add`, "¿qué tengo pendiente?", done,
"más tarde" on the focus item), ringing when due, a mail kept as one by its subject and
Message-ID (`mail_later`, read back by "léeme ese correo"), and notes dictated into the
`[notes]` vault, written only, never committed; and lists you can act on (D-201): a
listing's first 20 items numbered in sections, "la tres" picking one and "hecho" /
"ábrelo" / "mañana" acting on it, or "la tres hecha" in one go, for 5 minutes, shown
on a clickable OSD list card and in a list panel (`list_panel`, "muéstralos todos"),
where a to-do typed in is kept as typed, never heard; and a question that points at the
focus item ("¿y qué dice ese?", D-203) reads it, "otra vez" acting on that same item
again while it is still held; and dates said (P2a, D-205): a `date` slot, the words
read in es and en by a pure parser at use time, so a to-do is due "el 15 de diciembre
a las 3" or "esta tarde", "pon la tres para el viernes" puts it off, a to-do typed
in the panel takes a date at its end, and "los correos desde el lunes" searches
Mailspring (`mail_dated`) from the days alone; and mail writes (P3b, D-206): mark
read, star, archive (each undone through `mcp.undo`), a reply saved as a draft (its
words private) and a red trash, Mailspring at Organize & Draft, no send tool ever mapped;
and recurring to-dos (D-208): "cada martes a las 8", "cada mes el 5", "los días
laborables", "every monday at 9", read in es and en by the same pure parser, "hecho"
moving one to its next time, one left undone coming back then, and "ya no me lo
recuerdes" (`todo_stop`) closing it; and the desktop app, `orfeo app` (GTK4 /
libadwaita, the `app` extra), a client of the socket only: settings per profile
(models, providers, plugins) checked and written by the daemon to `conf.d/90-ui.toml`,
a typed key only into the keyring (D-211, D-213); home, to-dos and reminders, every
change the daemon's own phrase (D-214); the chat and the quick bar (`orfeo app
--bar`), a typed line routed as speech, attachments as phrases that say first how far
they go (D-212, D-215); and the bandeja, everything held by id, confirmed by a click
that wakes 0.5 s after its card shows, an option of a choice picked by click in the
chat too (D-212, D-216, D-217), its sections opened by name ("pulsa Modelos") and the
app itself by "abre Orfeo" once its desktop entry is installed (D-256);
and controls on screen by name, G0 (D-220, D-221):
`point_at` ("señala Exportar") reads the focused window's accessibility tree (the `gui`
extra) and points at the control with a ring the DMS plugin draws, pressing nothing;
and G1 (D-223): `press_control` ("pulsa Guardar") runs the control's own action
through AT-SPI, held as red when its label sends, deletes, pays and the like, it sits
in an alert, or the wake word asked, and pressed once confirmed only if still there;
and G1b (D-225): a place in a list ("abre el primer correo"), a row said and kept by
its place, never its text; and forms, F1 (D-226): `fill_field` ("en el asunto pon
prueba", "añade … al mensaje"), the text set through the field's own `EditableText`
and read back, else the field focused and the text typed, never a password field, its
value private, undone by "deshaz"; and `field_next` / `field_previous` (Tab, Shift+Tab);
and the held form, F1b (D-226): after a fill or a press, the app's form held, so
"asunto prueba" fills a field named first before the slot LLM hears it, "¿qué he
puesto?" names the fields filled, and "envíalo" sends it, always confirmed; and F2a
(D-226): what the templates miss is routed knowing the window, its title and field
names told to a slot model within `max_trust.screenshot`, so "para ana arroba gmail
punto com" fills the recipients; and, toward plans that pursue a goal
(`docs/proposals/agent-loop.md`), a model's slots held to one of the intent's templates
(D-229), every plan kept as an episode in `memory.db` (D-230), and the held-out
`recover.yaml` of steps that fail (D-231); and a failed step something the planner
reads, not the plan's end: a tool it cannot fill set aside
until a step does its part (D-244), and a plan that repeats a
failure ended as stuck (D-232); and each step naming the part of the request it carries
out, whose app or site it takes, and a red tool in a plan only when the request says a
word that asks for it (`asked_by`, D-245); and a site `[web.sites]` does not list, said as a
site or named by a plan, opened through a search for its name: the first result whose
host carries it, never an installed app's name (D-233), "abre Netflix"
said alone too, when no installed app has that name (D-250); and a plan sees the desktop
before each turn, the focused window's title, the open windows and what plays, so a step
that ran but did nothing is not taken for done (D-241); and a plan reads the controls of
the window in focus (`look_controls`) and fills a field it lists, and one
that gives up ends `cannot`, never `done` (D-246); and a plan presses the control it
picked from that list (G2, D-249), at once unless the rule holds it: what sends, deletes
or pays is red and ends the plan; what commits you, a button in a form with a password or
on another site, asks once; a profile, account or address nothing said decides is asked
("¿Cuál: 1 Bruno, 2 Niños?"), a page that only
asks whose profile it is with no turn of the model (D-251), and kept per site in `memory.db` until "olvida mi perfil de
Netflix" (`choice_forget`); never the same control twice, and the plan stops when another
window takes the focus; and a search typed in a page waited for, a plan asked to play not
done until it pressed something (D-252), by the page's own button, never the media player's (D-253),
whatever the page calls it, and held to what the media players say plays (D-254).
Not built: one-shot filling of several fields (F2b), a model's pick for a
paraphrased name, Return in a page's search box, scrolling and checking what plays (P3 of
`docs/proposals/page-actions.md`), the
decision model itself (v0.4), native tool calling for the agent, and the
`systemone` and `inprocess` provider protocols.
