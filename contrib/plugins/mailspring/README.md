# mailspring

Your mail in [Mailspring](https://getmailspring.com/), read by voice in Spanish or
English (D-181): "¿tengo correos sin leer?", "busca correos sobre la factura", "what are
my latest emails?", and in a plan, "léeme el primer correo sin leer"; and tidied
(D-206): "archívalo", "márcalo como leído", "destácalo", "respóndele que sí, que el
jueves", "bórralo". It is an MCP plugin: no code of its own, only manifests for tools of
the MCP server built into Mailspring, each reviewed and pinned. It never sends mail.

| Intent | Tool | Arguments | Says |
|---|---|---|---|
| `mail_unread` | `search_mail` | `in:inbox is:unread`, up to 50 | how many, how many important, and the first five subjects, newest first; important ones marked for the planner; with the reader on, how many ask something of you and which |
| `mail_search` | `search_mail` | `query` as said, up to 20 | how many found, and the first five subjects |
| `mail_recent` | `search_mail` | `in:inbox`, the last 10 | the subjects |
| `mail_period` | `search_mail` | `period`: a span (below), up to 50 | how many, and the first five subjects |
| `mail_dated` | `search_mail` | `when`: days said (below), up to 50 | how many, and the first five subjects |
| `mail_digest` | `search_mail` | `period`, up to 30 | the agent model's summary of their subjects |
| `mail_read` | `get_thread` | `thread` (ref) | its latest message read out as written: the first 120 words said, the whole shown |
| `mail_later` | `get_thread` | `thread` (ref) | that it is kept as a to-do, by its subject, and when it is due |
| `mail_archive` 🟡 | `archive_threads` | `thread` (ref) | "Archivado."; "deshaz" gives it back its labels (Gmail) |
| `mail_mark_read` | `set_unread` | `thread` (ref), `unread: false` | "Marcado como leído."; "deshaz" puts back whether it was unread |
| `mail_star` | `set_starred` | `thread` (ref), `starred: true` | "Destacado."; "deshaz" puts back whether it was starred |
| `mail_reply_draft` 🟡 | `reply_to_thread` | `thread` (ref), `body` as said | that a draft is saved, to review and send from Mailspring |
| `mail_trash` 🔴 | `trash_threads` | `thread` (ref) | asked first, naming the thread; then "Movido a la papelera." |

Each listing's conversations are items (D-178) of kind `mail.thread` (D-182): a later
step of a plan picks one by number, "léeme el segundo", and `mail_read` reads it. Only a
`mail.thread` this plugin listed can be picked, never another plugin's item or another
kind of this one's. `mail_read` is reached through the agent (`act`), or by "léeme ese
correo" on the thread in focus (D-193). The listings and `mail_read` are green and
read only. Every listing's result holds what other people wrote, so each is
`external`: a value read in a mail fills a later slot only once you confirm it aloud
(D-123). The writes are below.

## Más tarde

"Recuérdame ese correo mañana", "déjame ese correo para el viernes a las 10", "remind me
about that email tomorrow", the offer "Mañana: «…»" after a listing, or "más tarde" with a
thread in focus keep it as a to-do Orfeo keeps (D-200). `mail_later` reads the thread
with `get_thread`, the same tool `mail_read` calls, so nothing in the mailbox changes,
and it works at Read Only. The to-do keeps:

- the subject as its title (the label the listing showed, if the thread has none): never
  the body. It is someone else's text, said back quoted: "Añadido a pendientes: el
  correo «Contrato de diciembre», para mañana a las 9:00";
- the latest message's `Message-ID` (`headerMessageId`) as its link, which outlives the
  app, with the plugin's name and the thread's id as a hint. A thread without one keeps
  no to-do, and says why.

Due at the time said, else tomorrow at nine; it rings like a reminder then. Yellow:
"deshaz" removes it. "¿Qué tengo pendiente?" lists it among the rest, and "léeme ese
correo" with it in focus reads the mail it came from, through the thread's id. Finding
the mail by its `Message-ID` alone, once the id no longer finds it, is not built.

## Spans of time

"¿Qué correos me llegaron ayer?", "muéstrame los correos de esta semana", "resúmeme los
correos de la semana pasada". Each span is a whole search written in the manifests,
never built from what was said:

| Said | Search |
|---|---|
| hoy / today | the last 24 hours |
| ayer / yesterday | the 24 hours before those |
| esta semana / this week | since the week began |
| la semana pasada / last week | from two weeks ago to one week ago |
| los últimos 7 días / the last 7 days | the last 7 days |

Mailspring's search finds nothing for `since:today` or `since:"this month"`, so there
is no calendar "today" or "this month": "hoy" is the last 24 hours. A digest is made
from the subjects of the newest 30 conversations, not their text, so a week's
digest is mostly its last day or two. It says what arrived,
not what each mail says; for that, list the span and ask for one ("léeme el tercero").

Any other days said are `mail_dated`'s (D-205): "¿qué correos me llegaron el lunes?",
"los correos desde el 1 de diciembre", "muéstrame los correos del 1 al 5 de diciembre",
"my emails since monday". The words are read as days, and the search is written from
those days alone, never from the words: `since:"N hours ago"` from the start of the
first day, rounded up, and `before:"M hours ago"` from the end of the last, rounded
down, only when that end has passed. A weekday is today's or the last one; days still
to come find nothing and say so. A span with a topic ("facturas de esta semana") is not
possible yet, and `mail_digest` takes only the fixed spans.

## Writes

On the thread in focus (the one just read, picked with "la tres", or the only one
listed, D-193), or in one go from a listing ("la tres archívala", D-201):

| Said | Intent | Risk | "Deshaz" |
|---|---|---|---|
| "archívalo", "archiva ese correo", "archive it" | `mail_archive` | 🟡 | gives it back the labels it had, so it is in the inbox again |
| "márcalo como leído", "mark it read" | `mail_mark_read` | 🟢 | puts back whether it was unread |
| "destácalo", "márcalo con estrella", "star it" | `mail_star` | 🟢 | puts back whether it was starred |
| "respóndele que sí, que el jueves", "reply that I'll be there" | `mail_reply_draft` | 🟡 | none: a draft, never sent |
| "bórralo", "a la papelera", "trash it" | `mail_trash` | 🔴 | none: asked first |

- **Undo.** Before archiving, marking or starring, Orfeo reads the thread
  (`get_thread`) and keeps, in memory, the call that puts back what it read: its labels
  (`set_labels`), its unread or starred flag. A thread that cannot be read is not
  touched. Labels are Gmail's: on an IMAP account the archive's undo fails, saying so.
- **The reply** is a draft (`reply_to_thread`: a reply to the thread's latest message,
  never reply-all), saved in Mailspring for you to read, edit and send there. Its body
  is your words as said, plain text, not tidied by a model; they are kept out of the
  history and every log, as a dictation is. It is saved with open and link tracking off;
  opening it may turn on the composer's own default, which you switch off there. No tool
  deletes a draft: discard it in
  Mailspring.
- **The trash** is red: the question names the thread by its subject and the call,
  and only "confirmo" moves it. It is never offered, and "la tres bórrala" is not taken
  from a listing: pick it ("la tres"), then "bórralo".
- **Offers.** After a listing, archive and mark read are offered on the notices, star
  on what asks something, beside "léeme" and "mañana" (D-194); the reader's needs
  decide which (D-196).
- **Sending is never mapped.** No manifest names `send_draft`, `schedule_send` or any
  tool that sends, and a test keeps it so.

## The server

Mailspring's own: Preferences → MCP Server. Turn on **Enable MCP Server**. Its **Access
Level** decides what the server carries out:

- **Read Only** refuses every tool that would change the mailbox ("Access denied:
  'write' operations require the 'Organize & Draft' access level"). Everything that reads
  works; each write fails and is told as "Mailspring no permite cambios: pon su acceso en
  Organize & Draft." (`[mcp.refused]` in `plugin.toml`), and nothing changes. To stay read-only, leave it
  here.
- **Organize & Draft** (Read-Write before 2.0) is what the writes above need. At this level the server also carries
  out tools this plugin does not map, `trash_threads` on many threads, `move_to_folder`,
  `create_draft`, to any MCP client holding the token; what Orfeo calls is decided by
  its reviewed, pinned manifests, not by the server.
- **Full Access** (Read-Write-Send) would also send (`send_draft`, `schedule_send`). Orfeo maps no
  tool that sends, so it gains nothing from it: leave it below.

The server lists all its tools whatever the level.

It listens on `http://127.0.0.1:2587/mcp` and asks for the **bearer token** the same page
shows. It refuses a request without it (401), and one whose `Host` is not this machine
(400), so a web page cannot reach it. If you change the port there, change `url` in
`plugin.toml` too.

## Enable it

Put the token in your keyring. Copy it with the copy icon beside it, then, without
copying anything else:

```sh
wl-paste -n | secret-tool store --label='Mailspring MCP token' service mailspring-mcp
```

```toml
[plugins]
enabled = ["/path/to/orfeo/contrib/plugins/mailspring"]

[plugins.config.mailspring]
token = "secret:service=mailspring-mcp"
# Gmail's important marker as Mailspring names it, in your account's language. With it,
# "¿tengo correos?" counts the important ones and marks them for "el más importante" (D-192).
important_label = "Importantes"

[layers.agent]
# The agent may use plugin intents only when named here (D-116):
tools = ["mail_unread", "mail_search", "mail_recent", "mail_period", "mail_dated", "mail_digest", "mail_read", "mail_later"]
```

The writes are left out of `tools` above: they are reached by what you say, on the
thread in focus. Naming them lets the agent archive or reply in a plan, each step under
its own risk.

The token goes only to Mailspring on this machine, and only as the request's
`Authorization` header. Orfeo reads it from the keyring when first needed and never
writes it anywhere (D-161). Rotating it in Mailspring (↻) needs only the keyring entry
stored again.

Since 2.0 Mailspring runs a search on the account's own mail server too, so the words
searched reach your mail provider, and a search waits for it, up to 15 s (D-242). The
plugin says so, `reaches = "cloud"`, and is refused until you allow it:

```toml
[privacy.max_trust]
plugin = "cloud"
```

What the agent reads back is kind
`desktop`, capped by `max_trust.desktop`.

## Pin the tools

Until the tools are pinned, every intent is idle: no model is offered it and the cheat
sheet leaves it out (D-151). With Mailspring running:

```sh
uv run orfeo mcp tools mailspring    # the live tools, their arguments, pinned or not
uv run orfeo mcp pin mailspring      # checks each manifest against the live schemas
```

`pin` writes `mcp.lock.json` beside the manifests, the hash of each used tool's input
schema, the tools an undo calls included (`set_labels`). Pinning reaches the server
only to list its tools: it changes nothing in the mailbox, at any level. If Mailspring changes a tool's schema in an update, its intents go idle with
"tool search_mail changed since pinned". Read what changed, then pin again.

## Which mail asks something

With `[layers.reader]` set, "¿tengo correos sin leer?" says how many of the newest 20
ask something of you, names the first three that do, then the newest three of the rest
(D-196, D-199), with the important count when one is marked:

> Correos sin leer: 23; importantes: 2. De los 20 más recientes, 2 te piden algo; el
> resto son avisos. Te piden algo: «Contrato de diciembre»; «Factura pendiente». Los
> últimos: «Boletín»; «Tu pedido»; «Alerta».

The reader is a local model that reads each unread thread's subject and a glance at its
latest message, its sender and how its text begins, the body made plain (Mailspring's
snippet is empty, D-198), fetched with
`get_thread` (which leaves the thread unread). It answers only what the thread asks of
you (`respond`, `decide`, `do`, `attend`, `read` or `none`) in a closed schema, and
never acts: its answer only puts the threads that ask something first among the
offers. One thread per call, two at once; what it answered is kept in memory until the
thread gets a new message, nothing of the mail itself. The daemon waits 3 s at most
for it; until every one of the 20 has a need, the listing is said as before, and the
reads still going finish for the next time you ask.

```toml
[layers.reader]          # off until set; every entry, fallbacks too, must be local
provider = "ollama"      # a provider with trust = "local"
model = "gemma4"         # the slot model is fine: it is loaded once for both
# timeout_seconds = 3.0  # the default, for each thread
```

It reads mail you did not ask to hear, so a `lan` or `cloud` provider is refused
whatever `max_trust.desktop` allows. Only `orfeo daemon` reads: a plan's step and
`orfeo run` list as before.

## Limits

- "Correos sin leer: 50" means 50 or more: the count is of what came back, and the
  search returns at most 50.
- `query` goes to Mailspring's search as said. Its syntax (`from:`, `is:unread`, `OR`)
  is never added to it, because an argument is either a whole slot or a constant, never
  a slot spliced into a string (D-181). "busca correos de Ana" is a search for "Ana",
  and "correos sin leer sobre …" has no intent of its own.
- A conversation comes whole, its HTML included: about 45 KB for an ordinary thread,
  100 KB for a long one, 800 KB with images inline. Orfeo reads at most 2 MiB of a
  response (D-197), so only a longer conversation fails to read. The model reads its last three messages, each as
  sender, date and plain text cut to 600 characters, so a long mail is read in part,
  and its earlier messages not at all (D-182).
- Labels are subjects only. `search_mail` gives no sender or snippet.
- The important marker is matched by its name, which Gmail gives in the account's
  language; another provider's marker, or none, leaves `important_label` out.
