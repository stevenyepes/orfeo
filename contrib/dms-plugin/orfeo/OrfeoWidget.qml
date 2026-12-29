import QtQuick
import qs.Common
import qs.Services
import qs.Widgets
import qs.DCommon.Widgets
import qs.Modules.Plugins

PluginComponent {
    id: root

    layerNamespacePlugin: "orfeo"

    // The daemon surface holds the socket and the state; every bar instance reads it.
    readonly property var orfeo: PluginService.pluginDaemonInstances[pluginId] ?? null

    readonly property string look: {
        const o = orfeo;
        if (!o || !o.connected)
            return "offline";
        if (o.latched)
            return "latched";
        if (o.phase === "listening")
            return o.listenMode === "dictation" ? "dictating" : "listening";
        if (o.phase === "transcribing" || o.phase === "thinking")
            return "busy";
        if (o.pendingActive)
            return "pending";
        if (o.audio === "failed")
            return "failed";
        if (o.audio === "loading")
            return "loading";
        if (o.audio === "off")
            return "noaudio";
        return "idle";
    }

    readonly property string pillIcon: {
        switch (look) {
        case "dictating":
            return "keyboard_voice";
        case "latched":
            return "speech_to_text";
        case "busy":
            return "graphic_eq";
        case "pending":
            return "help";
        case "loading":
            return "hourglass_empty";
        case "offline":
        case "failed":
        case "noaudio":
            return "mic_off";
        default:
            return "mic";
        }
    }

    readonly property color pillColor: {
        switch (look) {
        case "listening":
        case "busy":
            return Theme.primary;
        case "dictating":
        case "latched":
            return Theme.tertiary;
        case "pending":
            return Theme.warning;
        case "failed":
            return Theme.error;
        default:
            return Theme.widgetIconColor;
        }
    }

    // Hands-free: a small ear beside the mic while Orfeo is woken or awaiting a
    // follow-up; nothing extra while asleep or off.
    readonly property bool woken: {
        const o = orfeo;
        return !!o && o.connected && (o.wakeWord === "listening" || o.wakeWord === "hearing" || o.wakeWord === "following");
    }

    // A model layer whose provider is off this machine (D-072): a mark that stays while
    // that is so, since every miss of the templates sends the text there.
    readonly property bool remote: !!orfeo && orfeo.connected && orfeo.remote
    readonly property string remoteIcon: orfeo && orfeo.cloud ? "cloud" : "lan"

    readonly property bool dimmed: look === "offline" || look === "noaudio" || look === "loading" || look === "failed"
    readonly property bool animated: look === "busy" || look === "loading" || look === "listening" || look === "dictating" || look === "latched"

    readonly property string tooltipText: {
        const o = orfeo;
        switch (look) {
        case "offline":
            return "Orfeo: el daemon no está en marcha";
        case "failed":
            return "Orfeo: micrófono fallido" + (o && o.audioError ? " — " + o.audioError : "");
        case "loading":
            return "Orfeo: cargando el modelo de voz…";
        case "noaudio":
            return "Orfeo: sin audio (daemon con --no-audio)";
        case "listening":
            return "Orfeo: escuchando una orden";
        case "dictating":
            return "Orfeo: dictando";
        case "latched":
            return "Orfeo: dictado continuo · toca para terminar";
        case "busy":
            return "Orfeo: transcribiendo…";
        case "pending":
            if (o && o.pendingKind === "choice")
                return "Orfeo: ¿cuál? " + o.pendingAction + " · di su número";
            if (o && o.pendingKind === "approve")
                return "Orfeo: " + (o.pendingSession || "Claude") + " pide usar " + o.pendingIntent + " · di «confirmo» o «no»";
            return "Orfeo: ¿confirmas " + (o ? o.pendingIntent : "") + "? Di «confirmo» o «cancela»";
        default:
            return "Orfeo: listo · " + (o ? o.catalog : 0) + " órdenes" + (o && o.profile !== "default" ? " · perfil " + o.profile : "") + (root.woken ? " · te escucho" : "") + (root.remote ? " · modelos fuera de este equipo" : "");
        }
    }

    readonly property var sessions: orfeo && orfeo.connected ? orfeo.sessions : []
    // The session badge under the pointer, whose tip wins over the icon's.
    property var hoveredSession: null
    // The icon's own tip is up, which follows the state as it changes.
    property bool _iconTip: false

    function sessionTip(session) {
        const o = orfeo;
        const state = o ? o.sessionState(session.state) : session.state;
        return (session.pet ? session.pet + " " : "") + (session.name || "") + " · " + state + (session.focused ? " · la actual" : "") + (session.auto ? " · modo auto" : "");
    }

    // A session's menu (D-172): show it, close it, or switch its mode, each as the
    // phrase would; showing or a mode switch focuses it first.
    function openSessionMenu(session, anchor) {
        const screen = root.parentScreen || Screen;
        const pos = anchor.mapToGlobal(anchor.width / 2, anchor.height);
        sessionMenu.session = session;
        sessionMenu.open(screen, pos.x - (screen.x || 0), pos.y - (screen.y || 0), false);
    }

    DContextMenu {
        id: sessionMenu

        property var session: ({})

        layerNamespace: "dms:orfeo-session-menu"
        menuItems: {
            const o = root.orfeo;
            const one = sessionMenu.session;
            if (!o || !one.id)
                return [];
            return [
                {
                    "type": "item",
                    "icon": "swap_horiz",
                    "text": "Cambiar a " + (one.name || "la sesión"),
                    "enabled": one.focused !== true,
                    "action": () => o.focusSession(one.id)
                },
                {
                    "type": "item",
                    "icon": "terminal",
                    "text": "Mostrar",
                    "enabled": o.intentPhrase("session_show").length > 0,
                    "action": () => o.sessionIntent(one.id, "session_show")
                },
                {
                    "type": "item",
                    "icon": one.auto ? "pan_tool" : "bolt",
                    "text": one.auto ? "Volver al modo normal" : "Activar el modo auto",
                    "enabled": o.intentPhrase(one.auto ? "session_auto_off" : "session_auto_on").length > 0,
                    "action": () => o.sessionIntent(one.id, one.auto ? "session_auto_off" : "session_auto_on")
                },
                {
                    "type": "separator"
                },
                {
                    "type": "item",
                    "icon": "close",
                    "text": "Cerrar la sesión",
                    "action": () => o.closeSession(one.id)
                }
            ];
        }
    }

    function showTip(target, hovered, text) {
        _iconTip = hovered && !text;
        if (!hovered) {
            if (tip.item)
                tip.item.hide();
            tip.active = false;
            return;
        }
        tip.active = true;
        const screen = root.parentScreen || Screen;
        if (root.isVertical) {
            const pos = target.mapToItem(null, target.width / 2, target.height / 2);
            const isLeft = root.axis?.edge === "left";
            const x = isLeft ? (root.barThickness + root.barSpacing + Theme.spacingXS) : (screen.width - root.barThickness - root.barSpacing - Theme.spacingXS);
            tip.item.show(text || root.tooltipText, x, pos.y, screen, isLeft, !isLeft);
        } else {
            const pos = target.mapToItem(null, target.width / 2, 0);
            const isBottom = root.axis?.edge === "bottom";
            const tipHeight = Theme.fontSizeSmall * 1.5 + Theme.spacingS * 2;
            const y = isBottom ? (screen.height - root.barThickness - root.barSpacing - Theme.spacingXS - tipHeight) : (root.barThickness + root.barSpacing + Theme.spacingXS);
            tip.item.show(text || root.tooltipText, pos.x, y, screen, false, false);
        }
    }

    onTooltipTextChanged: {
        if (_iconTip && tip.item && tip.item.shown)
            tip.item.text = tooltipText;
    }

    Loader {
        id: tip
        active: false
        sourceComponent: DTooltip {}
    }

    // One running voice session beside the bar's icon (D-172): its pet, a slow bob while it
    // works, a pulse while a call of its waits for «confirmo», a dot while its answer is
    // unheard, and a mark under the focused one. Left click focuses it; right click asks
    // the widget for the session's menu.
    component SessionBadge: Item {
        id: badge

        property var widget: null
        property var session: ({})
        readonly property string runState: session.state || "idle"
        readonly property real size: widget ? widget.iconSize * 0.8 : 14

        signal menuRequested(var session, Item anchor)

        implicitWidth: size + 4
        implicitHeight: size + 6

        Rectangle {
            id: halo

            anchors.centerIn: pet
            width: badge.size + 4
            height: width
            radius: width / 2
            color: "transparent"
            border.width: 1.5
            border.color: Theme.warning
            visible: badge.runState === "waiting"

            SequentialAnimation on opacity {
                running: halo.visible
                loops: Animation.Infinite
                alwaysRunToEnd: true

                NumberAnimation {
                    to: 0.25
                    duration: 500
                    easing.type: Easing.InOutSine
                }
                NumberAnimation {
                    to: 1
                    duration: 500
                    easing.type: Easing.InOutSine
                }
            }
        }

        StyledText {
            id: pet

            anchors.horizontalCenter: parent.horizontalCenter
            y: 1
            text: badge.session.pet || "•"
            font.pixelSize: badge.size
            opacity: badge.session.focused || badge.runState !== "idle" ? 1 : 0.7

            transform: Translate {
                id: bob
            }

            SequentialAnimation {
                running: badge.runState === "working"
                loops: Animation.Infinite
                alwaysRunToEnd: true

                NumberAnimation {
                    target: bob
                    property: "y"
                    to: -2
                    duration: 900
                    easing.type: Easing.InOutSine
                }
                NumberAnimation {
                    target: bob
                    property: "y"
                    to: 1
                    duration: 900
                    easing.type: Easing.InOutSine
                }
                NumberAnimation {
                    target: bob
                    property: "y"
                    to: 0
                    duration: 300
                    easing.type: Easing.InOutSine
                }
            }

            SequentialAnimation on scale {
                running: badge.runState === "waiting"
                loops: Animation.Infinite
                alwaysRunToEnd: true

                NumberAnimation {
                    to: 1.18
                    duration: 500
                    easing.type: Easing.InOutSine
                }
                NumberAnimation {
                    to: 1
                    duration: 500
                    easing.type: Easing.InOutSine
                }
            }
        }

        Rectangle {
            anchors.right: parent.right
            anchors.top: parent.top
            width: 6
            height: 6
            radius: 3
            color: Theme.primary
            border.width: 1
            border.color: Theme.surface
            visible: badge.runState === "unread"
        }

        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            width: badge.size * 0.6
            height: 2
            radius: 1
            color: Theme.primary
            visible: badge.session.focused === true
        }

        MouseArea {
            id: area

            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            acceptedButtons: Qt.LeftButton | Qt.RightButton
            onClicked: mouse => {
                if (!badge.widget || !badge.widget.orfeo)
                    return;
                if (mouse.button === Qt.RightButton)
                    badge.menuRequested(badge.session, badge);
                else
                    badge.widget.orfeo.focusSession(badge.session.id);
            }
            onContainsMouseChanged: {
                if (!badge.widget)
                    return;
                badge.widget.hoveredSession = containsMouse ? badge.session : null;
                badge.widget.showTip(badge, containsMouse, badge.widget.sessionTip(badge.session));
            }
        }

        Accessible.role: Accessible.Button
        Accessible.name: (session.name || "") + ", " + (widget && widget.orfeo ? widget.orfeo.sessionState(runState) : runState)
        Accessible.onPressAction: {
            if (widget && widget.orfeo)
                widget.orfeo.focusSession(session.id);
        }
    }

    horizontalBarPill: Component {
        Row {
            id: hrow

            spacing: Theme.spacingXS

            OrfeoPillIcon {
                widget: root
                anchors.verticalCenter: parent.verticalCenter
            }

            Repeater {
                model: root.sessions

                SessionBadge {
                    required property var modelData

                    anchors.verticalCenter: parent.verticalCenter
                    widget: root
                    session: modelData
                    onMenuRequested: (session, anchor) => root.openSessionMenu(session, anchor)
                }
            }

            DIcon {
                anchors.verticalCenter: parent.verticalCenter
                visible: root.woken
                name: "hearing"
                size: root.iconSize * 0.7
                color: Theme.primary
            }

            DIcon {
                anchors.verticalCenter: parent.verticalCenter
                visible: root.remote
                name: root.remoteIcon
                size: root.iconSize * 0.7
                color: Theme.warning
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                visible: root.look === "pending"
                text: root.orfeo ? String(Math.ceil(root.orfeo.pendingLeft)) : ""
                font.pixelSize: root.textSize
                font.weight: Font.Medium
                color: Theme.warning
            }

            HoverHandler {
                onHoveredChanged: {
                    if (!hovered || !root.hoveredSession)
                        root.showTip(hrow, hovered);
                }
            }
        }
    }

    verticalBarPill: Component {
        Column {
            id: vcol

            spacing: 0

            OrfeoPillIcon {
                widget: root
                anchors.horizontalCenter: parent.horizontalCenter
            }

            Repeater {
                model: root.sessions

                SessionBadge {
                    required property var modelData

                    anchors.horizontalCenter: parent.horizontalCenter
                    widget: root
                    session: modelData
                    onMenuRequested: (session, anchor) => root.openSessionMenu(session, anchor)
                }
            }

            DIcon {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: root.woken
                name: "hearing"
                size: root.iconSize * 0.7
                color: Theme.primary
            }

            DIcon {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: root.remote
                name: root.remoteIcon
                size: root.iconSize * 0.7
                color: Theme.warning
            }

            StyledText {
                anchors.horizontalCenter: parent.horizontalCenter
                visible: root.look === "pending"
                text: root.orfeo ? String(Math.ceil(root.orfeo.pendingLeft)) : ""
                font.pixelSize: root.textSize
                font.weight: Font.Medium
                color: Theme.warning
            }

            HoverHandler {
                onHoveredChanged: {
                    if (!hovered || !root.hoveredSession)
                        root.showTip(vcol, hovered);
                }
            }
        }
    }

    popoutWidth: 480
    popoutHeight: 680

    popoutContent: Component {
        OrfeoPopout {
            orfeo: root.orfeo
            availableHeight: root.popoutHeight
        }
    }
}
