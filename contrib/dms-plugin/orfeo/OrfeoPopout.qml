import QtQuick
import Quickshell.Wayland
import qs.Common
import qs.Widgets
import qs.DCommon.Widgets
import qs.Modules.Plugins

PopoutComponent {
    id: root

    property var orfeo: null
    property real availableHeight: 680

    readonly property string lang: orfeo ? orfeo.helpLang : "es"
    readonly property bool up: !!orfeo && orfeo.connected

    // 0: history, 1: what can I say.
    property int tab: 0
    // The scene picker under the toggles is open.
    property bool scenesOpen: false
    property string query: ""
    property real now: Date.now()

    // The window that had the focus before the popout took it: a layer surface leaves
    // no toplevel active, so the last one seen is kept.
    property string focusedApp: ""

    function t(es, en) {
        return lang === "en" ? en : es;
    }

    function capitalized(text) {
        return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
    }

    function noteFocus() {
        const active = ToplevelManager.activeToplevel;
        if (active && active.appId)
            focusedApp = active.appId;
    }

    Connections {
        target: ToplevelManager

        function onActiveToplevelChanged() {
            root.noteFocus();
        }
    }

    Component.onCompleted: {
        noteFocus();
        if (orfeo && orfeo.connected) {
            orfeo.refreshStatus();
            orfeo.refreshHistory();
            if (!orfeo.help.es || !orfeo.help.en)
                orfeo.refreshHelp();
        }
    }

    Timer {
        interval: 30000
        repeat: true
        running: root.visible
        onTriggered: root.now = Date.now()
    }

    // --- status ---------------------------------------------------------------------

    // The source the microphone records from differs from `[audio] source` (D-142):
    // PipeWire fell back to the default one, and nothing cancels the echo.
    readonly property bool sourceAstray: up && orfeo.source.length > 0 && orfeo.sourceInUse.length > 0 && orfeo.sourceInUse !== orfeo.source

    readonly property string sourceTip: {
        if (!up || !orfeo.source && !orfeo.sourceInUse)
            return "";
        const lines = [];
        if (orfeo.source)
            lines.push(t("Fuente configurada: ", "Configured source: ") + orfeo.source);
        if (orfeo.sourceInUse)
            lines.push(t("Graba de: ", "Recording from: ") + orfeo.sourceInUse);
        if (sourceAstray)
            lines.push(t("No es la configurada: ¿está cargada? Sin ella no se cancela el eco.", "Not the configured one: is it loaded? Without it, nothing cancels the echo."));
        return lines.join("\n");
    }

    readonly property var micState: {
        const o = orfeo;
        if (!up)
            return { "value": t("Sin conexión", "Offline"), "tone": Theme.surfaceVariantText, "sub": "" };
        if (sourceAstray && (o.audio === "ready" || o.audio === "listening"))
            return { "value": t("Otra fuente", "Other source"), "tone": Theme.warning, "sub": t("Graba de ", "Recording from ") + o.sourceInUse };
        if (o.latched)
            return { "value": t("Dictado continuo", "Latched dictation"), "tone": Theme.tertiary, "sub": t("Toca la tecla para terminar", "Tap the key to end it") };
        switch (o.audio) {
        case "ready":
            return { "value": t("Listo", "Ready"), "tone": Theme.success, "sub": o.speaking ? t("Orfeo está hablando", "Orfeo is speaking") : o.source ? t("Sin eco · ", "Echo-cancelled · ") + o.source : t("Mantén la tecla y habla", "Hold the key and talk") };
        case "listening":
            return { "value": t("Escuchando", "Listening"), "tone": Theme.primary, "sub": o.listenMode === "dictation" ? t("Dictado", "Dictation") : t("Una orden", "A command") };
        case "loading":
            return { "value": t("Cargando", "Loading"), "tone": Theme.tertiary, "sub": t("El modelo de voz", "The speech model") };
        case "failed":
            return { "value": t("Fallido", "Failed"), "tone": Theme.error, "sub": o.audioError || t("Sin detalle", "No detail") };
        default:
            return { "value": t("Sin audio", "No audio"), "tone": Theme.surfaceVariantText, "sub": t("orfeod sin micrófono", "orfeod without a microphone") };
        }
    }

    readonly property var wakeState: {
        const o = orfeo;
        if (!up)
            return { "value": "—", "tone": Theme.surfaceVariantText, "sub": "" };
        switch (o.wakeWord) {
        case "off":
            return { "value": t("Apagada", "Off"), "tone": Theme.surfaceVariantText, "sub": t("Solo con la tecla", "Push-to-talk only") };
        case "loading":
            return { "value": t("Cargando", "Loading"), "tone": Theme.tertiary, "sub": t("El detector", "The detector") };
        case "paused":
            {
                const apps = o.wakePausedBy || [];
                const many = apps.length > 1;
                return {
                    "value": t("En pausa", "Paused"),
                    "tone": Theme.warning,
                    "sub": apps.length ? apps.join(", ") + t(many ? " usan el micrófono" : " usa el micrófono", many ? " are using the mic" : " is using the mic") : t("Otra app graba", "Another app is recording")
                };
            }
        case "failed":
            return { "value": t("Fallida", "Failed"), "tone": Theme.error, "sub": o.wakeError || t("Sin detalle", "No detail") };
        case "listening":
        case "hearing":
        case "following":
            return { "value": t("Te escucho", "Listening"), "tone": Theme.primary, "sub": t("Di la orden", "Say the command") };
        default:
            return { "value": t("Activa", "On"), "tone": Theme.success, "sub": t("Esperando la palabra", "Waiting for the wake phrase") };
        }
    }

    readonly property var profileState: {
        const o = orfeo;
        if (!up)
            return { "value": "—", "tone": Theme.surfaceVariantText, "sub": "" };
        return {
            "value": o.profile,
            "tone": Theme.primary,
            "sub": o.profileAuto ? t("Por la regla automática", "Set by the auto-rule") : o.catalog + t(" órdenes", " commands")
        };
    }

    readonly property var layerOrder: ["slot", "agent", "text", "vision", "reader"]

    function layerName(key) {
        return ({
                "slot": t("Órdenes", "Commands"),
                "agent": t("Preguntas", "Questions"),
                "text": t("Texto", "Text"),
                "vision": t("Visión", "Vision"),
                "reader": t("Lector", "Reader")
            })[key] || key;
    }

    function where(trust) {
        return trust === "cloud" ? t("nube", "cloud") : trust === "lan" ? "LAN" : "local";
    }

    readonly property var modelsState: {
        const layers = up ? (orfeo.layers || {}) : {};
        const keys = layerOrder.filter(k => layers[k]);
        if (!up)
            return { "value": "—", "tone": Theme.surfaceVariantText, "sub": "", "tip": "" };
        if (!keys.length)
            return { "value": t("Solo plantillas", "Templates only"), "tone": Theme.surfaceVariantText, "sub": t("Ningún modelo de lenguaje", "No language model"), "tip": "" };
        const trusts = keys.map(k => layers[k].trust);
        const value = trusts.indexOf("cloud") >= 0 ? t("Nube", "Cloud") : trusts.indexOf("lan") >= 0 ? "LAN" : t("Todo local", "All local");
        const models = [];
        for (const k of keys) {
            if (models.indexOf(layers[k].model) < 0)
                models.push(layers[k].model);
        }
        const tip = keys.map(k => {
            const chain = [layers[k]].concat(layers[k].fallback || []).map(m => m.model + " (" + where(m.trust) + ")");
            return layerName(k) + ": " + chain.join(" → ");
        }).join("\n");
        return {
            "value": value,
            "tone": trusts.some(x => x !== "local") ? Theme.warning : Theme.primary,
            "sub": models.join(" · "),
            "tip": tip
        };
    }

    // --- history --------------------------------------------------------------------

    readonly property var entries: orfeo ? orfeo.history : []
    // `misroute` acts on the newest utterance that was not about Orfeo itself; «deshaz» on
    // the action `status` names; «Repetir» on any entry the daemon calls `repeatable`,
    // which it names by its time (D-146).
    readonly property int routedIndex: entries.findIndex(e => !e.meta && !!e.intent)
    readonly property int undoIndex: orfeo && orfeo.undoable ? entries.findIndex(e => e.intent === orfeo.undoable && e.outcome === "ran") : -1

    function entryKind(e) {
        switch (e.outcome) {
        case "no_match":
        case "failed":
        case "refused":
            return "trouble";
        case "pending":
            return "pending";
        default:
            return e.detail === "answered" ? "answered" : "done";
        }
    }

    function entryTone(kind) {
        return ({
                "trouble": Theme.warning,
                "pending": Theme.tertiary,
                "answered": Theme.primary
            })[kind] || Theme.success;
    }

    function entryIcon(kind) {
        return ({
                "trouble": "priority_high",
                "pending": "hourglass_top",
                "answered": "question_mark"
            })[kind] || "check";
    }

    function entryTitle(e) {
        if (e.outcome === "no_match")
            return t("No entendí", "Didn't catch that");
        if (e.detail === "answered")
            return t("Respondido", "Answered");
        const name = capitalized(e.label || (e.intent || "").replace(/_/g, " "));
        switch (e.outcome) {
        case "failed":
            return t("Falló · ", "Failed · ") + name;
        case "refused":
            return t("Rechazado · ", "Refused · ") + name;
        case "pending":
            return t("En espera · ", "Held · ") + name;
        default:
            return name;
        }
    }

    function ago(at) {
        const then = new Date(at).getTime();
        if (isNaN(then))
            return "";
        const minutes = Math.floor((now - then) / 60000);
        if (minutes < 1)
            return t("ahora", "just now");
        if (minutes < 60)
            return t("hace " + minutes + " min", minutes + " min ago");
        const hours = Math.floor(minutes / 60);
        if (hours < 24)
            return t("hace " + hours + " h", hours + " h ago");
        return Qt.formatDate(new Date(then), "d MMM");
    }

    // --- cheat sheet ----------------------------------------------------------------

    readonly property var areaOf: ({
            "app_open": "apps",
            "app_open_on": "apps",
            "app_kill": "apps",
            "answer_close": "ask",
            "answer_say": "ask",
            "answer_say_panel": "ask",
            "answer_sources": "ask",
            "press_enter": "dictation",
            "translate_type": "dictation",
            "audio_output_switch": "media",
            "mic_mute": "media",
            "mute": "media",
            "next": "media",
            "now_playing": "media",
            "pause": "media",
            "play": "media",
            "prev": "media",
            "lock": "system",
            "logout": "system",
            "poweroff": "system",
            "reboot": "system",
            "process_list": "system",
            "screenshot": "system",
            "system_status": "system",
            "remind": "timers",
            "open_link": "web",
            "open_url": "web",
            "web_search": "web",
            "float": "windows",
            "fullscreen": "windows",
            "overview": "windows",
            "special_toggle": "windows"
        })

    readonly property var areaPatterns: [[/^(window|workspace|group)_/, "windows"], [/^(tab|page)_/, "browser"], [/^dictate_/, "dictation"], [/^ask_/, "ask"], [/^(volume|media)_/, "media"], [/^timer_/, "timers"], [/^(brightness|clipboard|dnd|notification|screen)_/, "system"], [/^(session|wake_word)_/, "meta"], [/^(act|cancel|choose_option|confirm|help|misroute|profile_set|repeat|scene_set|undo)$/, "meta"]]

    readonly property var areaOrder: ["windows", "apps", "browser", "dictation", "media", "ask", "web", "timers", "system", "meta", "other"]

    function areaName(key) {
        return ({
                "windows": t("Ventanas y escritorios", "Windows & workspaces"),
                "apps": t("Aplicaciones", "Apps"),
                "browser": t("Navegador", "Browser"),
                "dictation": t("Dictado", "Dictation"),
                "media": t("Sonido y multimedia", "Sound & media"),
                "ask": t("Preguntas", "Questions"),
                "web": "Web",
                "timers": t("Temporizadores", "Timers"),
                "system": t("Sistema", "System"),
                "meta": "Orfeo",
                "other": t("Otras", "Other")
            })[key] || key;
    }

    function area(intent) {
        if (intent.area)
            return intent.area;
        if (areaOf[intent.id])
            return areaOf[intent.id];
        const found = areaPatterns.find(p => p[0].test(intent.id));
        return found ? found[1] : "other";
    }

    function folded(text) {
        return (text || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
    }

    readonly property var intents: (orfeo && orfeo.help[lang]) || []

    readonly property var groups: {
        const q = folded(query.trim());
        const byArea = {};
        for (const intent of intents) {
            const key = area(intent);
            if (q && !(folded(intent.id).includes(q) || folded(areaName(key)).includes(q) || (intent.phrases || []).some(p => folded(p).includes(q))))
                continue;
            (byArea[key] = byArea[key] || []).push(intent);
        }
        const rank = k => {
            const i = areaOrder.indexOf(k);
            return i < 0 ? 99 : i;
        };
        return Object.keys(byArea).sort((a, b) => rank(a) - rank(b) || a.localeCompare(b)).map(k => ({
                    "key": k,
                    "name": areaName(k),
                    "intents": byArea[k]
                }));
    }

    // Window classes whose own intents are worth suggesting while they have the focus.
    // Which keys a browser takes is the daemon's (`[browsers]`); this only picks examples.
    readonly property var appAreas: [[/firefox|librewolf|zen|floorp|waterfox|chrom|brave|vivaldi|thorium|edge|opera/i, "browser", ["tab_next", "tab_close", "tab_reopen", "page_back", "tab_new"]], [/kitty|foot|alacritty|wezterm|ghostty|konsole|terminal|code|codium|zed|emacs|neovide|discord|vesktop|telegram|slack|signal|element/i, "dictation", ["dictate_edit", "translate_type", "press_enter", "dictate_start"]], [/spotify|mpv|vlc|celluloid|totem|rhythmbox|amberol/i, "media", ["pause", "next", "volume_step", "now_playing"]]]

    readonly property string focusedName: {
        const last = focusedApp.split(".").pop() || "";
        return capitalized(last.replace(/[-_]/g, " "));
    }

    readonly property var focusExamples: {
        const found = appAreas.find(a => a[0].test(focusedApp));
        if (!focusedApp || !found)
            return [];
        const phrases = [];
        for (const id of found[2]) {
            const intent = intents.find(i => i.id === id);
            if (intent && intent.phrases && intent.phrases.length)
                phrases.push(intent.phrases[0]);
        }
        return phrases.slice(0, 4);
    }

    function riskTone(risk) {
        return risk === "red" ? Theme.error : risk === "yellow" ? Theme.warning : Theme.success;
    }

    function riskName(risk) {
        return risk === "red" ? t("rojo", "red") : risk === "yellow" ? t("amarillo", "yellow") : t("verde", "green");
    }

    // --- pieces ---------------------------------------------------------------------

    component Tile: Rectangle {
        id: tile

        property string label: ""
        property string icon: ""
        property var info: ({})
        property string tip: ""

        implicitHeight: 84
        radius: Theme.cornerRadiusL
        color: Theme.surfaceContainerHigh

        Column {
            x: Theme.spacingM
            y: Theme.spacingM
            width: parent.width - Theme.spacingM * 2
            spacing: 2

            Row {
                width: parent.width
                spacing: Theme.spacingXS

                DIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    name: tile.icon
                    size: Theme.iconSizeSmall
                    color: Theme.surfaceVariantText
                }

                StyledText {
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - Theme.iconSizeSmall - parent.spacing
                    text: tile.label.toUpperCase()
                    font.pixelSize: Theme.fontSizeSmall - 1
                    font.weight: Font.Medium
                    font.letterSpacing: 0.8
                    color: Theme.surfaceVariantText
                    elide: Text.ElideRight
                }
            }

            StyledText {
                width: parent.width
                text: tile.info.value || ""
                font.pixelSize: Theme.fontSizeLarge + 2
                font.weight: Font.Medium
                color: tile.info.tone || Theme.surfaceText
                elide: Text.ElideRight

                Behavior on color {
                    ColorAnimation {
                        duration: 250
                    }
                }
            }

            StyledText {
                width: parent.width
                text: tile.info.sub || ""
                font.pixelSize: Theme.fontSizeSmall
                color: Theme.surfaceVariantText
                elide: Text.ElideRight
            }
        }

        MouseArea {
            id: tileHover

            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.NoButton
        }

        DTooltipHost {
            target: tile
            hoverArea: tileHover
            multiline: true
            text: tile.tip
        }
    }

    component Toggle: Rectangle {
        id: toggle

        property string label: ""
        property string icon: ""
        property bool on: false
        property bool available: true
        property string tip: ""

        signal clicked

        implicitHeight: 40
        radius: height / 2
        opacity: available ? 1 : 0.5
        color: on ? Theme.withAlpha(Theme.primary, toggleHover.containsMouse && available ? 0.28 : 0.2) : toggleHover.containsMouse && available ? Theme.withAlpha(Theme.surfaceText, 0.08) : "transparent"
        border.width: on ? 0 : 1
        border.color: Theme.withAlpha(Theme.surfaceVariantText, 0.5)

        Behavior on color {
            ColorAnimation {
                duration: 200
            }
        }

        Row {
            anchors.centerIn: parent
            width: Math.min(implicitWidth, parent.width - Theme.spacingM * 2)
            spacing: Theme.spacingXS

            DIcon {
                id: toggleIcon

                anchors.verticalCenter: parent.verticalCenter
                name: toggle.icon
                size: Theme.iconSizeSmall + 2
                color: toggle.on ? Theme.primary : Theme.surfaceText
                filled: toggle.on
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                width: Math.min(implicitWidth, toggle.width - Theme.spacingM * 2 - toggleIcon.width - parent.spacing)
                text: toggle.label
                font.pixelSize: Theme.fontSizeSmall
                font.weight: Font.Medium
                color: toggle.on ? Theme.primary : Theme.surfaceText
                elide: Text.ElideRight
            }
        }

        MouseArea {
            id: toggleHover

            anchors.fill: parent
            hoverEnabled: true
            cursorShape: toggle.available ? Qt.PointingHandCursor : Qt.ArrowCursor
            onClicked: {
                if (toggle.available)
                    toggle.clicked();
            }
        }

        DTooltipHost {
            target: toggle
            hoverArea: toggleHover
            multiline: true
            text: toggle.tip
        }

        Accessible.role: Accessible.CheckBox
        Accessible.name: toggle.label
        Accessible.checkable: true
        Accessible.checked: toggle.on
        Accessible.description: toggle.tip
        Accessible.onPressAction: {
            if (toggle.available)
                toggle.clicked();
        }
    }

    component IconAction: Rectangle {
        id: action

        property string icon: ""
        property string label: ""

        signal clicked

        width: 32
        height: 32
        radius: 16
        color: actionHover.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.1) : "transparent"

        DIcon {
            anchors.centerIn: parent
            name: action.icon
            size: Theme.iconSizeSmall + 2
            color: actionHover.containsMouse ? Theme.surfaceText : Theme.surfaceVariantText
        }

        MouseArea {
            id: actionHover

            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: action.clicked()
        }

        DTooltipHost {
            target: action
            hoverArea: actionHover
            text: action.label
        }

        Accessible.role: Accessible.Button
        Accessible.name: action.label
        Accessible.onPressAction: action.clicked()
    }

    component Chip: Rectangle {
        id: chip

        property string text: ""
        property color tone: Theme.surfaceVariantText

        width: chipText.implicitWidth + Theme.spacingS * 2
        height: chipText.implicitHeight + 4
        radius: height / 2
        color: Theme.withAlpha(tone, 0.16)

        StyledText {
            id: chipText

            anchors.centerIn: parent
            text: chip.text
            font.pixelSize: Theme.fontSizeSmall - 1
            font.weight: Font.Medium
            color: chip.tone
        }
    }

    // --- layout ---------------------------------------------------------------------

    Item {
        id: page

        width: parent.width
        height: root.availableHeight - Theme.spacingXL

        Column {
            id: top

            width: parent.width
            spacing: Theme.spacingM

            Item {
                width: parent.width
                height: 40

                Row {
                    anchors.left: parent.left
                    anchors.leftMargin: Theme.spacingXS
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spacingM

                    StyledText {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Orfeo"
                        font.pixelSize: Theme.fontSizeXLarge + 2
                        font.weight: Font.Medium
                        color: Theme.surfaceText
                    }

                    Row {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Theme.spacingXS + 2

                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: 8
                            height: 8
                            radius: 4
                            color: root.up ? Theme.success : Theme.error

                            Behavior on color {
                                ColorAnimation {
                                    duration: 250
                                }
                            }
                        }

                        StyledText {
                            anchors.verticalCenter: parent.verticalCenter
                            text: root.up ? root.t("conectado", "connected") : root.t("sin conexión", "offline")
                            font.pixelSize: Theme.fontSizeSmall
                            color: Theme.surfaceVariantText
                        }
                    }
                }

                // The cheat sheet's language, and the popout's own words with it.
                Rectangle {
                    id: langSwitch

                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 96
                    height: 32
                    radius: height / 2
                    color: "transparent"
                    border.width: 1
                    border.color: Theme.withAlpha(Theme.surfaceVariantText, 0.5)

                    Rectangle {
                        x: root.lang === "en" ? parent.width / 2 : 0
                        width: parent.width / 2
                        height: parent.height
                        radius: height / 2
                        color: Theme.withAlpha(Theme.primary, 0.2)

                        Behavior on x {
                            NumberAnimation {
                                duration: 180
                                easing.type: Easing.OutCubic
                            }
                        }
                    }

                    Row {
                        anchors.fill: parent

                        Repeater {
                            model: ["es", "en"]

                            Item {
                                required property string modelData

                                width: langSwitch.width / 2
                                height: langSwitch.height

                                StyledText {
                                    anchors.centerIn: parent
                                    text: modelData.toUpperCase()
                                    font.pixelSize: Theme.fontSizeSmall
                                    font.weight: Font.Medium
                                    color: root.lang === modelData ? Theme.primary : Theme.surfaceVariantText
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.orfeo)
                                            root.orfeo.helpLang = modelData;
                                    }
                                }

                                Accessible.role: Accessible.RadioButton
                                Accessible.name: modelData === "es" ? "Español" : "English"
                                Accessible.checked: root.lang === modelData
                            }
                        }
                    }
                }
            }

            // --- daemon down ----------------------------------------------------------

            Rectangle {
                width: parent.width
                visible: !root.up
                height: visible ? downCol.implicitHeight + Theme.spacingL * 2 : 0
                radius: Theme.cornerRadiusXL
                color: Theme.withAlpha(Theme.error, 0.1)

                Row {
                    x: Theme.spacingL
                    y: Theme.spacingL
                    width: parent.width - Theme.spacingL * 2
                    spacing: Theme.spacingM

                    Rectangle {
                        width: 40
                        height: 40
                        radius: 20
                        color: Theme.withAlpha(Theme.error, 0.16)

                        DIcon {
                            anchors.centerIn: parent
                            name: "power_off"
                            size: Theme.iconSize
                            color: Theme.error
                        }
                    }

                    Column {
                        id: downCol

                        width: parent.width - 40 - parent.spacing
                        spacing: Theme.spacingXS

                        StyledText {
                            width: parent.width
                            text: root.t("orfeod no está en marcha", "orfeod isn't running")
                            font.pixelSize: Theme.fontSizeLarge
                            font.weight: Font.Medium
                            color: Theme.surfaceText
                            wrapMode: Text.Wrap
                        }

                        StyledText {
                            width: parent.width
                            text: root.t("Mira qué le pasa al servicio:", "See what the service says:")
                            font.pixelSize: Theme.fontSizeSmall
                            color: Theme.surfaceVariantText
                            wrapMode: Text.Wrap
                        }

                        Rectangle {
                            width: Math.min(parent.width, hint.implicitWidth + Theme.spacingM * 2)
                            height: hint.implicitHeight + Theme.spacingS * 2
                            radius: Theme.cornerRadius
                            color: Theme.surfaceContainerHigh

                            StyledText {
                                id: hint

                                anchors.centerIn: parent
                                width: Math.min(implicitWidth, parent.width - Theme.spacingM * 2)
                                text: "systemctl --user status orfeod"
                                isMonospace: true
                                font.pixelSize: Theme.fontSizeSmall
                                color: Theme.surfaceText
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }

            // --- status tiles ---------------------------------------------------------

            Grid {
                id: tiles

                width: parent.width
                visible: root.up
                columns: 2
                columnSpacing: Theme.spacingS
                rowSpacing: Theme.spacingS

                readonly property real cell: (width - columnSpacing) / 2

                Tile {
                    width: tiles.cell
                    icon: "mic"
                    label: root.t("Micrófono", "Microphone")
                    info: root.micState
                    tip: root.up && root.orfeo.audio === "failed" ? root.orfeo.audioError : root.sourceTip
                }

                Tile {
                    width: tiles.cell
                    icon: "hearing"
                    label: root.t("Palabra de activación", "Wake word")
                    info: root.wakeState
                    tip: root.up && (root.orfeo.wakeWord === "paused" || root.orfeo.wakeWord === "failed") ? root.wakeState.sub : ""
                }

                Tile {
                    width: tiles.cell
                    icon: "tune"
                    label: root.t("Perfil", "Profile")
                    info: root.profileState
                }

                Tile {
                    width: tiles.cell
                    icon: "memory"
                    label: root.t("Modelos", "Models")
                    info: root.modelsState
                    tip: root.modelsState.tip || ""
                }
            }

            // --- quick toggles --------------------------------------------------------

            Row {
                id: toggles

                width: parent.width
                visible: root.up
                spacing: Theme.spacingS

                readonly property real cell: (width - spacing * 3) / 4
                readonly property bool wakeOn: root.up && root.orfeo.wakeWord !== "off" && root.orfeo.wakeWord !== "failed"
                readonly property string wakePhrase: root.orfeo ? root.orfeo.intentPhrase(wakeOn ? "wake_word_off" : "wake_word_on") : ""
                readonly property string voicePhrase: root.orfeo ? root.orfeo.intentPhrase(root.orfeo.voice ? "voice_off" : "voice_on") : ""
                readonly property string soundsPhrase: root.orfeo ? root.orfeo.intentPhrase(root.orfeo.sounds ? "sounds_off" : "sounds_on") : ""
                readonly property string scenePhrase: root.orfeo ? root.orfeo.intentPhrase("scene_set") : ""

                Toggle {
                    width: toggles.cell
                    icon: "hearing"
                    label: root.t("Activación", "Wake word")
                    on: toggles.wakeOn
                    available: root.up && toggles.wakePhrase.length > 0
                    tip: toggles.wakePhrase ? root.t("Lo mismo que decir «", "Same as saying «") + toggles.wakePhrase + "»" : ""
                    onClicked: root.orfeo.sayIntent(toggles.wakeOn ? "wake_word_off" : "wake_word_on")
                }

                Toggle {
                    width: toggles.cell
                    icon: "record_voice_over"
                    label: root.t("Voz", "Voice")
                    on: root.up && root.orfeo.voice
                    available: root.up && toggles.voicePhrase.length > 0
                    tip: {
                        const said = toggles.voicePhrase ? root.t("Lo mismo que decir «", "Same as saying «") + toggles.voicePhrase + "»" : "";
                        const error = root.up ? root.orfeo.voiceError : "";
                        return error ? said + "\n" + root.t("No cargó: ", "Didn't load: ") + error : said;
                    }
                    onClicked: root.orfeo.sayIntent(root.orfeo.voice ? "voice_off" : "voice_on")
                }

                Toggle {
                    width: toggles.cell
                    icon: "music_note"
                    label: root.t("Sonidos", "Sounds")
                    on: root.up && root.orfeo.sounds
                    available: root.up && !root.orfeo.soundsForced && toggles.soundsPhrase.length > 0
                    tip: {
                        if (root.up && root.orfeo.soundsForced)
                            return root.orfeo.sounds ? root.t("Fijados por orfeod --sounds", "Pinned by orfeod --sounds") : root.t("Fijados por orfeod --no-sounds", "Pinned by orfeod --no-sounds");
                        return toggles.soundsPhrase ? root.t("Lo mismo que decir «", "Same as saying «") + toggles.soundsPhrase + "»" : "";
                    }
                    onClicked: root.orfeo.sayIntent(root.orfeo.sounds ? "sounds_off" : "sounds_on")
                }

                Toggle {
                    width: toggles.cell
                    icon: "theaters"
                    label: root.up && root.orfeo.scene ? root.capitalized(root.orfeo.scene) : root.t("Escena", "Scene")
                    on: root.up && root.orfeo.scene.length > 0
                    available: root.up && root.orfeo.scenes.length > 0 && toggles.scenePhrase.indexOf("<scene>") >= 0
                    tip: root.up && root.orfeo.scene ? root.t("En curso: ", "On: ") + root.orfeo.scene : root.t("Elige una escena", "Pick a scene")
                    onClicked: root.scenesOpen = !root.scenesOpen
                }
            }

            // --- the scene picker: each choice says `scene_set` with the scene in its slot ---

            Flow {
                id: scenePicker

                width: parent.width
                visible: root.up && root.scenesOpen
                spacing: Theme.spacingS

                Repeater {
                    model: root.up ? root.orfeo.scenes : []

                    delegate: Rectangle {
                        id: choice

                        required property string modelData
                        readonly property bool current: root.orfeo.scene === modelData
                        readonly property string said: toggles.scenePhrase.replace("<scene>", root.orfeo.scenePhrases[modelData] || modelData)

                        width: choiceText.implicitWidth + Theme.spacingM * 2
                        height: 32
                        radius: height / 2
                        color: current ? Theme.withAlpha(Theme.primary, 0.2) : choiceHover.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.08) : "transparent"
                        border.width: current ? 0 : 1
                        border.color: Theme.withAlpha(Theme.surfaceVariantText, 0.5)

                        StyledText {
                            id: choiceText

                            anchors.centerIn: parent
                            text: (choice.current ? "✓ " : "") + root.capitalized(choice.modelData)
                            font.pixelSize: Theme.fontSizeSmall
                            font.weight: Font.Medium
                            color: choice.current ? Theme.primary : Theme.surfaceText
                        }

                        MouseArea {
                            id: choiceHover

                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                root.orfeo.sayScene(choice.modelData);
                                root.scenesOpen = false;
                            }
                        }

                        DTooltipHost {
                            target: choice
                            hoverArea: choiceHover
                            text: root.t("Lo mismo que decir «", "Same as saying «") + choice.said + "»"
                        }

                        Accessible.role: Accessible.RadioButton
                        Accessible.name: choice.modelData
                        Accessible.checked: choice.current
                        Accessible.onPressAction: {
                            root.orfeo.sayScene(choice.modelData);
                            root.scenesOpen = false;
                        }
                    }
                }
            }

            // --- the voice sessions running: a click focuses one (D-172) --------------

            Flow {
                id: sessionChips

                width: parent.width
                visible: root.up && root.orfeo.sessions.length > 0
                spacing: Theme.spacingS

                Repeater {
                    model: root.up ? root.orfeo.sessions : []

                    delegate: Rectangle {
                        id: sessionChip

                        required property var modelData
                        readonly property bool current: modelData.focused === true
                        readonly property string runState: modelData.state || "idle"
                        readonly property color tone: runState === "waiting" ? Theme.warning : runState === "unread" || current ? Theme.primary : Theme.surfaceText

                        width: Math.min(sessionRow.implicitWidth + Theme.spacingM * 2, sessionChips.width)
                        height: 36
                        radius: height / 2
                        color: current ? Theme.withAlpha(Theme.primary, 0.2) : sessionHover.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.08) : "transparent"
                        border.width: current ? 0 : 1
                        border.color: runState === "waiting" ? Theme.warning : Theme.withAlpha(Theme.surfaceVariantText, 0.5)

                        Row {
                            id: sessionRow

                            anchors.centerIn: parent
                            spacing: Theme.spacingXS

                            StyledText {
                                anchors.verticalCenter: parent.verticalCenter
                                text: sessionChip.modelData.pet || ""
                                font.pixelSize: Theme.fontSizeLarge
                            }

                            StyledText {
                                anchors.verticalCenter: parent.verticalCenter
                                text: sessionChip.modelData.name || ""
                                font.pixelSize: Theme.fontSizeSmall
                                font.weight: Font.Medium
                                color: sessionChip.current ? Theme.primary : Theme.surfaceText
                            }

                            StyledText {
                                anchors.verticalCenter: parent.verticalCenter
                                text: "· " + root.orfeo.sessionState(sessionChip.runState, root.lang)
                                font.pixelSize: Theme.fontSizeSmall - 1
                                color: sessionChip.runState === "idle" ? Theme.surfaceVariantText : sessionChip.tone
                            }

                            DIcon {
                                anchors.verticalCenter: parent.verticalCenter
                                visible: sessionChip.modelData.auto === true
                                name: "bolt"
                                size: Theme.iconSizeSmall
                                color: Theme.warning
                            }
                        }

                        MouseArea {
                            id: sessionHover

                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: sessionChip.current ? Qt.ArrowCursor : Qt.PointingHandCursor
                            onClicked: {
                                if (!sessionChip.current)
                                    root.orfeo.focusSession(sessionChip.modelData.id);
                            }
                        }

                        DTooltipHost {
                            target: sessionChip
                            hoverArea: sessionHover
                            text: sessionChip.current ? root.t("La sesión actual", "The session in focus") : root.t("Cambia a esta sesión", "Switch to this session") + (sessionChip.modelData.auto === true ? root.t(" · modo auto", " · auto mode") : "")
                        }

                        Accessible.role: Accessible.RadioButton
                        Accessible.name: (sessionChip.modelData.name || "") + ", " + root.orfeo.sessionState(sessionChip.runState, root.lang)
                        Accessible.checked: sessionChip.current
                        Accessible.onPressAction: root.orfeo.focusSession(sessionChip.modelData.id)
                    }
                }
            }

            // --- tabs -----------------------------------------------------------------

            Rectangle {
                id: tabBar

                width: parent.width
                height: 40
                radius: height / 2
                color: Theme.surfaceContainer

                Rectangle {
                    x: 4 + root.tab * (tabBar.width - 8) / 2
                    y: 4
                    width: (tabBar.width - 8) / 2
                    height: tabBar.height - 8
                    radius: height / 2
                    color: Theme.withAlpha(Theme.primary, 0.2)

                    Behavior on x {
                        NumberAnimation {
                            duration: 200
                            easing.type: Easing.OutCubic
                        }
                    }
                }

                Row {
                    x: 4
                    y: 4

                    Repeater {
                        model: [root.t("Historial", "History"), root.t("Qué puedo decir", "What can I say")]

                        Item {
                            required property string modelData
                            required property int index

                            width: (tabBar.width - 8) / 2
                            height: tabBar.height - 8

                            StyledText {
                                anchors.centerIn: parent
                                text: modelData
                                font.pixelSize: Theme.fontSizeMedium
                                font.weight: Font.Medium
                                color: root.tab === index ? Theme.primary : Theme.surfaceVariantText
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.tab = index
                            }

                            Accessible.role: Accessible.PageTab
                            Accessible.name: modelData
                            Accessible.selected: root.tab === index
                        }
                    }
                }
            }
        }

        Item {
            id: tabArea

            y: top.height + Theme.spacingM
            width: parent.width
            height: parent.height - y

            // --- history --------------------------------------------------------------

            DFlickable {
                anchors.fill: parent
                opacity: root.tab === 0 ? 1 : 0
                visible: opacity > 0
                contentHeight: historyCol.implicitHeight
                clip: true

                Behavior on opacity {
                    NumberAnimation {
                        duration: 180
                    }
                }

                Column {
                    id: historyCol

                    width: parent.width
                    spacing: Theme.spacingXS

                    StyledText {
                        width: parent.width
                        visible: root.entries.length === 0
                        topPadding: Theme.spacingL
                        horizontalAlignment: Text.AlignHCenter
                        text: root.t("Todavía no has dicho nada.", "You haven't said anything yet.")
                        font.pixelSize: Theme.fontSizeSmall
                        color: Theme.surfaceVariantText
                    }

                    Repeater {
                        model: root.entries

                        Rectangle {
                            id: entry

                            required property var modelData
                            required property int index

                            readonly property string kind: root.entryKind(modelData)
                            readonly property color tone: root.entryTone(kind)
                            readonly property bool canRepeat: modelData.repeatable === true && !!modelData.at
                            readonly property bool canUndo: index === root.undoIndex
                            readonly property bool canMisroute: index === root.routedIndex
                            readonly property bool showActions: (entryHover.hovered || index === 0) && (canRepeat || canUndo || canMisroute)

                            width: historyCol.width
                            height: entryRow.implicitHeight + Theme.spacingM * 2
                            radius: Theme.cornerRadiusL
                            color: entryHover.hovered ? Theme.surfaceContainerHigh : Theme.surfaceContainer

                            NumberAnimation on opacity {
                                from: 0
                                to: 1
                                duration: 220
                            }

                            HoverHandler {
                                id: entryHover
                            }

                            Row {
                                id: entryRow

                                x: Theme.spacingM
                                y: Theme.spacingM
                                width: parent.width - Theme.spacingM * 2
                                spacing: Theme.spacingM

                                Rectangle {
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 32
                                    height: 32
                                    radius: 16
                                    color: Theme.withAlpha(entry.tone, 0.16)

                                    DIcon {
                                        anchors.centerIn: parent
                                        name: root.entryIcon(entry.kind)
                                        size: Theme.iconSizeSmall + 2
                                        color: entry.tone
                                        filled: true
                                    }
                                }

                                Column {
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 32 - parent.spacing - (actions.visible ? actions.width + parent.spacing : 0)
                                    spacing: 2

                                    Row {
                                        width: parent.width
                                        spacing: Theme.spacingS

                                        StyledText {
                                            id: titleText

                                            width: Math.min(implicitWidth, parent.width - (llmChip.visible ? llmChip.width + parent.spacing : 0))
                                            text: root.entryTitle(entry.modelData)
                                            font.pixelSize: Theme.fontSizeMedium
                                            font.weight: Font.Medium
                                            color: Theme.surfaceText
                                            elide: Text.ElideRight
                                        }

                                        Chip {
                                            id: llmChip

                                            anchors.verticalCenter: titleText.verticalCenter
                                            visible: entry.modelData.layer === "llm"
                                            text: "LLM"
                                        }
                                    }

                                    StyledText {
                                        width: parent.width
                                        text: (entry.modelData.text ? "«" + entry.modelData.text + "» · " : "") + root.ago(entry.modelData.at)
                                        font.pixelSize: Theme.fontSizeSmall
                                        color: Theme.surfaceVariantText
                                        elide: Text.ElideRight
                                    }

                                    StyledText {
                                        width: parent.width
                                        visible: (entry.modelData.outcome === "failed" || entry.modelData.outcome === "refused") && !!entry.modelData.detail
                                        text: entry.modelData.detail || ""
                                        font.pixelSize: Theme.fontSizeSmall
                                        color: Theme.warning
                                        elide: Text.ElideRight
                                    }
                                }

                                Row {
                                    id: actions

                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: entry.showActions
                                    spacing: 0

                                    IconAction {
                                        visible: entry.canRepeat
                                        icon: "replay"
                                        label: root.t("Repetir", "Repeat")
                                        onClicked: root.orfeo.repeatEntry(entry.modelData.at)
                                    }

                                    IconAction {
                                        visible: entry.canUndo
                                        icon: "undo"
                                        label: root.t("Deshacer", "Undo")
                                        onClicked: root.orfeo.sayIntent("undo")
                                    }

                                    IconAction {
                                        visible: entry.canMisroute
                                        icon: "thumb_down"
                                        label: root.t("Me entendió mal", "Misunderstood me")
                                        onClicked: root.orfeo.sayIntent("misroute")
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // --- what can I say -------------------------------------------------------

            Item {
                anchors.fill: parent
                opacity: root.tab === 1 ? 1 : 0
                visible: opacity > 0

                Behavior on opacity {
                    NumberAnimation {
                        duration: 180
                    }
                }

                DSearchField {
                    id: search

                    width: parent.width
                    placeholderText: root.t("Busca una frase o un área", "Search a phrase or an area")
                    onTextChanged: root.query = text
                }

                DFlickable {
                    y: search.height + Theme.spacingM
                    width: parent.width
                    height: parent.height - y
                    contentHeight: sheetCol.implicitHeight
                    clip: true

                    Column {
                        id: sheetCol

                        width: parent.width
                        spacing: Theme.spacingM

                        Rectangle {
                            width: parent.width
                            visible: !root.query && root.focusExamples.length > 0
                            height: visible ? focusCol.implicitHeight + Theme.spacingL * 2 : 0
                            radius: Theme.cornerRadiusXL
                            color: Theme.withAlpha(Theme.primary, 0.1)

                            Column {
                                id: focusCol

                                x: Theme.spacingL
                                y: Theme.spacingL
                                width: parent.width - Theme.spacingL * 2
                                spacing: Theme.spacingS

                                StyledText {
                                    width: parent.width
                                    text: root.t("Para " + root.focusedName + ", que tiene el foco", "For " + root.focusedName + ", which has the focus")
                                    font.pixelSize: Theme.fontSizeMedium
                                    font.weight: Font.Medium
                                    color: Theme.primary
                                    elide: Text.ElideRight
                                }

                                Flow {
                                    width: parent.width
                                    spacing: Theme.spacingS

                                    Repeater {
                                        model: root.focusExamples

                                        Rectangle {
                                            required property string modelData

                                            width: Math.min(exampleText.implicitWidth + Theme.spacingM * 2, focusCol.width)
                                            height: exampleText.implicitHeight + Theme.spacingS * 2
                                            radius: height / 2
                                            color: Theme.withAlpha(Theme.primary, 0.16)

                                            StyledText {
                                                id: exampleText

                                                anchors.centerIn: parent
                                                width: Math.min(implicitWidth, parent.width - Theme.spacingM * 2)
                                                text: "«" + modelData + "»"
                                                font.pixelSize: Theme.fontSizeSmall
                                                color: Theme.surfaceText
                                                elide: Text.ElideRight
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        StyledText {
                            width: parent.width
                            visible: root.groups.length === 0
                            topPadding: Theme.spacingL
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            text: {
                                if (root.query && root.intents.length)
                                    return root.t("Nada coincide con «", "Nothing matches «") + root.query + "»";
                                if (root.orfeo && root.orfeo.helpError)
                                    return root.t("Este orfeod no responde a «help» (", "This orfeod doesn't answer «help» (") + root.orfeo.helpError + root.t("). Actualiza Orfeo, o usa «orfeo help».", "). Update Orfeo, or use «orfeo help».");
                                return root.t("Cargando…", "Loading…");
                            }
                            font.pixelSize: Theme.fontSizeSmall
                            color: Theme.surfaceVariantText
                        }

                        Repeater {
                            model: root.groups

                            Column {
                                required property var modelData

                                width: sheetCol.width
                                spacing: Theme.spacingXS

                                Row {
                                    spacing: Theme.spacingS
                                    bottomPadding: 2

                                    StyledText {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: modelData.name
                                        font.pixelSize: Theme.fontSizeMedium
                                        font.weight: Font.Medium
                                        color: Theme.primary
                                    }

                                    Chip {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: String(modelData.intents.length)
                                    }
                                }

                                Repeater {
                                    model: modelData.intents

                                    Rectangle {
                                        id: intentRow

                                        required property var modelData

                                        width: sheetCol.width
                                        height: intentCol.implicitHeight + Theme.spacingS * 2 + 4
                                        radius: Theme.cornerRadiusL
                                        color: Theme.surfaceContainer

                                        NumberAnimation on opacity {
                                            from: 0
                                            to: 1
                                            duration: 220
                                        }

                                        Column {
                                            id: intentCol

                                            x: Theme.spacingM
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - Theme.spacingM * 2 - riskChip.width - Theme.spacingS
                                            spacing: 1

                                            StyledText {
                                                width: parent.width
                                                text: "«" + ((intentRow.modelData.phrases || [])[0] || intentRow.modelData.id) + "»"
                                                font.pixelSize: Theme.fontSizeMedium
                                                color: Theme.surfaceText
                                                wrapMode: Text.Wrap
                                            }

                                            StyledText {
                                                width: parent.width
                                                visible: text.length > 0
                                                text: (intentRow.modelData.phrases || []).slice(1, 3).map(p => "«" + p + "»").join("  ")
                                                font.pixelSize: Theme.fontSizeSmall
                                                color: Theme.surfaceVariantText
                                                wrapMode: Text.Wrap
                                            }
                                        }

                                        Chip {
                                            id: riskChip

                                            anchors.right: parent.right
                                            anchors.rightMargin: Theme.spacingM
                                            anchors.verticalCenter: parent.verticalCenter
                                            visible: !!intentRow.modelData.risk
                                            text: root.riskName(intentRow.modelData.risk)
                                            tone: root.riskTone(intentRow.modelData.risk)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
