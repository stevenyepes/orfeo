import QtQuick
import Quickshell
import Quickshell.Io
import qs.Common
import qs.Services

// One per shell: owns the connection to orfeod, the state the bar pills show, and the
// OSD. The bar widgets read this instance; they never talk to the socket themselves.
Item {
    id: root

    property string pluginId: "orfeo"
    property var pluginService: null
    property var popoutService: null
    // The plugin's `socket` setting: another socket than orfeod's, as the fake event
    // source's; unset or "" is orfeod's. Read from plugin_settings.json as it is now,
    // else from what DMS read of it at start.
    readonly property string socket: _filedSettings !== null ? String(_filedSettings.socket || "") : pluginService ? String(pluginService.loadPluginData(pluginId, "socket", "") || "") : ""
    // This plugin's settings as the file last parsed; null with no file read.
    property var _filedSettings: null

    // DMS reads plugin_settings.json once, at start: its watcher on the file never
    // reloads it, so an edit made outside DMS went unseen until `dms restart`.
    FileView {
        id: settingsFile

        path: SettingsData.pluginSettingsPath || ""
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                root._filedSettings = JSON.parse(text() || "{}")[root.pluginId] || {};
            } catch (e) {
                // Caught mid-write: the last reading stands until the next change.
            }
        }
        onLoadFailed: root._filedSettings = null
    }

    readonly property bool connected: client.linked
    readonly property bool subscribed: client.subscribed
    readonly property bool uiAccepted: client.uiAccepted

    property string audio: "off"
    property string audioError: ""
    property int catalog: 0
    property real uptime: 0

    // The wake word (M6): off, loading, asleep, listening, hearing, following, paused
    // (another app records from a microphone, D-109) or failed.
    property string wakeWord: "off"
    property string wakeError: ""
    property var wakePausedBy: []
    property string profile: "default"
    // The auto-rule's profile is the one in force (D-117).
    property bool profileAuto: false
    // The intent «deshaz» would undo now, from `status`; "" when nothing would.
    property string undoable: ""
    // The microphone's source (D-142): `[audio] source` as configured, and the one it
    // records from once seen; "" while unknown. They differ when PipeWire fell back to
    // the default source, and then nothing cancels the echo.
    property string source: ""
    property string sourceInUse: ""
    // Answers said aloud and earcons, as in force (D-142); `soundsForced` when
    // orfeod --sounds / --no-sounds pinned them, which a spoken switch cannot change.
    property bool voice: false
    property string voiceError: ""
    property bool sounds: false
    property bool soundsForced: false
    // The scenes in force, each with the first way it is said, and the one applied
    // last while its profile is still in force ("" when none).
    property var scenes: []
    property var scenePhrases: ({})
    property string scene: ""
    // The model layers in force (D-072): {"slot": {"model", "trust", "fallback"?}, …}; a
    // layer that is off is absent. The bar's mark follows each layer's own provider; a
    // fallback (D-095) shows on the event it answered.
    property var layers: ({})
    readonly property bool remote: Object.keys(layers).some(k => layers[k].trust !== "local")
    readonly property bool cloud: Object.keys(layers).some(k => layers[k].trust === "cloud")

    // What the newest press is doing: idle, listening, transcribing or thinking.
    property string phase: "idle"
    // Woken by the wake phrase alone: "Te escucho…" stays up through the follow-up window.
    property bool _waitingForOrder: false
    property string listenMode: "command"
    property string lastHeard: ""
    // Latched dictation (D-064): on from `latched` until `unlatched`, whatever the
    // segments in between are doing.
    property bool latched: false
    property real _latchChanged: 0

    property bool pendingActive: false
    // "confirm" for a red action, "choice" for two readings to pick from (D-069),
    // "approve" for a voice session's tool call held for «confirmo» (D-137).
    property string pendingKind: "confirm"
    // The session whose tool call is held, by its pet and name (D-172).
    property string pendingSession: ""
    property string pendingIntent: ""
    property string pendingAction: ""
    property real pendingTotal: 0
    property real pendingDeadline: 0
    property real pendingLeft: 0
    property real _pendingSince: 0

    // The agent's plan under way (D-116): one row per step, shown in the OSD until
    // the plan ends; the OSD's wipe clears it with the rest.
    property var planSteps: []
    property bool planning: false
    property string planLang: "es"
    // How many steps the plan took, once `plan_done` says (0 while it runs).
    property int planTotal: 0

    // The microphone's level while Orfeo listens (D-139): the newest `levelBars` levels,
    // 0 to 1, from `level` events, which a daemon sends only to a UI. Empty until the
    // first one comes, so an older daemon's OSD falls back to the pulsing badge.
    readonly property int levelBars: 28
    property var micLevels: []
    // Orfeo is saying something aloud (`speaking`, D-096).
    property bool speaking: false
    // The layer at work while Orfeo thinks (D-143): the newest `thinking` event's
    // `layer` (slot, agent, vision, text, search, session) and its `trust`, a UI-only
    // event; empty until one comes for the utterance or clip under way.
    property string thinkingLayer: ""
    property string thinkingTrust: ""

    // The voice sessions running (D-171): one {id, name, pet, auto, state, focused} each,
    // state working, idle, waiting or unread; from the `sessions` event and `status`.
    property var sessions: []

    // Each MCP plugin that needs a sign-in (D-204), with the command that signs in:
    // from `status.mcp_sign_in` and the `sign_in_needed` event.
    property var signInNeeded: ({})

    property var history: []
    property var help: ({})
    property string helpError: ""
    property string helpLang: "es"

    // The OSD's content. Dictated text only ever lives here, and is wiped once the OSD
    // has faded out.
    property var osd: ({})
    property string osdScreen: ""

    // A long answer (D-094): open in the panel until dismissed, then wiped, as the OSD's
    // content is.
    property var panel: ({})
    property bool panelOpen: false

    // The newest listing (D-201), as its `answered` or a later `listing` event carried
    // it: {id, intent, count, panel, sections, items}, each item numbered with its
    // `pick` and its actions' `take`, the phrases a press sends. null until one comes.
    property var listing: null
    // The number of the listing's item picked or acted on last (`focused`); 0 for none.
    property int listingFocus: 0
    // What the last action from the list card did, shown on it beside «deshaz» when it
    // can be undone: {text, undo}; null for nothing. A to-do typed in the list panel
    // adds `typed`, its id, while the panel's «Deshacer» may still forget it (D-201).
    property var listingDone: null
    // The listing in the list panel (D-201), open until Esc, a click outside, its close
    // button or "cierra la lista"; the panel reads `listing` itself, so a later
    // `listing` or `focused` event refreshes it.
    property bool listPanelOpen: false
    // The list card stays up this long after it was shown or used, and while hovered.
    readonly property int listCardMs: 30000
    property bool osdHovered: false
    // The list card as its listing's answer showed it, to show it again on a pick.
    property var _listSpec: null

    // The controls `point_at` found on screen (D-220): {label, boxes}, each box {n, x, y,
    // width, height} in the compositor's layout pixels; null when none is drawn. A
    // ring is drawn round each until `pointedTimer` ends.
    property var pointed: null

    // The pointed boxes that fall on `screen` ({x, y, width, height}, as Quickshell
    // gives a screen's place in the layout), in its own coordinates, numbered when
    // there are several.
    function pointedOn(screen) {
        if (!pointed || !screen)
            return [];
        const several = pointed.boxes.length > 1;
        return pointed.boxes.filter(b => b.x < screen.x + screen.width && b.x + b.width > screen.x && b.y < screen.y + screen.height && b.y + b.height > screen.y).map(b => ({
                    "n": several ? b.n : 0,
                    "x": b.x - screen.x,
                    "y": b.y - screen.y,
                    "width": b.width,
                    "height": b.height
                }));
    }

    function _pointed(e) {
        const boxes = _list(e.boxes).filter(b => b && Array.isArray(b.box) && b.box.length === 4 && b.box[2] > 0 && b.box[3] > 0).map(b => ({
                    "n": b.n,
                    "x": b.box[0],
                    "y": b.box[1],
                    "width": b.box[2],
                    "height": b.box[3]
                }));
        pointed = boxes.length ? {
            "label": e.label || "",
            "boxes": boxes
        } : null;
        if (pointed) {
            pointedTimer.interval = Math.max(1, e.seconds || 4) * 1000;
            pointedTimer.restart();
        }
    }

    Timer {
        id: pointedTimer
        onTriggered: root.pointed = null
    }

    signal osdShow
    signal osdHide
    // «Ver los N» or «muéstralos todos» (D-201): the listing for the panel to open.
    signal listPanel(var listing)

    readonly property var _results: ["ran", "handled", "refused", "failed", "no_match", "confirmed", "cancelled", "expired", "undone", "pending", "choice", "answered", "plan_done", "allowed", "denied"]

    OrfeoClient {
        id: client
        socket: root.socket

        onRequestsUp: {
            root.refreshStatus();
            root.refreshHistory();
            root.refreshHelp();
        }
        onEventsDown: root._resetPress()
        onEvent: message => root._onEvent(message)
    }

    function request(message, callback) {
        client.request(message, callback);
    }

    function refreshStatus() {
        client.request({ "cmd": "status" }, reply => {
            if (!reply.ok)
                return;
            root.audio = reply.audio || "off";
            root.audioError = reply.audio_error || "";
            root.catalog = reply.catalog || 0;
            root.uptime = reply.uptime || 0;
            root.wakeWord = reply.wake_word || "off";
            root.wakeError = reply.wake_error || "";
            root.wakePausedBy = reply.wake_paused_by || [];
            root.profile = reply.profile || "default";
            root.profileAuto = reply.profile_auto === true;
            root.undoable = reply.undo || "";
            root.source = reply.source || "";
            root.sourceInUse = reply.source_in_use || "";
            root.voice = reply.voice === true;
            root.voiceError = reply.voice_error || "";
            root.sounds = reply.sounds === true;
            root.soundsForced = reply.sounds_forced === true;
            root.scenes = reply.scenes || [];
            root.scenePhrases = reply.scene_phrases || {};
            root.scene = reply.scene || "";
            root.layers = reply.layers || {};
            root.sessions = root._list(reply.sessions);
            root._signInFromStatus(reply.mcp_sign_in || {});
            root._latchFromStatus(reply.mode === "latched");
            if (reply.audio === "listening" && root.phase === "idle" && reply.mode !== "latched") {
                root.listenMode = reply.mode || "command";
                root.phase = "listening";
            }
            if (reply.state === "pending" && reply.pending) {
                if (!root.pendingActive || root.pendingIntent !== reply.pending.intent)
                    root._startPending(reply.pending.intent, reply.pending.action || "", reply.pending.seconds_left, reply.pending.kind || "confirm", null, { "lang": reply.pending.lang });
            } else if (root.pendingActive && Date.now() - root._pendingSince > 1500) {
                // `status` names no held tool call; a session waiting says one is.
                if (root.pendingKind !== "approve" || !root.sessions.some(s => s.state === "waiting"))
                    root._endPending();
            }
        });
    }

    function refreshHistory() {
        client.request({ "cmd": "history", "limit": 8 }, reply => {
            if (reply.ok && Array.isArray(reply.entries))
                root.history = reply.entries;
        });
    }

    function refreshHelp() {
        for (const lang of ["es", "en"]) {
            client.request({ "cmd": "help", "lang": lang }, reply => {
                if (reply.ok && Array.isArray(reply.intents)) {
                    const next = Object.assign({}, root.help);
                    next[lang] = reply.intents;
                    root.help = next;
                    root.helpError = "";
                } else if (!root.help[lang]) {
                    root.helpError = reply.error || "sin respuesta";
                }
            });
        }
    }

    // Says one of the catalog's own slotless intents (undo, misroute, the wake word's on
    // and off) as a transcript, in the cheat sheet's language unless `lang` names one:
    // the daemon routes, records and risk-checks it as if it had been spoken. False when
    // the cheat sheet has no phrase for it.
    function sayIntent(id, lang) {
        return _say(intentPhrase(id, lang));
    }

    function intentPhrase(id, lang) {
        const intents = help[lang || helpLang] || help.es || help.en || [];
        const found = intents.find(i => i.id === id);
        return found && found.phrases && found.phrases.length ? found.phrases[0] : "";
    }

    // Repeats the history entry heard at `at` (D-146), the newest included: the daemon
    // re-runs it as «repite» would the newest, its risk checked anew, and records it.
    function repeatEntry(at) {
        if (!at)
            return false;
        client.request({ "cmd": "repeat", "at": at }, reply => {
            root.refreshStatus();
            root.refreshHistory();
        });
        return true;
    }

    // A source of the answer panel's, opened as if "abre el enlace …" had been said:
    // the daemon's `open_link` decides, http and https only (D-127, D-141). False when
    // it is not such a link or the cheat sheet has no phrase to say it with.
    function openLink(url, lang) {
        const link = String(url || "");
        const phrase = intentPhrase("open_link", lang);
        if (!/^https?:\/\/\S+$/i.test(link) || phrase.indexOf("<url>") < 0)
            return false;
        return _say(phrase.replace("<url>", link));
    }

    // A scene, applied as if "modo trabajo" had been said: `scene_set`'s phrase with the
    // way the scene is said in its slot (D-142), as `openLink` puts a link in its own.
    function sayScene(name, lang) {
        const phrase = intentPhrase("scene_set", lang);
        const said = scenePhrases[name] || "";
        if (!said || phrase.indexOf("<scene>") < 0)
            return false;
        return _say(phrase.replace("<scene>", said));
    }

    // A click on a running session (D-171, D-172): the daemon focuses or closes it by
    // its id, as "cambia a la sesión de …" / "cierra la sesión de …" would.
    function focusSession(id) {
        client.request({ "cmd": "session_focus", "session": id }, reply => root.refreshStatus());
    }

    function closeSession(id) {
        client.request({ "cmd": "session_close", "session": id }, reply => root.refreshStatus());
    }

    // "Muestra la sesión", "activa el modo auto" and the like act on the focused session:
    // another one is focused first, then the phrase goes out as a button's (D-148).
    function sessionIntent(id, intent, lang) {
        const phrase = intentPhrase(intent, lang);
        if (!phrase)
            return false;
        if (sessions.some(s => s.id === id && s.focused))
            return _say(phrase);
        client.request({ "cmd": "session_focus", "session": id }, reply => {
            if (reply.ok)
                root._say(phrase);
            else
                root.refreshStatus();
        });
        return true;
    }

    function sessionState(state, lang) {
        const en = lang === "en";
        switch (state) {
        case "working":
            return en ? "working" : "trabajando";
        case "waiting":
            return en ? "waiting for «confirmo»" : "espera tu «confirmo»";
        case "unread":
            return en ? "answered, unheard" : "respondió, sin oír";
        default:
            return en ? "idle" : "en espera";
        }
    }

    function _sessionName(e) {
        return (e.pet ? e.pet + " " : "") + (e.session || "");
    }

    // Cuts the voice off as a cancelled press does (D-096). `ptt_cancel` also drops
    // clips not yet heard and stops a plan; neither is under way while an answer is said.
    function hush() {
        client.request({ "cmd": "ptt_cancel" }, reply => {});
    }

    // A listed item's row, an action's button, «Ver los N», «Deshacer»: each sends the
    // phrase the daemon gave for it (D-201), never one built here, with the id of the
    // listing it came from: its number then names that listing's item, past the window
    // words have, and a second press sent before the listing renumbered is refused.
    function sayListed(phrase) {
        return _say(phrase || "", listing ? listing.id : 0);
    }

    // A to-do typed in the list panel (D-201): sent as `todo_add`, never as a transcript,
    // so its words are only a title and run nothing; the daemon sends the to-do listing
    // again with it. `done(error)` gets "" once it is kept, else why not.
    function addTodo(title, done) {
        const text = (title || "").trim();
        if (!text)
            return false;
        const en = !!listing && listing.lang === "en";
        const request = { "cmd": "todo_add", "title": text, "lang": en ? "en" : "es" };
        if (listing)
            request.listing = listing.id;
        client.request(request, reply => {
            if (reply && reply.ok) {
                const kept = reply.title || text;
                listingDone = {
                    "text": en ? "Added: “" + kept + "”" : "Añadido: «" + kept + "»",
                    "item": "",
                    "undo": false,
                    "typed": reply.todo > 0 && reply.undo_seconds > 0 ? reply.todo : 0,
                    "title": kept
                };
                if (listingDone.typed) {
                    typedUndo.interval = reply.undo_seconds * 1000;
                    typedUndo.restart();
                }
                root.refreshStatus();
            }
            if (done)
                done(reply && reply.ok ? "" : (reply && reply.error) || (en ? "not added" : "no se añadió"));
        });
        return true;
    }

    // The list panel's «Deshacer» of the to-do it just typed (D-201): never "deshaz",
    // which takes back the last thing said, so it goes as `todo_undo` with that to-do's
    // id, and the daemon lists the to-dos again without it.
    function undoTyped() {
        const done = listingDone;
        if (!done || !done.typed)
            return false;
        const en = !!listing && listing.lang === "en";
        const request = { "cmd": "todo_undo", "todo": done.typed };
        if (listing)
            request.listing = listing.id;
        listingDone = Object.assign({}, done, { "typed": 0 });
        typedUndo.stop();
        client.request(request, reply => {
            const ok = !!reply && reply.ok;
            listingDone = {
                "text": ok ? (en ? "Removed: “" + done.title + "”" : "Quitado: «" + done.title + "»") : (en ? "Could not undo: “" + done.title + "”" : "No se pudo deshacer: «" + done.title + "»"),
                "item": "",
                "undo": false
            };
        });
        return true;
    }

    // A listing as the event carried it, every array in it a JS array; null when it has
    // no id, as one the session did not keep, which no number would reach.
    function _listing(body) {
        if (!body || !(body.id > 0))
            return null;
        return {
            "id": body.id,
            "intent": body.intent || "",
            "lang": body.lang === "en" ? "en" : "es",
            "count": body.count || 0,
            "seconds": body.seconds || 0,
            "panel": body.panel || "",
            "sections": _list(body.sections),
            "items": _list(body.items).map(item => Object.assign({}, item, {
                    "actions": _list(item.actions)
                }))
        };
    }

    // A result on the list card (D-201): a pick shows it, even gone, the `focused` that
    // follows highlighting the row; while it is up, an action on an item, or «deshaz»,
    // keeps it with a line saying what was done. False for anything else, which gets
    // its own card.
    function _onListResult(e) {
        if (e.event === "handled" && e.intent === "choose_option" && e.item && listing && (_listSpec || listPanelOpen)) {
            listingDone = null;
            if (!listPanelOpen)
                _show(_listSpec, listCardMs);
            else
                _clearThinking();
            return true;
        }
        if (!_listUp() && !listPanelOpen)
            return false;
        const en = listing ? listing.lang === "en" : osd.lang === "en";
        if (e.event === "undone") {
            listingDone = {
                "text": _undoneTitle(e, en),
                "item": "",
                "undo": false
            };
        } else if (!e.item) {
            return false;
        } else {
            listingDone = {
                "text": e.label ? capitalized(e.label) : (en ? "Done" : "Hecho"),
                "item": e.label && e.label.indexOf(e.item) >= 0 ? "" : e.item,
                "undo": e.undo === true
            };
        }
        if (_listUp())
            _renewList();
        else
            _clearThinking();
        return true;
    }

    // With the list panel open, the result goes to its status line: the "Pensando…" card
    // the press raised has no timeout and would otherwise stay up.
    function _clearThinking() {
        if (osd.kind === "thinking")
            _hide();
    }

    function _setListing(next) {
        if (!next || !listing || next.id !== listing.id) {
            listingFocus = 0;
            listingDone = null;
        }
        if (!next)
            _listSpec = null;
        listing = next;
    }

    function _listUp() {
        return osd.kind === "list" && hideTimer.running;
    }

    // The list card again, as it stands, for another while: a pick or an action on it
    // keeps it up rather than replacing it with a card of its own.
    function _renewList() {
        _show(osd, listCardMs);
    }

    // Every button's phrase goes out marked as one (D-148): a voice session with Claude
    // Code would otherwise take it as its next turn.
    function _say(phrase, listingId) {
        if (!phrase)
            return false;
        const request = { "cmd": "transcript", "text": phrase, "button": true };
        if (listingId > 0)
            request.listing = listingId;
        client.request(request, reply => {
            root.refreshStatus();
            root.refreshHistory();
        });
        return true;
    }

    // --- events ---------------------------------------------------------------------

    // "LLM" when a model layer, not a template, resolved or answered it; and how far the
    // text travelled when that layer's provider is not on this machine.
    function trustLabel(trust) {
        return trust === "cloud" ? "nube" : trust === "lan" ? "LAN" : "";
    }

    readonly property var _agentIntents: ["ask_general", "ask_detail", "ask_more", "ask_web"]

    function _badge(e) {
        // The agent model answered whether or not a template routed the question
        // (ask_detail, ask_more: D-094). The event names the provider that answered
        // (D-095): a fallback to the LAN is "LLM · LAN" though the layer's own provider
        // is local. Without it (an older daemon), the layer's own: a handler's reply
        // (now_playing) was routed by the slot model, like any other match.
        const agent = e.event === "answered" && _agentIntents.indexOf(e.intent) >= 0;
        if (e.layer !== "llm" && !agent)
            return {};
        const layer = layers[agent ? "agent" : "slot"];
        const where = trustLabel(e.trust || (layer ? layer.trust : ""));
        return { "badge": where ? "LLM · " + where : "LLM", "badgeRemote": !!where };
    }

    // The layer that answers a long answer: the vision model a screen's, the agent the rest.
    function _answerLayer(e) {
        return layers[e.intent === "ask_screen" ? "vision" : "agent"];
    }

    // Named only when the layer's own provider answered: a fallback's event says how far
    // it went (D-095), not which of its models stood in.
    function _answerModel(e) {
        const layer = _answerLayer(e);
        return layer && (!e.trust || e.trust === layer.trust) ? (layer.model || "") : "";
    }

    function _answerLayerTrust(e) {
        const layer = _answerLayer(e);
        return layer ? (layer.trust || "") : "";
    }

    function _onEvent(e) {
        // Neither the level nor the voice is a step of the conversation: both leave the
        // OSD, the phase and the follow-up window alone.
        if (e.event === "level") {
            _onLevel(e.levels);
            return;
        }
        if (e.event === "speaking") {
            speaking = e.state === "started";
            return;
        }
        if (e.event === "thinking") {
            thinkingLayer = e.layer || "";
            thinkingTrust = e.trust || "";
            return;
        }
        if (e.event === "listening" || e.event === "wake" || e.event === "transcribing" || e.event === "heard") {
            thinkingLayer = "";
            thinkingTrust = "";
        }
        if (e.event !== "addressed" && e.event !== "follow_up")
            _waitingForOrder = false;
        const badge = _badge(e);
        switch (e.event) {
        case "listening":
            listenMode = e.mode || "command";
            phase = "listening";
            lastHeard = "";
            micLevels = [];
            _show({
                "kind": "listening",
                "icon": listenMode === "dictation" ? "keyboard_voice" : "mic",
                "tone": listenMode === "dictation" ? "tertiary" : "primary",
                "title": listenMode === "dictation" ? "Dictando…" : "Escuchando…",
                "target": targetName(e.target),
                "busy": true
            }, 0);
            break;
        case "transcribing":
            if (e.mode === "latched" && latched) {
                // A segment: the latched OSD stays up until it is typed.
                phase = "transcribing";
                break;
            }
            listenMode = e.mode === "latched" ? "dictation" : (e.mode || listenMode);
            phase = "transcribing";
            _show({
                "kind": "thinking",
                "icon": "graphic_eq",
                "tone": listenMode === "dictation" ? "tertiary" : "primary",
                "title": "Transcribiendo…",
                "detail": e.limit ? "Se alcanzó el límite de %1 s".arg(e.limit) : "",
                "busy": true
            }, 0);
            break;
        case "heard":
            lastHeard = e.text || "";
            phase = "thinking";
            _show({
                "kind": "thinking",
                "icon": "psychology",
                "tone": "tertiary",
                "title": "Pensando…",
                "quote": lastHeard,
                "layers": true,
                "busy": true
            }, 0);
            break;
        case "silence":
            phase = "idle";
            if (latched) {
                _showLatched();
                break;
            }
            _show({ "icon": "mic_off", "tone": "neutral", "title": "No oí nada" }, 2000);
            break;
        case "unheard":
            phase = "idle";
            _show({ "icon": "error", "tone": "error", "title": "No se pudo transcribir", "detail": e.detail || "" }, 5000);
            break;
        case "ran":
        case "handled":
        case "undone":
            phase = "idle";
            if (e.event === "handled" && e.intent === "list_panel") {
                _hide();
                const all = _listing(e.panel ? e.panel.listing : null);
                if (all) {
                    _setListing(all);
                    listPanel(all);
                    _openListPanel();
                }
                break;
            }
            if (_onListResult(e))
                break;
            if (e.event === "handled" && e.intent === "answer_close") {
                closePanel();
                closeListPanel();
                _hide();
                break;
            }
            // "Muestra las fuentes" (D-147): the last web answer, which the OSD showed
            // with its sources only counted, opens in the panel as that answer.
            if (e.event === "handled" && e.intent === "answer_sources" && e.panel) {
                _hide();
                _openWebPanel(e.panel);
                break;
            }
            // "¿Qué puedo decir?" said in English opens the cheat sheet in English.
            if (e.event === "handled" && e.intent === "help" && (e.lang === "es" || e.lang === "en"))
                helpLang = e.lang;
            _show(Object.assign({
                "kind": "done",
                "icon": e.event === "undone" ? "undo" : "check",
                "tone": "success",
                "title": e.event === "undone" ? _undoneTitle(e, e.lang === "en") : e.label ? capitalized(e.label) : (e.lang === "en" ? "Done" : "Hecho"),
                "quote": lastHeard,
                "note": e.note || e.warning || "",
                "item": _itemBeside(e),
                "undo": e.undo === true && e.event !== "undone"
            }, badge), e.undo === true ? 5000 : 3500);
            break;
        case "turned":
            // Sent to the voice session as its next turn (D-137); the answer comes
            // later, as its own `answered`.
            phase = "idle";
            _show({
                "kind": "done",
                "icon": "send",
                "pet": e.pet || "",
                "tone": "primary",
                "title": "Enviado a Claude",
                "quote": lastHeard,
                "detail": _sessionName(e)
            }, 3000);
            break;
        case "sessions":
            sessions = _list(e.sessions);
            break;
        case "approving":
            // A session's tool call, or Claude's question, held for «confirmo» or a
            // number (D-137, D-168); a background session's names itself (D-169).
            _startPending(e.tool || "", e.detail || "", e.seconds_left, "approve", {}, {
                "pet": e.pet || "",
                "session": _sessionName(e),
                "question": _approvingTitle(e),
                "answers": _list(e.options).length ? _list(e.options).map((o, i) => "«" + (i + 1) + "»") : ["«confirmo»", "«no»"]
            });
            break;
        case "allowed":
        case "denied":
            phase = "idle";
            if (pendingKind === "approve")
                _endPending();
            _show({
                "kind": "done",
                "icon": e.event === "allowed" ? "check" : "block",
                "pet": e.pet || "",
                "tone": e.event === "allowed" ? "success" : "neutral",
                "title": (e.event === "allowed" ? "Permitido" : "Negado") + (e.tool ? " · " + e.tool : ""),
                "detail": _sessionName(e)
            }, 2500);
            break;
        case "answered":
            // ask_general (D-070), or a handler's reply (D-073): it stays up long
            // enough to read it. A long answer goes to the panel instead (D-094).
            phase = "idle";
            // A background session's answer (D-169) is kept unheard by the daemon: a card
            // says who finished, and the panel stays for the session in focus (D-172).
            // A question held on screen keeps the card; the badge's dot tells of it.
            if (e.background === true) {
                if (pendingActive)
                    break;
                _show({
                    "kind": "answer",
                    "icon": "terminal",
                    "pet": e.pet || "",
                    "tone": "primary",
                    "quote": _sessionName(e) + (e.lang === "en" ? " finished" : " terminó"),
                    "detail": _clip((e.answer || "").replace(/\s+/g, " ").trim()),
                    "lang": e.lang === "en" ? "en" : "es",
                    "badge": "Claude · nube",
                    "badgeRemote": true
                }, 8000);
                break;
            }
            const listed = _listing(e.listing);
            if (listed || e.listing)
                _setListing(listed);
            if (e.long) {
                _hide();
                // A voice session's answer (D-137) asks nothing the panel heard: its turn
                // went earlier, and lastHeard may be any later utterance.
                const session = e.intent === "session_open";
                _openPanel(Object.assign({
                    "intent": e.intent || "",
                    "question": session ? "" : (e.question || lastHeard),
                    "answer": e.answer || "",
                    "lang": e.lang === "en" ? "en" : "es",
                    "session": session ? (e.session || "") : "",
                    "pet": session ? (e.pet || "") : "",
                    "model": session ? "Claude" : _answerModel(e),
                    "trust": e.trust || _answerLayerTrust(e),
                    // "Cuéntame más" expands only what the agent model answered (D-094).
                    "more": _agentIntents.indexOf(e.intent) >= 0,
                    // What a web answer came from, {url, title} (D-127, D-144): listed here, never in the OSD.
                    "sources": _list(e.sources),
                    // The listing it numbered, whose panel phrase «Ver los N» sends
                    // while it is still the newest (D-201).
                    "listing": listed ? listed.id : 0
                }, badge));
                break;
            }
            // A listing's card (D-201): its first rows, each a press away from being
            // picked, the one picked with its actions under it.
            if (listed && listPanelOpen) {
                _hide();
                break;
            }
            if (listed) {
                _listSpec = Object.assign({
                    "kind": "list",
                    "listing": listed.id,
                    "icon": ({ "todo_list": "task_alt" })[e.intent] || "list",
                    "tone": "primary",
                    "quote": e.question || lastHeard,
                    "detail": e.answer || "",
                    "note": e.warning || "",
                    "lang": e.lang === "en" ? "en" : "es"
                }, badge);
                _show(_listSpec, listCardMs);
                break;
            }
            _show(Object.assign({
                "kind": "answer",
                "icon": ({ "now_playing": "music_note", "clipboard_read": "content_paste", "timer_status": "timer" })[e.intent] || "lightbulb",
                "tone": "primary",
                "title": e.lang === "en" ? "Answer" : "Respuesta",
                "quote": e.question || lastHeard,
                "detail": e.answer || "",
                "note": e.warning || "",
                "lang": e.lang === "en" ? "en" : "es",
                // "Cuéntame más" expands only what the agent model answered (D-094).
                "more": _agentIntents.indexOf(e.intent) >= 0,
                // A web answer's sources, counted, and the phrase that lists them (D-147).
                "sources": _list(e.sources).length,
                "sourcesPhrase": intentPhrase("answer_sources", e.lang === "en" ? "en" : "es"),
                "item": itemName(e.item)
            }, badge), Math.min(15000, Math.max(5000, (e.answer || "").length * 60)));
            break;
        case "pointed":
            _pointed(e);
            break;
        case "listing":
            // An action changed the open listing (D-201): to-dos listed again under a
            // new id, any other item marked in place under the same one.
            {
                const next = _listing(e.listing);
                if (next) {
                    // An action's re-list follows its result: the line saying what it
                    // did stays, about the item it did it to.
                    const done = listingDone;
                    _setListing(next);
                    listingDone = done;
                    if (_listUp())
                        _renewList();
                }
            }
            break;
        case "focused":
            if (listing && e.listing === listing.id) {
                listingFocus = e.n || 0;
                if (_listUp())
                    _renewList();
            }
            break;
        case "timer_fired":
            // A timer, reminder or to-do going off (D-085, D-200) comes unannounced,
            // maybe mid-press: it takes the OSD for a while but leaves the press's phase
            // alone.
            _show({
                "icon": e.kind === "todo" ? "task_alt" : e.kind === "reminder" ? "notifications_active" : "alarm",
                "tone": "warning",
                "title": e.title || (e.lang === "en" ? "Timer" : "Temporizador"),
                "detail": e.text || ""
            }, 12000);
            break;
        case "confirmed":
            phase = "idle";
            _endPending();
            if (_onListResult(e))
                break;
            _show(Object.assign({
                "kind": "done",
                "icon": "check",
                "tone": "success",
                "title": e.label ? capitalized(e.label) : "Confirmado" + (e.intent ? " · " + e.intent : ""),
                "detail": e.detail || "",
                "note": e.warning || "",
                "item": _itemBeside(e),
                "undo": e.undo === true
            }, badge), e.undo === true ? 5000 : 3500);
            break;
        case "refused":
            phase = "idle";
            _show(Object.assign({
                "icon": "block",
                "tone": "error",
                "title": "Rechazado" + (e.intent ? " · " + e.intent : ""),
                "quote": lastHeard,
                "detail": e.detail || ""
            }, badge), 5000);
            break;
        case "failed":
            phase = "idle";
            // The daemon's words for what went wrong (D-201); its `detail` is a note
            // for the history, in English.
            const failedEn = (e.lang || (listing ? listing.lang : "es")) === "en";
            _show(Object.assign({
                "icon": "error",
                "tone": "error",
                "title": failedEn ? "Couldn't" : "No se pudo",
                "quote": lastHeard,
                "detail": e.say || (failedEn ? "Couldn't do it · details in the history" : "No se pudo hacer · detalles en el historial"),
                "item": itemName(e.item)
            }, badge), 6000);
            break;
        case "no_match":
            phase = "idle";
            // A `detail` says a model was asked and failed: not a phrase it did not know.
            if (e.detail) {
                _show({
                    "icon": "error",
                    "tone": "error",
                    "title": "El modelo falló",
                    "quote": e.text || lastHeard,
                    "detail": e.detail.length > 160 ? e.detail.slice(0, 159) + "…" : e.detail
                }, 6000);
                break;
            }
            _show({
                "icon": "help",
                "tone": "warning",
                "title": "No entendí",
                "quote": e.text || lastHeard,
                "detail": "Di «¿qué puedo decir?» o abre la lista en la barra"
            }, 4000);
            break;
        case "pending":
            phase = "idle";
            // A step of a plan held for "confirmo" says which plan it belongs to; a held
            // look (D-123) is asked as its question.
            // Outside a plan only a red action is held (D-019): its card is the error's.
            // In one, a press that ends it says so in `risk` (D-249).
            // A manifest's `ask` is the question in words; the detail still states the call.
            if (e.look)
                _startPending(e.detail || "", e.plan || "", e.seconds_left, "confirm", badge, { "question": e.detail || "" });
            else
                _startPending(e.intent || "", e.plan ? e.plan + ": " + (e.detail || "") : (e.detail || ""), e.seconds_left, "confirm", badge, {
                    "question": e.ask || (e.label ? (e.lang === "en" ? "" : "¿") + capitalized(e.label) + "?" : ""),
                    "argv": _list(e.argv),
                    "detailIsArgv": e.detail_is_argv === true && !e.plan,
                    "lang": e.lang,
                    "red": !e.plan || e.risk === "red"
                });
            break;
        case "planning":
            phase = "thinking";
            planning = true;
            planLang = e.lang === "en" ? "en" : "es";
            planSteps = [];
            planTotal = 0;
            _showPlan(e.lang === "en" ? "Planning…" : "Planeando…", "primary", "checklist", "", true, 0);
            break;
        case "step":
            planSteps = planSteps.concat([e.kind === "look" ? _lookStep(e) : {
                    "index": e.index || planSteps.length + 1,
                    "intent": e.intent || "",
                    "label": e.label ? capitalized(e.label) : "",
                    "outcome": e.outcome || "ran",
                    "detail": e.detail || "",
                    "looked": e.looked === true
                }]);
            if (e.outcome !== "pending")
                _showPlan(osd.title || "Planeando…", "primary", "checklist", "", true, 0);
            break;
        case "plan_done":
            phase = "idle";
            planning = false;
            planTotal = typeof e.steps === "number" ? e.steps : planSteps.length;
            _endPending();
            _showPlan(_planTitle(e.reason, e.lang), _planTone(e.reason), e.reason === "done" ? "task_alt" : "checklist", e.say || e.detail || "", false, e.say ? Math.min(12000, Math.max(5000, e.say.length * 60)) : 5000);
            break;
        case "choice":
            phase = "idle";
            _startPending((e.options || []).join(" / "), e.detail || "", e.seconds_left, "choice", badge, { "lang": e.lang });
            break;
        case "cancelled":
            phase = "idle";
            _endPending();
            _show({ "icon": "cancel", "tone": "neutral", "title": "Cancelado" + (e.intent ? " · " + e.intent : "") }, 2500);
            break;
        case "expired":
            phase = "idle";
            _endPending();
            _show({ "icon": "timer_off", "tone": "neutral", "title": (e.kind === "choice" ? "Sin elegir" : "Sin confirmar") + ": no se hizo nada" + (e.intent ? " · " + e.intent : "") }, 3000);
            break;
        case "typed":
            phase = "idle";
            _onTyped(e);
            break;
        case "discarded":
            phase = "idle";
            _show({ "icon": "delete", "tone": "neutral", "title": "Descartado" }, 1500);
            break;
        case "tapped":
            // The first half of a double-tap, or a stray tap: nothing was heard.
            phase = "idle";
            if (latched)
                _showLatched();
            else
                _hide();
            break;
        case "latched":
            latched = true;
            _latchChanged = Date.now();
            phase = "idle";
            lastHeard = "";
            _showLatched();
            break;
        case "unlatched":
            latched = false;
            _latchChanged = Date.now();
            phase = "idle";
            _show({ "icon": "speech_to_text", "tone": "neutral", "title": "Dictado continuo terminado", "detail": _unlatchReason(e.reason) }, 2000);
            break;
        case "audio":
            audio = e.state || audio;
            audioError = e.state === "failed" ? (e.detail || "") : "";
            if (e.state === "failed")
                _show({ "icon": "mic_off", "tone": "error", "title": "Micrófono no disponible", "detail": audioError }, 6000);
            break;
        case "reloaded":
            catalog = e.catalog || catalog;
            profile = e.profile || profile;
            refreshHelp();
            // An edit of config.toml or conf.d was taken by itself (D-113): say so once.
            if (e.via === "watch")
                _show({ "icon": "settings", "tone": "neutral", "title": "Configuración recargada" }, 2000);
            break;
        case "sign_in_needed":
            _signInNeeded(e.plugin, e.command);
            break;
        case "reload_failed":
            _show({ "icon": "error", "tone": "error", "title": "Configuración no aplicada", "detail": (e.problems || []).join("\n") }, 8000);
            break;
        case "wake":
            wakeWord = "listening";
            listenMode = "command";
            phase = "listening";
            lastHeard = "";
            micLevels = [];
            _show({ "kind": "listening", "icon": "hearing", "tone": "primary", "title": "Te escucho…", "target": targetName(e.target), "busy": true }, 0);
            break;
        case "gave_up":
        case "unaddressed":
            // Woken by mistake, or not spoken to: nothing to show.
            wakeWord = "asleep";
            phase = "idle";
            _hide();
            break;
        case "addressed":
            // Only the wake phrase: the order comes next, inside the follow-up window.
            phase = "idle";
            _waitingForOrder = true;
            _show({ "icon": "hearing", "tone": "primary", "title": "Te escucho…", "detail": "Di la orden" }, 0);
            break;
        case "follow_up":
            wakeWord = e.open ? "following" : "asleep";
            if (_waitingForOrder) {
                if (e.open && e.seconds > 0) {
                    hideTimer.interval = e.seconds * 1000;
                    hideTimer.restart();
                } else {
                    _waitingForOrder = false;
                    _hide();
                }
            }
            break;
        case "wake_word":
            wakeWord = e.state || wakeWord;
            wakeError = e.state === "failed" ? (e.detail || "") : "";
            wakePausedBy = _list(e.paused_by);
            if (e.state === "paused")
                _show({ "icon": "hearing_disabled", "tone": "primary", "title": "Palabra de activación en pausa", "detail": wakePausedBy.join(", ") + " usa el micrófono" }, 3000);
            if (e.state === "failed")
                _show({ "icon": "hearing_disabled", "tone": "error", "title": "Palabra de activación no disponible", "detail": wakeError }, 6000);
            break;
        case "profile":
            profile = e.name || profile;
            _show({ "icon": "tune", "tone": "primary", "title": "Perfil · " + profile }, 2000);
            refreshStatus();
            break;
        case "voice":
            voice = e.enabled === true;
            voiceError = e.state === "failed" ? (e.detail || "") : "";
            if (e.state === "failed")
                _show({ "icon": "voice_over_off", "tone": "error", "title": "Voz no disponible", "detail": voiceError }, 6000);
            break;
        case "sounds":
            sounds = e.enabled === true;
            soundsForced = e.forced === true;
            break;
        case "error":
            phase = "idle";
            _show({ "icon": "error", "tone": "error", "title": "Error de Orfeo", "detail": e.detail || "" }, 6000);
            break;
        default:
            console.warn("orfeo: unknown event", e.event);
            return;
        }
        if (_results.indexOf(e.event) >= 0) {
            refreshHistory();
            refreshStatus();
        }
    }

    function _onTyped(e) {
        switch (e.outcome) {
        case "typed":
            if (e.key) {
                const what = e.send ? "Enviado" : e.key === "Return" ? "Nueva línea" : e.key === "BackSpace" ? "Borrado" : e.key;
                _show({ "icon": "keyboard", "tone": "tertiary", "title": what + (e.times > 1 ? " ×" + e.times : "") }, 1500);
            } else {
                _show({ "icon": "keyboard", "tone": "tertiary", "title": "Escrito", "quote": _clip(e.text || "") }, 2500);
            }
            break;
        case "copied":
            _show({
                "icon": "content_paste",
                "tone": "warning",
                "title": "No se pudo escribir: copiado al portapapeles",
                "quote": _clip(e.text || ""),
                "detail": e.detail || ""
            }, 5000);
            break;
        case "failed":
            _show({ "icon": "error", "tone": "error", "title": "No se pudo escribir", "detail": e.detail || "" }, 5000);
            break;
        case "nothing_to_erase":
            _show({ "icon": "backspace", "tone": "neutral", "title": "Nada que borrar" }, 2000);
            break;
        case "nothing_to_type":
            _show({ "icon": "keyboard", "tone": "neutral", "title": "Nada que escribir" }, 2000);
            break;
        }
    }

    // The focused window's class as a press or a wake starts (D-143), short enough for
    // the card: "org.mozilla.firefox" → "firefox", "kitty" stays. Shown only; an action
    // still reads the window when it runs.
    function targetName(windowClass) {
        if (!windowClass)
            return "";
        const parts = String(windowClass).split(".").filter(p => p.length > 0);
        return parts.length ? parts[parts.length - 1].toLowerCase() : "";
    }

    // The item an action was on (D-195), short enough for a chip beside the title, as
    // the window at a press is (D-143).
    function itemName(label) {
        const text = String(label || "");
        return text.length > 28 ? text.slice(0, 27) + "…" : text;
    }

    // The item's chip, unless the label already names it: the title would be cut short
    // to make room for the same words.
    function _itemBeside(e) {
        return e.label && e.item && e.label.indexOf(e.item) >= 0 ? "" : itemName(e.item);
    }

    // A plugin's sign-in ended and could not be renewed (D-204): said once on the OSD,
    // and again only once it was signed in and needs it anew.
    function _signInNeeded(plugin, command) {
        if (!plugin || signInNeeded[plugin])
            return;
        const next = Object.assign({}, signInNeeded);
        next[plugin] = command || "orfeo mcp login " + plugin;
        signInNeeded = next;
        const name = capitalized(plugin);
        _show({
            "icon": "login",
            "tone": "warning",
            "title": helpLang === "en" ? name + " needs you to sign in" : name + " necesita que inicies sesión",
            "detail": next[plugin]
        }, 10000);
    }

    function _signInFromStatus(found) {
        const kept = {};
        for (const plugin in signInNeeded) {
            if (found[plugin])
                kept[plugin] = signInNeeded[plugin];
        }
        signInNeeded = kept;
        for (const plugin in found)
            _signInNeeded(plugin, found[plugin]);
    }

    // What an undo did, in the daemon's words when it gave them (D-201), else the action
    // it undid.
    function _undoneTitle(e, en) {
        if (e.say)
            return e.say;
        return e.label ? (en ? "Undone: " : "Deshecho: ") + e.label : (en ? "Undone" : "Deshecho");
    }

    function capitalized(text) {
        return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
    }

    // An array inside an event has crossed OrfeoClient's `event` signal, which hands it
    // over as a list Array.isArray does not recognise: copy it into a JS array.
    function _list(value) {
        return value && typeof value.length === "number" && typeof value !== "string" ? Array.from(value) : [];
    }

    function _onLevel(levels) {
        const fresh = _list(levels);
        if (!fresh.length || phase !== "listening")
            return;
        const next = micLevels.concat(fresh.map(v => Math.max(0, Math.min(1, Number(v) || 0))));
        micLevels = next.length > levelBars ? next.slice(next.length - levelBars) : next;
    }

    function _showLatched() {
        _show({
            "icon": "speech_to_text",
            "tone": "tertiary",
            "title": "Dictado continuo",
            "detail": "Toca para terminar o di «fin del dictado»",
            "busy": true
        }, 0);
    }

    function _unlatchReason(reason) {
        switch (reason) {
        case "idle":
            return "Sin voz durante un rato";
        case "limit":
            return "Se alcanzó el límite de tiempo";
        case "phrase":
            return "«Fin del dictado»";
        case "cancel":
            return "Cancelado";
        case "error":
            return "Algo falló";
        default:
            return "";
        }
    }

    // Status may cross an event in flight: it only corrects a latch event missed a
    // while ago.
    function _latchFromStatus(on) {
        if (on === latched || Date.now() - _latchChanged < 1500)
            return;
        latched = on;
        if (phase !== "idle")
            return;
        if (on)
            _showLatched();
        else
            _hide();
    }

    function _showPlan(title, tone, icon, detail, busy, ms) {
        _show({
            "kind": "plan",
            "icon": icon,
            "tone": tone,
            "title": title,
            "quote": lastHeard,
            "detail": detail,
            "steps": planSteps,
            "busy": busy
        }, ms);
    }

    // A look (D-123), or a web lookup (D-127), is listed by what it looks at, never by what it read.
    function _lookStep(e) {
        const en = planLang === "en";
        let label;
        switch (e.target) {
        case "screen":
            label = en ? "looking at the screen" : "mirando la pantalla";
            break;
        case "web":
            label = en ? "searching the web" : "buscando en la web";
            break;
        case "controls":
            label = en ? "looking at the window's controls" : "mirando los controles de la ventana";
            break;
        default:
            label = en ? "reading the selection" : "leyendo lo seleccionado";
        }
        return {
            "index": "·",
            "intent": label,
            "outcome": e.outcome === "looked" ? "ran" : (e.outcome || "ran"),
            "detail": e.detail || ""
        };
    }

    function _planTitle(reason, lang) {
        const en = lang === "en";
        switch (reason) {
        case "done":
            return en ? "Plan done" : "Plan hecho";
        case "limit":
            return en ? "Plan stopped at its limit" : "Plan detenido en su límite";
        case "budget":
            return en ? "Plan out of time" : "Plan sin tiempo";
        case "cancelled":
            return en ? "Plan stopped" : "Plan detenido";
        case "denied":
            return en ? "Plan left there" : "Plan dejado ahí";
        case "refused":
            return en ? "Plan refused a step" : "Plan con un paso rechazado";
        case "cannot":
            return en ? "Couldn't be done" : "No se pudo";
        case "stuck":
            return en ? "Plan stuck" : "Plan atascado";
        default:
            return en ? "Plan failed" : "Plan fallido";
        }
    }

    function _planTone(reason) {
        switch (reason) {
        case "done":
        case "limit":
            return "success";
        case "cancelled":
        case "denied":
            return "neutral";
        default:
            return "error";
        }
    }

    function _clip(text) {
        return text.length > 160 ? text.slice(0, 157) + "…" : text;
    }

    // `extra` is what only the event says (D-139): `question` in words, the `argv` held,
    // and `red` for a red action's card. A pending learnt from `status` goes without.
    function _startPending(intent, action, secondsLeft, kind, badge, extra) {
        const more = extra || {};
        const choice = kind === "choice";
        const approve = kind === "approve";
        const en = more.lang === "en";
        const seconds = (typeof secondsLeft === "number" && secondsLeft > 0) ? secondsLeft : (choice ? 8 : approve ? 20 : 5);
        pendingKind = choice ? "choice" : approve ? "approve" : "confirm";
        pendingSession = more.session || "";
        pendingIntent = intent;
        pendingAction = action;
        pendingTotal = seconds;
        pendingDeadline = Date.now() + seconds * 1000;
        pendingLeft = seconds;
        _pendingSince = Date.now();
        pendingActive = true;
        const argv = more.argv || [];
        _show(Object.assign({
            "kind": choice ? "choice" : "confirm",
            "icon": choice ? "help" : more.red ? "warning" : approve ? "terminal" : "help",
            "pet": more.pet || "",
            "tone": more.red ? "error" : "warning",
            "lang": en ? "en" : "es",
            "title": choice ? (en ? "Which one?" : "¿Cuál?") : more.question || (en ? "Confirm?" : "¿Confirmas?") + (intent ? " · " + intent : ""),
            "quote": approve ? "" : lastHeard,
            // The argv box states what runs: a detail the daemon says only repeats it goes,
            // one that says more (a handler's summary, D-110; a plan's context) stays.
            "detail": argv.length && more.detailIsArgv ? "" : action,
            "argv": argv,
            "answers": more.answers || (en ? ["«confirm»", "«cancel»"] : ["«confirmo»", "«cancela»"]),
            "note": more.note || (choice ? (en ? "Say its number; «cancel» drops it" : "Di su número; «cancela» la deja") : en ? "Say «confirm» to do it or «cancel» to drop it" : "Di «confirmo» para hacerlo o «cancela» para dejarlo"),
            "countdown": true,
            "steps": planning ? planSteps : []
        }, badge || {}), 0);
    }

    // The held call's card: who asks for what, or Claude's question as asked.
    function _approvingTitle(e) {
        if (_list(e.options).length)
            return (e.pet ? e.pet + " " : "") + (e.lang === "en" ? "Claude asks" : "Claude pregunta");
        const who = e.background === true ? _sessionName(e) : "Claude";
        return e.lang === "en" ? who + " asks to use " + (e.tool || "a tool") : who + " pide permiso para usar " + (e.tool || "una herramienta");
    }

    function _endPending() {
        if (!pendingActive)
            return;
        pendingActive = false;
        pendingLeft = 0;
        if (osd.countdown)
            _hide();
    }

    function _resetPress() {
        phase = "idle";
        latched = false;
        planning = false;
        planSteps = [];
        pendingActive = false;
        pendingLeft = 0;
        _hide();
    }

    // --- OSD ------------------------------------------------------------------------

    // `ms` 0 keeps it up until the next event replaces it.
    function _show(spec, ms) {
        osd = spec;
        osdScreen = _targetScreen();
        wipeTimer.stop();
        if (ms > 0) {
            hideTimer.interval = ms;
            hideTimer.restart();
        } else {
            hideTimer.stop();
        }
        osdShow();
    }

    function _hide() {
        hideTimer.stop();
        osdHovered = false;
        osdHide();
        wipeTimer.restart();
    }

    // A web answer as its own `answered` event would have opened it (D-127, D-144),
    // badge and all: the agent model answered it, whatever routed the request. A
    // plugin's reply with sources (D-154) names no model and expands no further.
    function _openWebPanel(web) {
        const agent = _agentIntents.indexOf(web.intent || "ask_web") >= 0;
        _openPanel(Object.assign({
            "intent": web.intent || "ask_web",
            "question": web.question || "",
            "answer": web.answer || "",
            "lang": web.lang === "en" ? "en" : "es",
            "session": "",
            "model": agent ? _answerModel(web) : "",
            "trust": web.trust || (agent ? _answerLayerTrust(web) : ""),
            "more": agent,
            "sources": _list(web.sources)
        }, _badge(Object.assign({ "event": "answered" }, web))));
    }

    function _openPanel(spec) {
        closeListPanel();
        panelWipe.stop();
        panel = spec;
        panelOpen = true;
    }

    function closePanel() {
        if (!panelOpen)
            return;
        panelOpen = false;
        panelWipe.restart();
    }

    // The list panel and the answer panel are never open together.
    function _openListPanel() {
        if (!listing)
            return;
        closePanel();
        listPanelOpen = true;
    }

    function closeListPanel() {
        listPanelOpen = false;
    }

    function _targetScreen() {
        const screens = Quickshell.screens;
        const focused = CompositorService.getFocusedScreenName ? CompositorService.getFocusedScreenName() : "";
        for (let i = 0; i < screens.length; i++) {
            if (screens[i].name === focused)
                return focused;
        }
        return screens.length ? screens[0].name : "";
    }

    Timer {
        id: hideTimer
        repeat: false
        // While latched, a passing message gives way to the latched OSD again. The list
        // card waits for the pointer to leave it.
        onTriggered: {
            if (root.osd.kind === "list" && root.osdHovered)
                restart();
            else if (root.latched)
                root._showLatched();
            else
                root._hide();
        }
    }

    Timer {
        id: wipeTimer
        interval: 1000
        repeat: false
        onTriggered: {
            root.osd = ({});
            if (!root.planning)
                root.planSteps = [];
        }
    }

    // The typed to-do's undo window, as the daemon gave it: then «Deshacer» goes.
    Timer {
        id: typedUndo
        repeat: false
        onTriggered: {
            if (root.listingDone && root.listingDone.typed)
                root.listingDone = Object.assign({}, root.listingDone, { "typed": 0 });
        }
    }

    Timer {
        id: panelWipe
        interval: 1000
        repeat: false
        onTriggered: root.panel = ({})
    }

    Timer {
        interval: 100
        repeat: true
        running: root.pendingActive
        onTriggered: {
            root.pendingLeft = Math.max(0, (root.pendingDeadline - Date.now()) / 1000);
            // The daemon's `expired` is the truth; if it never arrives, ask.
            if (Date.now() > root.pendingDeadline + 2000) {
                root.pendingDeadline = Date.now() + 2000;
                root.refreshStatus();
            }
        }
    }

    // A press whose result never came (a lost event, or one this plugin does not know)
    // must not leave the pill busy. Listening may last the 30 s press cap; transcribing
    // takes well under a second, even on the CPU, and thinking too unless a question
    // waits for the agent model (8 s by default, D-070; a long answer up to 45 s, D-094).
    Timer {
        interval: root.phase === "listening" ? 40000 : root.phase === "thinking" ? 50000 : 10000
        repeat: false
        running: root.phase !== "idle"
        onTriggered: {
            root.phase = "idle";
            root._hide();
        }
    }

    Timer {
        interval: 5000
        repeat: true
        running: root.connected
        onTriggered: root.refreshStatus()
    }

    onConnectedChanged: {
        if (!connected) {
            _resetPress();
            closeListPanel();
            audio = "off";
        }
    }

    Variants {
        model: SettingsData.getFilteredScreens("osd")

        delegate: OrfeoOsd {
            orfeo: root
        }
    }

    Variants {
        model: Quickshell.screens

        delegate: OrfeoPointer {
            orfeo: root
        }
    }

    OrfeoAnswerPanel {
        orfeo: root
    }

    OrfeoListPanel {
        orfeo: root
    }
}
