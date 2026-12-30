# Getting started

Orfeo is a daemon for Linux that turns Spanish and English speech into desktop actions,
dictation and answers, with every model running on your own machine by default. You hold
a key, say "abre firefox" or "open firefox", and let go.

**You do not need a language model.** Commands with a known phrasing, dictation, timers,
to-dos and reminders work with the speech models alone. A local LLM, added later, lets
you use your own words, ask questions, and have text rewritten or translated.

Steps 1 to 9 take you to your first voice command. Everything after them is optional.

- [1. Check the requirements](#1-check-the-requirements)
- [2. Install Orfeo](#2-install-orfeo)
- [3. Write a config file](#3-write-a-config-file)
- [4. Try it without a microphone](#4-try-it-without-a-microphone)
- [5. Download the speech models](#5-download-the-speech-models)
- [6. Run the daemon in a terminal](#6-run-the-daemon-in-a-terminal)
- [7. Bind the push-to-talk keys](#7-bind-the-push-to-talk-keys)
- [8. Say your first commands](#8-say-your-first-commands)
- [9. Run it as a service](#9-run-it-as-a-service)
- [Dictation](#dictation)
- [Optional features](#optional-features): [local LLM](#a-local-llm-with-ollama),
  [spoken answers](#spoken-answers), [wake word](#wake-word),
  [bar plugin](#dankmaterialshell-plugin), [desktop app](#desktop-app),
  [on-screen controls](#on-screen-controls), [weather and other data](#data-plugins),
  [cloud providers](#cloud-providers-and-privacy-caps)
- [What Orfeo stores](#what-orfeo-stores-and-how-to-delete-it)
- [Troubleshooting](#troubleshooting)
- [Update](#update) and [uninstall](#uninstall)

## 1. Check the requirements

**Hyprland 0.57 or newer, with its Lua config** (`hyprland.lua`). Orfeo sends Hyprland
its window commands in the Lua form. See [Other desktops](#other-desktops) for what is
left without it.

```bash
hyprctl version
```

**System programs.** On Arch, one command installs what the main path uses:

```bash
sudo pacman -S --needed git mise pipewire-audio wireplumber wtype wl-clipboard \
  libnotify socat gtk3 xdg-utils playerctl
```

On another distribution, install the packages that provide these programs:

| Program | What Orfeo uses it for | Arch package |
|---|---|---|
| `mise` | installs the pinned Python 3.14 and uv, runs the setup tasks | `mise` |
| `pw-record`, `pw-play` | the microphone; sounds and spoken answers | `pipewire-audio` |
| `wpctl` | volume, mute, switching the audio output | `wireplumber` |
| `wtype` | typing what you dictate | `wtype` |
| `wl-copy`, `wl-paste` | clipboard, and dictation into chat apps | `wl-clipboard` |
| `notify-send` | results and questions, shown by your notification daemon | `libnotify` |
| `socat` | the push-to-talk keys | `socat` |
| `gtk-launch` | opening apps | `gtk3` |
| `xdg-open` | opening web pages | `xdg-utils` |
| `playerctl` | play, pause, next song | `playerctl` |

These are needed only by some features:

| Program | Feature | Arch package |
|---|---|---|
| `pactl` | pausing the wake word during calls | `libpulse` |
| `grimblast` | "take a screenshot" | not in the official repositories |
| `grim` | questions about the screen | `grim` |
| `secret-tool` and a running keyring | API keys | `libsecret`, `gnome-keyring` |
| `dms` 2.2 or newer | brightness, do not disturb, overview, clipboard history, the bar plugin | `dux-shell` |

**Speech recognition** runs on one of these:

- an NVIDIA GPU with a driver that supports CUDA 13 (`nvidia-smi` prints the CUDA version
  at the top). The CUDA libraries themselves come with Orfeo.
- the CPU. A short command is still recognised in a fraction of a second: 0.2 s for 1.6 s
  of speech on the development machine.

**Disk space:**

| What | Size |
|---|---|
| Python packages, NVIDIA install | about 1.6 GB to download, 3 GB on disk |
| Python packages, CPU install | about 70 MB to download |
| Speech models | 2.88 GB (Parakeet 2.55 GB, Kokoro 328 MB, Silero 2.3 MB) |

## 2. Install Orfeo

Clone the repository somewhere it can stay, since the service and the key bindings point
into it:

```bash
git clone https://github.com/stevenyepes/orfeo
cd orfeo
mise trust
mise install
```

Then install the packages with **one** of the two speech extras, `cuda` or `cpu`. They
cannot be installed together.

```bash
# NVIDIA GPU
mise exec -- uv sync --no-dev --extra cuda

# or: CPU only
mise exec -- uv sync --no-dev --extra cpu
```

Put the `orfeo` command on your path:

```bash
mkdir -p ~/.local/bin
ln -s "$PWD/.venv/bin/orfeo" ~/.local/bin/orfeo
orfeo catalog check
```

You should see `127 intents OK` (the number changes between versions).

- *`command not found: orfeo`*: `~/.local/bin` is not in your `PATH`. Add it in your
  shell's startup file and open a new terminal.
- *`No interpreter found for Python`*: run uv through mise, as above; mise provides the
  Python version Orfeo needs.

> `--no-dev` leaves out the development tools.
>
> **Extras are not cumulative.** `uv sync` installs exactly the extras you name and
> removes the others. When you add one later, name all of them again, for example
> `mise exec -- uv sync --no-dev --extra cuda --extra kokoro --extra app`.

| Extra | Adds | Know before you install |
|---|---|---|
| `cuda` or `cpu` | speech recognition | exactly one of the two |
| `kokoro` | spoken answers in both languages | brings the phonemizer and espeak-ng, both GPL-3.0 |
| `phonon` | another Spanish voice | its model is non-commercial (CC BY-NC 4.0) |
| `app` | the desktop app | needs system libraries, see [Desktop app](#desktop-app) |
| `gui` | pointing at, pressing and filling controls on screen | see [On-screen controls](#on-screen-controls) |

`mise run setup` is the setup for contributors: every extra, the development tools and
the git hooks.

## 3. Write a config file

```bash
mkdir -p ~/.config/orfeo
cp contrib/config/config.example.toml ~/.config/orfeo/config.toml
```

If you installed `--extra cpu`, change this line in the copy:

```toml
[stt]
device = "cpu"
```

Check it:

```bash
orfeo config check
```

You should see every setting in force, starting with `profile  default`. If something is
wrong, the command prints each problem with the key it is about. Everything else in the
file is commented out; the optional sections below say what to turn on.

## 4. Try it without a microphone

`orfeo match` shows what a phrase would do. It runs nothing.

```bash
orfeo match "ve al workspace 3"
orfeo match "turn up the volume"
```

You should see this for the first one:

```text
intent  workspace_go [green] (es)
layer   template
slots   ws=3
argv    ['hyprctl', 'dispatch', 'hl.dsp.focus({ workspace = 3 })']
```

The colour is the risk: **green** runs, **yellow** runs and tells you, **red** (such as
shutting down) asks you to confirm first.

`orfeo run` carries a phrase out. This one only reads your system's status:

```bash
orfeo run "system status"
```

You should see something like `answer  system_status: CPU 12% · RAM 9.8/31.3 GB · up 3 h`.

`no match` means that no fixed phrase covers the sentence. List the ones that exist:

```bash
orfeo help --lang en
orfeo help --lang es
```

## 5. Download the speech models

```bash
orfeo models pull
```

This is the only command that downloads models; the daemon never does. It fetches three,
2.88 GB in total: Parakeet (speech to text), Silero (detects when you speak) and Kokoro
(voices, used only if you turn on spoken answers). If it is interrupted, run it again.

```bash
orfeo models status
```

You should see `present` beside `parakeet-tdt-0.6b-v3`, `silero-vad` and
`kokoro-82m-v1.0`. The ones marked `optional` have non-commercial or unclear licences;
you do not need them.

Now record a sentence, stop with Ctrl+C, and transcribe it:

```bash
pw-record --rate 16000 --channels 1 --format s16 /tmp/orfeo-test.wav
orfeo transcribe /tmp/orfeo-test.wav
```

You should see what you said, then a line with the timings.

- *Nothing on the first line, and `speech at none s`*: the recording is silent. Check
  your default microphone with `wpctl status`.
- *`speech needs onnxruntime`*: the packages were installed without `--extra cuda` or
  `--extra cpu`. Repeat [step 2](#2-install-orfeo).

## 6. Run the daemon in a terminal

```bash
orfeo daemon
```

You should see these lines, the last ones after a few seconds:

```text
orfeo: listening on /run/user/1000/orfeo/orfeo.sock
orfeo: audio ready
```

If `audio ready` does not appear, the reason is in this terminal; see
[Troubleshooting](#troubleshooting).

Leave it running and open a **second** terminal. This starts hands-free dictation, which
needs no key bindings:

```bash
orfeo latch
```

Say a few words. You should see them typed at your prompt, without Enter. Run
`orfeo latch` again to stop, or wait: 8 seconds of silence end it.

## 7. Bind the push-to-talk keys

The bindings in `contrib/hyprland/orfeo.lua` use F13, a key no application uses:

| Key | Does |
|---|---|
| Hold F13 | a command |
| Hold Shift+F13 | dictation |
| Double-tap Shift+F13 | hands-free dictation |

Copy the file, so that your changes stay out of the checkout:

```bash
mkdir -p ~/.config/hypr/lua
cp contrib/hyprland/orfeo.lua ~/.config/hypr/lua/orfeo.lua
```

**If your keyboard has no F13**, change this line near the top of your copy:

```lua
local KEY = "code:191"
```

Pick a key you never use, and never one you type with: Orfeo takes it over.

| Key | Code |
|---|---|
| Pause | `code:127` |
| Scroll Lock | `code:78` |
| Menu | `code:135` |
| F9 | `code:75` |

For any other key, run `wev` (Arch package `wev`), press the key and use the number after
`key:`. Keyboards with QMK or similar firmware can send F13 themselves (`KC_F13`). For a
Logitech mouse button, see `contrib/solaar/rules.yaml`.

Then add this line to `~/.config/hypr/hyprland.lua`:

```lua
require("lua.orfeo")
```

Reload and check:

```bash
hyprctl reload
hyprctl configerrors
hyprctl binds | grep Orfeo
```

You should see no errors, and descriptions such as `Orfeo: hold to give a command`.

<details>
<summary>You still use hyprland.conf</summary>

Hyprland 0.57 no longer reads `hyprland.conf`. `contrib/hyprland/orfeo.conf` has the same
bindings for older versions:

```ini
source = /path/to/orfeo/contrib/hyprland/orfeo.conf
```

To change the key, replace `code:191` in a copy of that file. Push-to-talk and dictation
do not depend on the config format, but the window and workspace commands are sent in the
Lua form, which a Hyprland running on `hyprland.conf` does not accept. This setup is not
tested.

</details>

## 8. Say your first commands

With the daemon still running, hold the key, speak, and let go. You should hear a rising
tone as you press and a falling one as you release, then a success tone.

| Español | English | Does |
|---|---|---|
| "workspace 3" | "workspace 3" | goes to workspace 3 |
| "abre firefox" | "open firefox" | opens the app, or goes to its window |
| "mueve esto al workspace 3" | "move this to workspace 3" | moves the focused window |
| "pantalla completa" | "fullscreen" | makes the window full screen, or restores it |
| "sube el volumen" | "turn up the volume" | volume up |
| "pon el volumen al 30" | "set volume to 30" | sets the volume |
| "pausa la música" | "pause the music" | pauses the player |
| "pon un temporizador de 5 minutos" | "set a timer for 5 minutes" | rings when it ends |
| "recuérdame llamar a Ana mañana a las 9" | "remind me to call Ana tomorrow at 9" | keeps a to-do that rings |
| "¿qué tengo pendiente?" | "what's on my to-do list" | lists your to-dos |
| "deshaz" | "undo" | undoes the last action, if it can be undone |
| "¿qué puedo decir?" | "what can I say?" | shows examples |

You can switch language at any time; there is nothing to set.

A red command, such as "apaga el ordenador" / "shut down the computer", waits 5 seconds
for you to hold the key again and say **"confirmo"** or **"confirm"**. "Cancela" /
"cancel", anything else, or silence drops it.

If something else happened, see what Orfeo heard:

```bash
orfeo history -n 5
```

## 9. Run it as a service

Stop the daemon in the terminal with Ctrl+C. From the checkout:

```bash
mise run service-install
```

You should see `active (running)`. The service now starts with your Hyprland session.
Its log:

```bash
journalctl --user -u orfeod -f
```

If the daemon runs but Hyprland commands fail, or it does not start at login, see
[Troubleshooting](#the-service).

You are done. The rest is optional.

## Dictation

Put the cursor where the text should go, hold Shift+F13 (or Shift and your key), speak,
and let go. The text is typed when you release. A press lasts at most 30 seconds.

To dictate without holding, double-tap Shift+F13, or hold the command key and say
"empieza el dictado" / "start dictation". Each sentence is typed as you pause. It ends
with another tap, "fin del dictado" / "end dictation", 8 seconds without speech, or after
5 minutes.

Said alone, as a whole utterance, these edit instead of being typed:

| Español | English | Does |
|---|---|---|
| "nueva línea" | "new line" | a line break |
| "borra eso" | "delete that" | erases the last piece dictated |
| "punto" | "period" | a full stop |
| "envía" | "send" | presses Enter, which **sends** the message in a chat |

On the command key, "escribe …" / "write …" types what follows.

Chat apps and remote desktops get the text pasted, and your clipboard is put back
afterwards. If typing fails, the text is left on the clipboard and a notification says
so.

## Optional features

Each section turns on one thing. After editing `~/.config/orfeo/config.toml`, run
`orfeo config check`. A running daemon picks up a saved change by itself, except `[stt]`
and `[audio] source`, which need a restart:

```bash
systemctl --user restart orfeod
```

### A local LLM with Ollama

Each layer is separate; leave out the ones you do not want.

| Layer | Adds | Example |
|---|---|---|
| `slot` | commands in your own words; needed to reach most questions | "ábreme el navegador" |
| `agent` | answers, questions about selected text, requests of several steps | "what's 15% of 80?" |
| `text` | rewriting and translating what you dictated or selected | "hazlo más formal", "translate it to English" |
| `vision` | questions about the focused window (needs `grim`) | "what does this error mean" |

1. Install [Ollama](https://ollama.com) and start it. On Arch the package is `ollama`, or
   `ollama-cuda` for NVIDIA GPUs.

2. Pull a model:

   ```bash
   ollama pull gemma4
   ```

3. Add this to `config.toml`:

   ```toml
   [providers.ollama]
   kind = "ollama"
   base_url = "http://127.0.0.1:11434"
   trust = "local"
   num_ctx = 8192
   keep_alive = "30m"

   [layers.slot]
   provider = "ollama"
   model = "gemma4"

   [layers.agent]
   provider = "ollama"
   model = "gemma4"

   [layers.text]
   provider = "ollama"
   model = "gemma4"

   [layers.vision]
   provider = "ollama"
   model = "gemma4"
   ```

   Keep `num_ctx`: the prompt lists Orfeo's commands and can outgrow Ollama's default of
   4096 tokens, and then every request fails.

4. Test a question, which no fixed phrase covers:

   ```bash
   orfeo run "what's the capital of Australia?"
   ```

   You should see `answer  ask_general:` and the answer. `no match` means that the `slot`
   layer did not answer; the reason is in the terminal, or in `orfeo history` for things
   you said.

**Choosing a model.** The example names `gemma4` because it is the one most of Orfeo's
prompts were measured on. Early in development, on 28 phrases outside the templates, it
routed 27 correctly, against 23 for `qwen3:4b` and 18 for `llama3.2`, using 3.2 GB of
GPU memory. Orfeo's commands have changed since, so take that as a starting point. Any
model works if:

- it can answer in a JSON schema (Orfeo asks for structured output);
- it answers in a second or so once loaded (the `slot` layer waits 6 seconds at most);
- it fits in memory beside speech recognition and your other programs;
- for `vision`, `ollama show MODEL` lists `vision` among its capabilities.

Using one model for every layer keeps a single copy in memory. To compare models on a set
of requests without running anything:

```bash
orfeo plan eval evals/plans/smoke.yaml
```

Other local servers with an OpenAI-compatible API (llama-server, vLLM) work with
`kind = "openai"` and a `base_url` ending in `/v1`.

### Spoken answers

1. Install the `kokoro` extra, together with the ones you already have:

   ```bash
   mise exec -- uv sync --no-dev --extra cuda --extra kokoro
   ```

2. Add to `config.toml`:

   ```toml
   [tts]
   enabled = true
   ```

3. Restart the daemon, then ask for "estado del sistema" / "system status". You should
   hear the reply.

The voices are `ef_dora` for Spanish and `af_heart` for English. Kokoro runs on the same
device as speech recognition. On the GPU it holds 0.9 to 1.4 GB of memory; on the CPU a
sentence takes about a second to start. Press the push-to-talk key to cut an answer off,
and say "desactiva la voz" / "turn the voice off" to silence it.

<details>
<summary>Another Spanish voice: Phonon (non-commercial)</summary>

Phonon runs on the CPU and has 25 Spanish voices. Its runtime is permissively licensed,
but the model is CC BY-NC 4.0, for non-commercial use only, and Hugging Face asks you to
accept its terms.

1. Sign in to Hugging Face and accept the terms at
   <https://huggingface.co/gradium/phonon-40m-es>.
2. Install the extra beside the others, sign in, and pull the models:

   ```bash
   mise exec -- uv sync --no-dev --extra cuda --extra kokoro --extra phonon
   .venv/bin/hf auth login
   orfeo models pull phonon-40m-es phonon-voices
   ```

3. Name the voice, then restart the daemon:

   ```toml
   [tts]
   enabled = true
   voices = { es = "phonon:Nico", en = "af_heart" }
   ```

</details>

### Wake word

Off by default. The microphone is then listened to all the time, on your machine only.
The stock model hears "hey jarvis"; it is licensed for non-commercial use (CC BY-NC-SA
4.0), so you pull it by name:

```bash
orfeo models pull openwakeword-features wakeword-hey-jarvis
```

```toml
[wake_word]
enabled = true
```

Say "hey jarvis, abre firefox" in one breath. For about 4 seconds after a command you can
give another without the wake word. "Deja de escuchar" / "stop listening" turns it off,
and is remembered. It pauses while another app records from a microphone.

- **It misses you or wakes by itself:** record yourself as in
  [step 5](#5-download-the-speech-models), run `orfeo wakeword score FILE.wav`, and set
  `threshold` (0.5 by default) below the score you get.
- **Your speakers wake it:** `contrib/pipewire/orfeo-echo-cancel.conf` sets up an
  echo-cancelled microphone; its header has the steps.
- **To say "Orfeo" instead**, train a model with `contrib/wakeword-training/` and give its
  path as `model`. The stock model does not know that word.

### DankMaterialShell plugin

With DankMaterialShell 2.2 or newer, the plugin shows the microphone state in the bar,
what was heard and done, long answers in a panel, and a searchable list of phrases. While
it is connected, Orfeo sends no notifications.

```bash
mise run dms-plugin-install
```

Enable "Orfeo" in DMS Settings → Plugins, then add its widget to the bar.

### Desktop app

A window for a typed chat, your to-dos, and the settings of models, providers and
plugins. It needs GTK 4 and libadwaita. PyGObject is compiled during installation, so it
also needs a compiler and development files. On Arch:

```bash
sudo pacman -S --needed gtk4 libadwaita base-devel gobject-introspection cairo
mise exec -- uv sync --no-dev --extra cuda --extra app
orfeo app
```

Name your other extras in the `uv sync` line too. The app talks to the daemon, which must
be running. What you change in it is written to `~/.config/orfeo/conf.d/90-ui.toml`,
whose values win over `config.toml`; your own file is never modified.

To have it in your launcher, and to open it by voice ("abre Orfeo" / "open Orfeo"),
install its desktop entry and restart the daemon, which reads the installed apps once:

```bash
cp contrib/app/dev.orfeo.App.desktop ~/.local/share/applications/
systemctl --user restart orfeod
```

With the app focused, "pulsa Modelos" / "click Models" opens a section of its sidebar by
the name it shows; this needs the `gui` extra below.

`orfeo app --bar` opens a small bar to type a command into. The binding for it is at the
end of `contrib/hyprland/orfeo.lua`, commented out.

### On-screen controls

"Señala Guardar" / "point at Save" and "pulsa Guardar" / "click Save" find controls by
name through the accessibility bus. Install the `gui` extra beside your others, with the
same packages as the desktop app plus `at-spi2-core`, and restart the daemon. Showing the
pointer needs the DankMaterialShell plugin.

Many apps publish their controls only if accessibility was on when they started. The Lua
file from [step 7](#7-bind-the-push-to-talk-keys) turns it on at login, so log out and in
once.

### Data plugins

| Plugin | Answers | Needs |
|---|---|---|
| [weather](../contrib/plugins/weather/README.md) | "will it rain tomorrow?" | nothing |
| [currency](../contrib/plugins/currency/README.md) | "convert 100 dollars to euros" | nothing |
| [stocks](../contrib/plugins/stocks/README.md) | "how did Apple close?" | a free Twelve Data key |
| [mailspring](../contrib/plugins/mailspring/README.md) | "do I have unread mail?" | the Mailspring app |
| [demeteo](../contrib/plugins/demeteo/README.md) | "what features are running in Demeteo?" | the [Demeteo](https://github.com/stevenyepes/demeteo) app |

The first three run with the `python3` on your `PATH`, which must be 3.14. All but
`demeteo` ask services on the internet, so for those you also allow plugins to reach the
cloud. For the weather:

```toml
[plugins]
enabled = ["~/orfeo/contrib/plugins/weather"]   # your checkout

[plugins.config.weather]
home = "Madrid"        # the place when you name none
country_code = "ES"    # places are looked up in this country first

[privacy.max_trust]
plugin = "cloud"
```

```bash
orfeo match "¿qué tiempo hace?"
```

You should see a `reply` line with the weather. `max_trust.plugin` covers every plugin
you enable. A plugin is a program that runs with your permissions: enable only ones you
trust.

To have questions answered from a web search, run your own search engine as
[contrib/searxng](../contrib/searxng/README.md) describes.

### Cloud providers and privacy caps

Every provider declares a `trust`: `local` (this machine), `lan` or `cloud`. Every kind of
data has a cap, `local` by default. A layer whose provider is past the cap of any data it
is sent makes the config invalid, so nothing leaves your machine until you name it here:

| `[privacy.max_trust]` key | What it covers | Sent by |
|---|---|---|
| `transcript` | what you say | every layer except `reader`; a remote voice, what it says |
| `clipboard` | the text you selected | `agent`, `text` |
| `desktop` | window titles, what is playing, tool results | `agent` |
| `screenshot` | what is on screen | `vision`, `agent`; `slot` is told field names only if allowed |
| `search` | web lookups and their results | the search engine, `agent` |
| `plugin` | what plugins send to their services | plugins |
| `session` | voice sessions with Claude Code | the coding agent |

The layer that reads your mail (`reader`) is always local, whatever you allow.

This sends only what you say, and only when the fixed phrases do not cover it:

```toml
[privacy.max_trust]
transcript = "cloud"

[providers.openrouter]
kind = "openai"
base_url = "https://openrouter.ai/api/v1"
trust = "cloud"
api_key = "secret:provider=openrouter"

[layers.slot]
provider = "openrouter"
model = "MODEL_ID"
```

A key is never written in the config. Store it in your keyring; the command asks for it:

```bash
secret-tool store --label="Orfeo: openrouter" provider openrouter
```

`api_key = "env:NAME"` reads an environment variable instead, which the service must have.
A cloud `agent` needs five caps raised: `transcript`, `clipboard`, `desktop`,
`screenshot` and `search`. For the Claude API, use `kind = "anthropic"` and
`base_url = "https://api.anthropic.com/v1"`.

A web search ("search for …") opens your browser on Google, whatever the caps say; set
another engine with `[web] search_url`.

## What Orfeo stores, and how to delete it

Audio is never saved. Dictated text is not written to the history. The text of your
**commands and questions** is, on your machine only:

| Path | Holds |
|---|---|
| `~/.local/state/orfeo/history.jsonl` | the last 1000 commands heard and what they did |
| `~/.local/state/orfeo/misroutes.jsonl` | commands you marked with "eso no" / "that's wrong" |
| `~/.local/state/orfeo/picks.jsonl` | which option you chose when asked |
| `~/.local/state/orfeo/timers.json` | running timers |
| `~/.local/state/orfeo/state.toml` | the active profile, and the voice, sound and wake word switches |
| `~/.local/state/orfeo/conversations.db` | titles and summaries of voice sessions with Claude Code |
| `~/.local/share/orfeo/todos.db` | your to-dos |
| `~/.local/share/orfeo/memory.db` | the last 1000 multi-step requests, and choices remembered per site |
| `~/.local/share/orfeo/models/` | the speech models |
| `~/.cache/orfeo/sounds/` | the generated tones |
| `~/.config/orfeo/` | your settings |

If you set `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME` or `XDG_CONFIG_HOME`, look
there instead. The service's messages are in the systemd journal.

To delete what Orfeo has recorded, and keep your to-dos, models and settings:

```bash
systemctl --user stop orfeod
rm -r ~/.local/state/orfeo
rm -f ~/.local/share/orfeo/memory.db*
systemctl --user start orfeod
```

This also deletes running timers.

## Other desktops

Only Hyprland is supported. On another Wayland compositor:

- Windows, workspaces, tabs, questions about the screen and on-screen controls fail,
  because they go through `hyprctl`. So does "open firefox", which first looks for an open
  window; "open a new window of firefox" does not look.
- There are no key bindings. Bind the commands in `contrib/hyprland/orfeo.conf` yourself:
  one on key press, one on release. If your compositor cannot bind a release, bind
  `orfeo latch` for hands-free dictation.
- Dictation works only if the compositor lets `wtype` type. Otherwise the text is left on
  the clipboard.
- Volume, media, timers, to-dos and answers do not depend on the compositor.

None of this is tested. X11 is not supported.

## Troubleshooting

Start with these three. The last one asks the running daemon for its state; look for
`"audio"` and `"audio_error"`:

```bash
orfeo config check
journalctl --user -u orfeod -n 50
printf '{"cmd":"status"}\n' | socat - UNIX-CONNECT:"$XDG_RUNTIME_DIR/orfeo/orfeo.sock"
```

### The daemon does not start

| Message | Do this |
|---|---|
| `another Orfeo daemon is already listening on …` | One is running, probably the service: `systemctl --user stop orfeod` |
| `XDG_RUNTIME_DIR is not set` | Start it from your graphical session, not through `sudo` or `su` |
| a list of lines with config keys | Fix each one; `orfeo config check` prints the same list |

### `speech did not load`

| Message | Do this |
|---|---|
| `speech model … is missing …` | Run the `orfeo models pull` command the message names |
| `speech needs onnxruntime` | Repeat `uv sync` with `--extra cuda` or `--extra cpu` |
| errors that name CUDA or cuDNN | Check that `nvidia-smi` works and shows CUDA 13; otherwise use the `cpu` extra and `device = "cpu"` |
| `microphone: pw-record: program not found` | Install PipeWire's tools (Arch: `pipewire-audio`) |
| `microphone stopped: nothing to record from` | No microphone is connected: `wpctl status` lists none under Sources. Connect one; Orfeo finds it at the next key press or status request |

### Nothing happens when I press the key

1. Is the daemon there? `orfeo profile` lists the profiles, or says
   `the daemon is not running`.
2. Does it answer? `orfeo latch` should start dictation. `audio is still loading` means
   wait a few seconds; `audio failed: …` gives the reason.
3. Did Hyprland load the bindings? Run `hyprctl binds | grep Orfeo` and
   `hyprctl configerrors`.
4. Is it the right key? Check its number with `wev`.
5. Is `socat` installed? The bindings use it, and fail without a message.

### It hears me wrong, or not at all

- `orfeo history` shows the text of every command. A notification "No entendí" shows it
  too.
- Nothing recorded at all: Orfeo uses the default microphone when it starts. Check it with
  `wpctl status`. To use another, set its node name and restart:

  ```toml
  [audio]
  source = "NODE_NAME"
  ```

- The text is right but nothing matches: compare it with `orfeo help`, or add a
  [local LLM](#a-local-llm-with-ollama).

### It heard me, but the action failed

`orfeo history` gives the reason.

| Message | Do this |
|---|---|
| `…: program not found` | Install the program; the tables in [step 1](#1-check-the-requirements) say which package has it |
| an error from `hyprctl` | Check for Hyprland 0.57 or newer with a Lua config; for the service, see [below](#the-service) |
| `no agent model: set [layers.agent]` | That request needs the [agent layer](#a-local-llm-with-ollama) |
| `no text model: …` or `no vision model: …` | The same, for `[layers.text]` or `[layers.vision]` |
| `no web lookups: set [layers.agent] and [search]` | Set up [a search engine](../contrib/searxng/README.md) |
| `notes are off: set [notes] vault in config.toml` | Give notes a directory, as in the example config |
| `slot LLM: …` | The model failed. Check that Ollama runs, that the model is pulled, and `num_ctx` |

An app that is not found: Orfeo reads the installed `.desktop` files. After installing an
app, restart the daemon.

### No sound or no voice

- `earcons` must be `true` in `orfeo config check`; "activa los sonidos" / "turn the
  sounds on" turns them back on.
- `kokoro needs espeak-ng`: install the `kokoro` extra beside your others.
- `voice not loaded` in the log gives any other reason.

### The service

The service needs your session's environment. Check it, and that the session is known to
systemd:

```bash
systemctl --user show-environment | grep HYPRLAND_INSTANCE_SIGNATURE
systemctl --user is-active graphical-session.target
```

You should see the variable, and `active`. Hyprland 0.57 does both when it starts. If
yours does not, add this to `hyprland.lua`, then log out and in:

```lua
hl.on("hyprland.start", function()
    hl.exec_cmd("dbus-update-activation-environment --systemd HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY XDG_CURRENT_DESKTOP && systemctl --user restart orfeod")
end)
```

If the unit says that `.venv/bin/orfeo` does not exist, you moved the checkout. Run
`mise run service-install` again from its new place, and repeat the `ln -s` of
[step 2](#2-install-orfeo).

## Update

From the checkout, with the same extras you installed:

```bash
git pull
mise install
mise exec -- uv sync --no-dev --extra cuda --extra kokoro
orfeo models pull
orfeo config check
systemctl --user restart orfeod
```

Your key bindings are a copy, so compare them with `contrib/hyprland/orfeo.lua` now and
then.

## Uninstall

1. From the checkout, remove the service:

   ```bash
   mise run service-uninstall
   ```

2. Remove `require("lua.orfeo")` from `hyprland.lua`, then the files outside the checkout:

   ```bash
   rm ~/.config/hypr/lua/orfeo.lua ~/.local/bin/orfeo
   rm -f ~/.config/dms/plugins/orfeo ~/.local/share/applications/dev.orfeo.App.desktop
   hyprctl reload
   ```

3. Delete Orfeo's data. **This removes your to-dos, settings and models for good:**

   ```bash
   rm -r ~/.config/orfeo ~/.local/state/orfeo ~/.local/share/orfeo ~/.cache/orfeo
   ```

4. If you stored API keys, remove each one, for example
   `secret-tool clear provider openrouter`.

5. Delete the checkout.

## Next

- `orfeo help` lists every phrase.
- [design.md](design.md) describes profiles, scenes, and every setting.
- [architecture.md](architecture.md) is where to start reading the code.
