import QtQuick
import QtQuick.Shapes
import qs.Common
import qs.Widgets
import qs.DCommon.Widgets

// DMS's own OSD surface (2.2 or later): overlay layer, no keyboard focus, at the user's OSD position
// (Settings → OSD), and it yields to or replaces the other OSDs on that screen.
//
// One card whose shape follows `spec.kind` (D-139): listening, thinking, done, plan,
// confirm, choice, answer, a listing (D-201), or a plain message. A field the daemon
// did not send hides its part of the card.
DOSD {
    id: root

    property var orfeo: null
    readonly property var spec: orfeo ? orfeo.osd : ({})
    readonly property string kind: spec.kind || "message"
    readonly property bool busy: !!spec.busy && root.attached
    // An answer, or a listing's, which opens the same way: the question, then the reply.
    readonly property bool answering: kind === "answer" || kind === "list"
    readonly property var listing: orfeo ? orfeo.listing : null
    readonly property bool listShown: kind === "list" && !!listing
    readonly property bool english: spec.lang === "en"
    readonly property int rowsShown: 5
    // The first rows, and the one picked in their last place when it is further down.
    readonly property var rows: {
        if (!listShown)
            return [];
        const items = listing.items;
        const first = items.slice(0, rowsShown);
        const focus = orfeo.listingFocus;
        if (focus <= rowsShown)
            return first;
        const picked = items.find(item => item.n === focus);
        return picked ? first.slice(0, rowsShown - 1).concat([picked]) : first;
    }

    osdKind: "orfeo"
    // Clicks are taken only on a list card, and only inside it (D-201): every other card
    // lets them through to the window under it, as D-195 kept the whole OSD.
    enableMouseInteraction: listShown
    // DMS hosts every OSD on one surface, which takes clicks inside `maskItem`: DOSD's own,
    // the whole card, is hidden by this one.
    readonly property Item maskItem: listShown ? root.contentLoader : null
    // The daemon decides when it goes: a held press or a pending question stays up.
    autoHideInterval: 3600000
    osdWidth: Math.min(listShown ? 560 : 480, (screen ? screen.width : 1280) - Theme.spacingXL * 2)
    osdHeight: contentLoader.item ? contentLoader.item.implicitHeight : Theme.osdHeight
    surfaceRadius: Theme.cornerRadiusXL

    Behavior on osdHeight {
        NumberAnimation {
            duration: Theme.shortDuration
            easing.type: Easing.InOutCubic
        }
    }

    function toneColor(tone) {
        switch (tone) {
        case "primary":
            return Theme.primary;
        case "tertiary":
            return Theme.tertiary;
        case "success":
            return Theme.success;
        case "warning":
            return Theme.warning;
        case "error":
            return Theme.error;
        default:
            return Theme.surfaceVariantText;
        }
    }

    function trustLabel(trust) {
        return trust === "cloud" ? "nube" : trust === "lan" ? "LAN" : "local";
    }

    Connections {
        target: root.orfeo

        function onOsdShow() {
            if (root.screen && root.screen.name === root.orfeo.osdScreen)
                root.show();
            else if (root.shouldBeVisible)
                root.hide();
        }

        function onOsdHide() {
            if (root.shouldBeVisible)
                root.hide();
        }
    }

    // A small rounded label: a router layer, the model that answered, a hint to say.
    component Chip: Rectangle {
        id: chip

        property string text: ""
        property color tint: Theme.surfaceVariantText
        property bool filled: false
        property bool outlined: false
        property bool struck: false
        property bool mono: false
        property real maxWidth: Infinity

        width: Math.min(chipText.implicitWidth, maxWidth) + Theme.spacingS * 2
        height: chipText.implicitHeight + 6
        radius: height / 2
        color: filled ? tint : outlined ? "transparent" : Theme.withAlpha(tint, 0.14)
        border.width: outlined ? 1 : 0
        border.color: Theme.withAlpha(tint, 0.7)

        StyledText {
            id: chipText

            anchors.centerIn: parent
            width: Math.min(implicitWidth, chip.maxWidth)
            text: chip.text
            elide: Text.ElideRight
            font.pixelSize: Theme.fontSizeSmall - 1
            font.weight: Font.Medium
            font.strikeout: chip.struck
            font.family: chip.mono ? Theme.monoFontFamily : Theme.fontFamily
            color: chip.filled ? Theme.surface : chip.tint
            opacity: chip.struck ? 0.6 : 1
        }
    }

    // A press that sends the daemon's phrase, and shows it, «say», so the words are
    // learned by clicking (D-201).
    component SayButton: Rectangle {
        id: button

        property string label: ""
        property string say: ""
        property bool filled: false
        property bool tinted: false
        property bool small: false
        property color tint: Theme.primary

        signal clicked

        width: buttonRow.implicitWidth + Theme.spacingM * 2
        height: small ? 30 : 36
        radius: height / 2
        color: filled ? tint : tinted ? Theme.withAlpha(tint, buttonArea.containsMouse ? 0.2 : 0.12) : Theme.withAlpha(Theme.surfaceText, buttonArea.containsMouse ? 0.08 : 0)
        border.width: filled || tinted ? 0 : 1
        border.color: Theme.withAlpha(Theme.surfaceText, 0.22)

        Row {
            id: buttonRow

            anchors.centerIn: parent
            spacing: 6

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                text: button.label
                font.pixelSize: button.small ? Theme.fontSizeSmall : Theme.fontSizeSmall + 1
                font.weight: Font.Medium
                color: button.filled ? Theme.primaryText : button.tinted ? button.tint : Theme.surfaceText
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                visible: button.say.length > 0
                text: "«" + button.say + "»"
                font.pixelSize: Theme.fontSizeSmall - 1
                color: button.filled ? Theme.withAlpha(Theme.primaryText, 0.75) : Theme.surfaceVariantText
            }
        }

        MouseArea {
            id: buttonArea

            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: button.clicked()
        }

        Accessible.role: Accessible.Button
        Accessible.name: button.label
        Accessible.onPressAction: button.clicked()
    }

    // One listed item: a press picks it; picked, it is highlighted with its actions.
    component ListRow: Item {
        id: row

        property var item: ({})
        property bool picked: false
        readonly property var actions: item.actions || []
        // A mail, or a to-do kept from one.
        readonly property bool mail: String(item.kind || "").indexOf("mail.") === 0 || String(item.origin || "").indexOf("mail.") === 0
        readonly property color dueTint: item.section === "over" ? Theme.warning : item.section === "today" ? Theme.primary : Theme.surfaceVariantText

        signal said(string phrase)

        height: rowHead.height + (actionFlow.visible ? actionFlow.height + Theme.spacingM : 0)

        Rectangle {
            anchors.fill: parent
            radius: Theme.cornerRadius
            color: row.picked ? Theme.surfaceContainerHigh : rowArea.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.05) : "transparent"
            border.width: row.picked ? 1 : 0
            border.color: Theme.withAlpha(Theme.primary, 0.35)
        }

        Item {
            id: rowHead

            width: parent.width
            height: 44

            Rectangle {
                id: number

                x: Theme.spacingM
                anchors.verticalCenter: parent.verticalCenter
                width: 26
                height: 26
                radius: 13
                color: row.picked ? Theme.primary : Theme.withAlpha(Theme.surfaceText, 0.08)

                StyledText {
                    anchors.centerIn: parent
                    text: String(row.item.n || "")
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Font.DemiBold
                    color: row.picked ? Theme.primaryText : Theme.surfaceText
                }
            }

            DIcon {
                id: mailIcon

                x: number.x + number.width + Theme.spacingM
                anchors.verticalCenter: parent.verticalCenter
                visible: row.mail
                name: "mail"
                size: 16
                color: Theme.surfaceVariantText
            }

            StyledText {
                readonly property real start: (mailIcon.visible ? mailIcon.x + mailIcon.width : number.x + number.width) + Theme.spacingM

                x: start
                anchors.verticalCenter: parent.verticalCenter
                width: (due.visible ? due.x - Theme.spacingM : parent.width - Theme.spacingM) - start
                text: row.item.label || ""
                font.pixelSize: Theme.fontSizeMedium
                font.strikeout: row.item.acted === "done"
                color: Theme.surfaceText
                opacity: row.item.acted ? 0.6 : 1
                elide: Text.ElideRight
                maximumLineCount: 2
            }

            StyledText {
                id: due

                anchors.right: parent.right
                anchors.rightMargin: Theme.spacingM
                anchors.verticalCenter: parent.verticalCenter
                visible: text.length > 0
                text: (row.item.due || "") + (row.item.repeat ? " ↻" : "")
                font.pixelSize: Theme.fontSizeSmall
                color: row.dueTint
            }

            MouseArea {
                id: rowArea

                anchors.fill: parent
                enabled: !!row.item.pick
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: row.said(row.item.pick)
            }

            Accessible.role: Accessible.Button
            Accessible.name: (row.item.n || "") + ". " + (row.item.label || "")
            Accessible.onPressAction: row.said(row.item.pick)
        }

        Flow {
            id: actionFlow

            x: number.x + number.width + Theme.spacingM
            y: rowHead.height
            width: parent.width - x - Theme.spacingM
            spacing: Theme.spacingS
            visible: row.picked && row.actions.length > 0

            Repeater {
                model: row.actions

                SayButton {
                    required property var modelData

                    label: modelData.label || ""
                    say: modelData.say || ""
                    filled: modelData.suggested === true
                    tint: modelData.risk === "yellow" ? Theme.warning : Theme.primary
                    onClicked: row.said(modelData.take || "")
                }
            }
        }
    }

    content: Item {
        id: body

        HoverHandler {
            onHoveredChanged: {
                if (root.orfeo && root.listShown)
                    root.orfeo.osdHovered = hovered;
            }
        }

        readonly property color accent: root.toneColor(root.spec.tone)
        readonly property real pad: Theme.spacingL
        readonly property bool red: root.kind === "confirm" && root.spec.tone === "error"

        implicitHeight: Math.max(Theme.osdHeight, layout.implicitHeight + pad * 2)

        // A red question tints the whole card (and its edge) in the error colour.
        Rectangle {
            anchors.fill: parent
            radius: root.surfaceRadius
            color: Theme.withAlpha(Theme.error, 0.1)
            border.width: 1
            border.color: Theme.withAlpha(Theme.error, 0.5)
            opacity: body.red ? 1 : 0

            Behavior on opacity {
                NumberAnimation {
                    duration: Theme.shortDuration
                    easing.type: Easing.InOutQuad
                }
            }
        }

        Column {
            id: layout

            x: body.pad
            y: body.pad
            width: body.width - body.pad * 2
            spacing: Theme.spacingM

            // --- header: badge, texts, and the countdown ring of a red question -----

            Row {
                id: header

                width: parent.width
                spacing: Theme.spacingM

                Rectangle {
                    id: badge

                    readonly property bool pulsing: root.busy && !bars.visible

                    width: 44
                    height: 44
                    radius: 22
                    anchors.verticalCenter: root.kind === "listening" || root.kind === "done" ? parent.verticalCenter : undefined
                    color: Theme.withAlpha(body.accent, 0.16)

                    Behavior on color {
                        ColorAnimation {
                            duration: Theme.shortDuration
                        }
                    }

                    DIcon {
                        anchors.centerIn: parent
                        visible: !root.spec.pet
                        name: root.spec.icon || "mic"
                        size: Theme.iconSize
                        color: body.accent
                        filled: true
                    }

                    // A voice session's card shows the session's pet in its place (D-172).
                    StyledText {
                        anchors.centerIn: parent
                        visible: !!root.spec.pet
                        text: root.spec.pet || ""
                        font.pixelSize: Theme.iconSize
                    }

                    SequentialAnimation on opacity {
                        running: badge.pulsing
                        loops: Animation.Infinite
                        alwaysRunToEnd: true

                        NumberAnimation {
                            to: 0.45
                            duration: 600
                            easing.type: Easing.InOutSine
                        }
                        NumberAnimation {
                            to: 1
                            duration: 600
                            easing.type: Easing.InOutSine
                        }
                    }
                }

                Column {
                    id: texts

                    width: parent.width - badge.width - parent.spacing - (ring.visible ? ring.width + parent.spacing : 0)
                    anchors.verticalCenter: root.kind === "listening" || root.kind === "done" ? parent.verticalCenter : undefined
                    spacing: Theme.spacingXS

                    // An answer opens with the question, small, and who answered it.
                    Item {
                        width: parent.width
                        height: Math.max(questionText.implicitHeight, answerChip.height)
                        visible: root.answering

                        StyledText {
                            id: questionText

                            width: parent.width - (answerChip.visible ? answerChip.width + Theme.spacingS : 0) - (answerItem.visible ? answerItem.width + Theme.spacingS : 0)
                            anchors.verticalCenter: parent.verticalCenter
                            text: root.spec.quote || ""
                            font.pixelSize: Theme.fontSizeSmall
                            color: Theme.surfaceVariantText
                            elide: Text.ElideRight
                        }

                        Chip {
                            id: answerChip

                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            visible: !!root.spec.badge
                            text: root.spec.badge || ""
                            tint: root.spec.badgeRemote ? Theme.warning : Theme.surfaceVariantText
                        }

                        // What was read, when an offer or the focus item named it (D-195).
                        Chip {
                            id: answerItem

                            anchors.right: answerChip.visible ? answerChip.left : parent.right
                            anchors.rightMargin: answerChip.visible ? Theme.spacingS : 0
                            anchors.verticalCenter: parent.verticalCenter
                            visible: !!root.spec.item
                            text: "→ «" + (root.spec.item || "") + "»"
                        }
                    }

                    Row {
                        width: parent.width
                        spacing: Theme.spacingS
                        visible: !root.answering

                        StyledText {
                            id: title

                            readonly property real room: parent.width - (titleChip.visible ? titleChip.width + parent.spacing : 0) - (itemChip.visible ? itemChip.width + parent.spacing : 0) - (counter.visible ? counter.width + parent.spacing : 0)

                            width: Math.min(implicitWidth, room)
                            text: root.kind === "plan" && root.spec.quote ? "«" + root.spec.quote + "»" : (root.spec.title || "")
                            font.pixelSize: root.kind === "done" || root.kind === "confirm" ? Theme.fontSizeXLarge : Theme.fontSizeLarge
                            font.weight: Font.Medium
                            color: Theme.surfaceText
                            elide: Text.ElideRight
                            wrapMode: root.kind === "confirm" ? Text.Wrap : Text.NoWrap
                            maximumLineCount: root.kind === "confirm" ? 4 : 2
                        }

                        // Which layer resolved it (D-072): "LLM", or "LLM · LAN/nube" in
                        // the warning colour when the text left this machine. While
                        // listening, the window focused at the press ("→ kitty", D-143).
                        Chip {
                            id: titleChip

                            readonly property string target: root.kind === "listening" && root.spec.target ? "→ " + root.spec.target : ""

                            anchors.verticalCenter: title.verticalCenter
                            visible: (!!root.spec.badge || target.length > 0) && root.kind !== "thinking"
                            text: root.spec.badge || target
                            tint: root.spec.badgeRemote ? Theme.warning : Theme.surfaceVariantText
                        }

                        // The item an action was on, reached through an offer or the
                        // focus item: "→ «Factura de octubre»" (D-195).
                        Chip {
                            id: itemChip

                            anchors.verticalCenter: title.verticalCenter
                            visible: !!root.spec.item && root.kind !== "listening" && root.kind !== "thinking"
                            text: "→ «" + (root.spec.item || "") + "»"
                        }

                        // A plan's progress: "2 de 3" once it has ended, the count so far
                        // while it runs.
                        StyledText {
                            id: counter

                            readonly property var steps: root.spec.steps || []
                            readonly property int total: root.orfeo ? root.orfeo.planTotal : 0

                            anchors.verticalCenter: title.verticalCenter
                            visible: root.kind === "plan" && steps.length > 0
                            text: total > 0 ? "%1 de %2".arg(Math.min(steps.length, total)).arg(total) : "paso %1".arg(steps.length + (root.busy ? 1 : 0))
                            font.pixelSize: Theme.fontSizeSmall
                            color: Theme.surfaceVariantText
                        }
                    }

                    // A plan's state ("Planeando…", "Plan hecho") under the request.
                    StyledText {
                        width: parent.width
                        visible: root.kind === "plan" && !!root.spec.quote && text.length > 0
                        text: root.spec.title || ""
                        font.pixelSize: Theme.fontSizeSmall
                        color: body.accent
                        elide: Text.ElideRight
                    }

                    // Listening: the microphone's level, one bar per 50 ms, newest right.
                    Row {
                        id: bars

                        readonly property var levels: root.orfeo ? root.orfeo.micLevels : []
                        readonly property int count: root.orfeo ? root.orfeo.levelBars : 28

                        height: 28
                        spacing: 2
                        visible: root.kind === "listening" && levels.length > 0

                        Repeater {
                            model: bars.count

                            Rectangle {
                                required property int index

                                readonly property int at: bars.levels.length - bars.count + index
                                readonly property real level: at >= 0 ? bars.levels[at] : 0

                                anchors.verticalCenter: parent.verticalCenter
                                width: 3
                                height: Math.max(3, level * bars.height)
                                radius: 1.5
                                color: body.accent
                                opacity: 0.35 + 0.65 * level

                                Behavior on height {
                                    NumberAnimation {
                                        duration: 90
                                        easing.type: Easing.OutQuad
                                    }
                                }
                            }
                        }
                    }

                    // Thinking: a soft shimmer sweeping under the title while busy.
                    Item {
                        id: shimmer

                        width: parent.width
                        height: 3
                        clip: true
                        visible: root.kind === "thinking"

                        Rectangle {
                            anchors.fill: parent
                            radius: height / 2
                            color: Theme.withAlpha(Theme.tertiary, 0.15)
                        }

                        Rectangle {
                            id: sweep

                            width: parent.width * 0.35
                            height: parent.height
                            radius: height / 2
                            gradient: Gradient {
                                orientation: Gradient.Horizontal

                                GradientStop {
                                    position: 0
                                    color: Theme.withAlpha(Theme.tertiary, 0)
                                }
                                GradientStop {
                                    position: 0.5
                                    color: Theme.tertiary
                                }
                                GradientStop {
                                    position: 1
                                    color: Theme.withAlpha(Theme.tertiary, 0)
                                }
                            }

                            NumberAnimation on x {
                                running: shimmer.visible && root.busy
                                loops: Animation.Infinite
                                from: -sweep.width
                                to: shimmer.width
                                duration: 1300
                                easing.type: Easing.InOutQuad
                            }
                        }
                    }

                    // The router's layers in force, cheapest first, the one at work
                    // filled (D-143): the templates until a `thinking` event names
                    // another. A layer outside the router (vision, the search, the text
                    // model, the reader, the voice session) shows only while it works.
                    Row {
                        id: layerRow

                        readonly property string working: root.orfeo ? root.orfeo.thinkingLayer : ""
                        readonly property string workingTrust: root.orfeo ? root.orfeo.thinkingTrust : ""
                        readonly property var others: ({
                                "vision": "Visión",
                                "search": "Búsqueda",
                                "text": "Texto",
                                "reader": "Lector",
                                "session": "Sesión"
                            })

                        spacing: Theme.spacingXS
                        visible: root.kind === "thinking" && (!!root.spec.layers || working.length > 0)

                        Chip {
                            visible: !!root.spec.layers
                            text: "Plantillas"
                            filled: layerRow.working === ""
                        }

                        Chip {
                            readonly property var model_: root.orfeo ? root.orfeo.layers.slot : undefined

                            visible: !!model_ && (!!root.spec.layers || layerRow.working === "slot")
                            text: model_ ? "LLM · " + root.trustLabel(model_.trust) : ""
                            tint: model_ && model_.trust !== "local" ? Theme.warning : Theme.surfaceVariantText
                            filled: layerRow.working === "slot"
                        }

                        Chip {
                            readonly property var model_: root.orfeo ? root.orfeo.layers.agent : undefined

                            visible: !!model_ && (!!root.spec.layers || layerRow.working === "agent")
                            text: "Agente"
                            tint: model_ && model_.trust !== "local" ? Theme.warning : Theme.surfaceVariantText
                            filled: layerRow.working === "agent"
                        }

                        Chip {
                            readonly property string name: layerRow.others[layerRow.working] || ""
                            readonly property string trust: layerRow.workingTrust

                            visible: name.length > 0
                            text: trust ? name + " · " + root.trustLabel(trust) : name
                            tint: trust && trust !== "local" ? Theme.warning : Theme.surfaceVariantText
                            filled: true
                        }
                    }

                    // An answer, large: what the user asked for. A listing's says what
                    // it found, its rows below, until an action lists it anew.
                    StyledText {
                        width: parent.width
                        visible: root.answering && text.length > 0
                        text: !root.listShown || root.spec.listing === root.listing.id ? (root.spec.detail || "") : ""
                        font.pixelSize: text.length > 90 || root.listShown ? Theme.fontSizeLarge : Theme.fontSizeXLarge
                        font.weight: Font.Medium
                        color: Theme.surfaceText
                        wrapMode: Text.Wrap
                        maximumLineCount: root.listShown ? 3 : 6
                        elide: Text.ElideRight
                    }

                    // What was said: under the result when done, the words being worked
                    // on while thinking; a plan or an answer shows it elsewhere.
                    StyledText {
                        width: parent.width
                        visible: text.length > 0 && root.kind !== "plan" && !root.answering
                        text: root.spec.quote ? "«" + root.spec.quote + "»" : ""
                        font.pixelSize: root.kind === "done" ? Theme.fontSizeSmall : Theme.fontSizeMedium
                        font.italic: true
                        color: root.kind === "done" ? Theme.surfaceVariantText : Theme.surfaceText
                        wrapMode: Text.Wrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                    }

                    StyledText {
                        width: parent.width
                        visible: text.length > 0 && !root.answering
                        text: root.spec.detail || ""
                        font.pixelSize: Theme.fontSizeSmall
                        color: Theme.surfaceVariantText
                        wrapMode: Text.Wrap
                        maximumLineCount: 4
                        elide: Text.ElideRight
                    }

                    StyledText {
                        width: parent.width
                        visible: text.length > 0 && root.kind !== "confirm"
                        text: root.spec.note || ""
                        font.pixelSize: Theme.fontSizeSmall
                        color: body.accent
                        wrapMode: Text.Wrap
                    }
                }

                // A red question's countdown, the seconds left in the middle.
                Item {
                    id: ring

                    readonly property real total: root.orfeo ? root.orfeo.pendingTotal : 0
                    readonly property real secondsLeft: root.orfeo ? root.orfeo.pendingLeft : 0
                    readonly property real fraction: total > 0 ? Math.max(0, Math.min(1, secondsLeft / total)) : 0

                    width: 48
                    height: 48
                    visible: root.kind === "confirm" && !!root.spec.countdown && !!root.orfeo && root.orfeo.pendingActive

                    Shape {
                        anchors.fill: parent
                        preferredRendererType: Shape.CurveRenderer

                        ShapePath {
                            fillColor: "transparent"
                            strokeColor: Theme.withAlpha(body.accent, 0.2)
                            strokeWidth: 4

                            PathAngleArc {
                                centerX: ring.width / 2
                                centerY: ring.height / 2
                                radiusX: ring.width / 2 - 3
                                radiusY: ring.height / 2 - 3
                                startAngle: -90
                                sweepAngle: 360
                            }
                        }

                        ShapePath {
                            fillColor: "transparent"
                            strokeColor: body.accent
                            strokeWidth: 4
                            capStyle: ShapePath.RoundCap

                            PathAngleArc {
                                centerX: ring.width / 2
                                centerY: ring.height / 2
                                radiusX: ring.width / 2 - 3
                                radiusY: ring.height / 2 - 3
                                startAngle: -90
                                sweepAngle: 360 * ring.fraction
                            }
                        }
                    }

                    StyledText {
                        anchors.centerIn: parent
                        text: String(Math.ceil(ring.secondsLeft))
                        font.pixelSize: Theme.fontSizeMedium
                        font.weight: Font.Bold
                        color: body.accent
                    }
                }
            }

            // --- below the header, full width ------------------------------------------

            // A red question: the exact argv that «confirmo» runs.
            Rectangle {
                width: parent.width
                height: argvText.implicitHeight + Theme.spacingS * 2
                radius: Theme.cornerRadiusS
                visible: root.kind === "confirm" && argvText.text.length > 0
                color: Theme.withAlpha(Theme.surfaceText, 0.06)
                border.width: 1
                border.color: Theme.withAlpha(body.accent, 0.3)

                StyledText {
                    id: argvText

                    x: Theme.spacingS
                    y: Theme.spacingS
                    width: parent.width - Theme.spacingS * 2
                    text: (root.spec.argv || []).map(a => /^[\w@%+=:,./-]+$/.test(a) ? a : "'" + String(a).replace(/'/g, "'\\''") + "'").join(" ")
                    font.family: Theme.monoFontFamily
                    font.pixelSize: Theme.fontSizeSmall
                    color: Theme.surfaceText
                    wrapMode: Text.WrapAnywhere
                    maximumLineCount: 4
                    elide: Text.ElideRight
                }
            }

            // How to answer it: the words, as pills; a session's held call names its own
            // (D-172), the first one filled.
            Row {
                spacing: Theme.spacingS
                visible: root.kind === "confirm"

                Repeater {
                    model: root.spec.answers || ["«confirmo»", "«cancela»"]

                    Chip {
                        required property var modelData
                        required property int index

                        text: modelData
                        tint: index === 0 ? body.accent : Theme.surfaceText
                        filled: index === 0
                        outlined: index > 0
                    }
                }
            }

            // The agent's plan (D-116): a stepper, one circle per step joined by a line,
            // and an outlined one for the step under way while the plan runs.
            Column {
                id: stepper

                readonly property var rows: {
                    const steps = root.spec.steps || [];
                    return root.kind === "plan" && root.busy ? steps.concat([{
                            "index": steps.length + 1,
                            "intent": "",
                            "label": "…",
                            "outcome": "running",
                            "detail": ""
                        }]) : steps;
                }

                width: parent.width
                spacing: 0
                visible: rows.length > 0

                Repeater {
                    model: stepper.rows

                    Item {
                        id: stepRow

                        required property var modelData
                        required property int index

                        readonly property bool last: index === stepper.rows.length - 1
                        readonly property string outcome: modelData.outcome || "ran"
                        readonly property color tint: {
                            switch (outcome) {
                            case "failed":
                            case "refused":
                                return Theme.error;
                            case "pending":
                                return Theme.warning;
                            case "running":
                                return Theme.primary;
                            default:
                                return Theme.success;
                            }
                        }

                        width: stepper.width
                        height: Math.max(26, stepTexts.implicitHeight + Theme.spacingS)

                        Rectangle {
                            x: 9
                            y: 20
                            width: 2
                            height: parent.height - 20
                            visible: !stepRow.last
                            color: Theme.withAlpha(Theme.surfaceVariantText, 0.3)
                        }

                        Rectangle {
                            id: dot

                            x: 0
                            y: 0
                            width: 20
                            height: 20
                            radius: 10
                            readonly property bool solid: stepRow.outcome === "ran" || stepRow.outcome === "answered" || stepRow.outcome === "failed"
                            color: solid ? stepRow.tint : "transparent"
                            border.width: solid ? 0 : 2
                            border.color: stepRow.tint

                            DIcon {
                                anchors.centerIn: parent
                                visible: stepRow.outcome !== "running"
                                name: ({ "failed": "close", "refused": "block", "pending": "question_mark", "answered": "lightbulb" })[stepRow.outcome] || "check"
                                size: 14
                                color: dot.solid ? Theme.surface : stepRow.tint
                            }

                            SequentialAnimation on opacity {
                                running: stepRow.outcome === "running" && root.attached
                                loops: Animation.Infinite
                                alwaysRunToEnd: true

                                NumberAnimation {
                                    to: 0.35
                                    duration: 600
                                    easing.type: Easing.InOutSine
                                }
                                NumberAnimation {
                                    to: 1
                                    duration: 600
                                    easing.type: Easing.InOutSine
                                }
                            }
                        }

                        Column {
                            id: stepTexts

                            x: dot.width + Theme.spacingS
                            width: parent.width - x
                            spacing: 0

                            StyledText {
                                width: parent.width
                                text: (typeof stepRow.modelData.index === "number" ? stepRow.modelData.index + ". " : "") + (stepRow.modelData.label || stepRow.modelData.intent || "")
                                font.pixelSize: Theme.fontSizeSmall + 1
                                color: Theme.surfaceText
                                elide: Text.ElideRight
                            }

                            StyledText {
                                width: parent.width
                                visible: text.length > 0
                                text: stepRow.modelData.detail || (stepRow.modelData.label && stepRow.modelData.intent !== stepRow.modelData.label ? stepRow.modelData.intent : "")
                                font.pixelSize: Theme.fontSizeSmall - 1
                                color: Theme.surfaceVariantText
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }

            // Done, and «deshaz» would undo it: say so. Undo has no time limit (D-048),
            // so nothing counts down.
            Chip {
                visible: root.kind === "done" && root.spec.undo === true
                text: "«deshaz» para deshacerlo"
                tint: Theme.success
            }

            // Said aloud: a small wave while the voice speaks, and how to read more.
            Row {
                spacing: Theme.spacingS
                visible: root.answering && (wave.visible || moreHint.visible)

                Row {
                    id: wave

                    anchors.verticalCenter: parent.verticalCenter
                    height: 14
                    spacing: 2
                    visible: !!root.orfeo && root.orfeo.speaking

                    Repeater {
                        model: 5

                        Rectangle {
                            id: waveBar

                            required property int index

                            anchors.verticalCenter: parent.verticalCenter
                            width: 3
                            height: 4
                            radius: 1.5
                            color: Theme.primary

                            SequentialAnimation on height {
                                running: wave.visible && root.attached
                                loops: Animation.Infinite

                                PauseAnimation {
                                    duration: waveBar.index * 90
                                }
                                NumberAnimation {
                                    to: 14
                                    duration: 280
                                    easing.type: Easing.InOutSine
                                }
                                NumberAnimation {
                                    to: 4
                                    duration: 280
                                    easing.type: Easing.InOutSine
                                }
                                PauseAnimation {
                                    duration: (4 - waveBar.index) * 90
                                }
                            }
                        }
                    }
                }

                StyledText {
                    id: moreHint

                    anchors.verticalCenter: parent.verticalCenter
                    visible: root.spec.more === true
                    text: root.spec.lang === "en" ? "“tell me more” for the panel" : "«cuéntame más» para el panel"
                    font.pixelSize: Theme.fontSizeSmall
                    color: Theme.surfaceVariantText
                }
            }

            // A web answer's sources are only counted here; the phrase opens the panel
            // with them (D-147).
            StyledText {
                width: parent.width
                visible: root.kind === "answer" && (root.spec.sources || 0) > 0
                text: {
                    const n = root.spec.sources || 0;
                    const phrase = root.spec.sourcesPhrase || "";
                    if (root.spec.lang === "en")
                        return n + (n === 1 ? " source" : " sources") + (phrase ? " · say “" + phrase + "”" : "");
                    return n + (n === 1 ? " fuente" : " fuentes") + (phrase ? " · di «" + phrase + "»" : "");
                }
                wrapMode: Text.WordWrap
                font.pixelSize: Theme.fontSizeSmall
                color: Theme.surfaceVariantText
            }

            // A listing's first rows (D-201): its number, a mail's icon, the item, when
            // it is due. A press on a row sends its `pick`, as saying "la tres" does;
            // the row picked shows its actions, each sending its `take`.
            Column {
                id: listRows

                width: parent.width
                spacing: 4
                visible: root.listShown

                Repeater {
                    model: root.rows

                    ListRow {
                        required property var modelData

                        width: listRows.width
                        item: modelData
                        picked: modelData.n === root.orfeo.listingFocus
                        onSaid: phrase => root.orfeo.sayListed(phrase)
                    }
                }
            }

            // What the last action from the card did, and the press that undoes it.
            Rectangle {
                width: parent.width
                height: Math.max(36, doneRow.implicitHeight + Theme.spacingS * 2)
                radius: Theme.cornerRadius
                color: Theme.surfaceContainerHigh
                visible: root.listShown && !!root.orfeo.listingDone

                Row {
                    id: doneRow

                    readonly property var done: root.orfeo ? root.orfeo.listingDone : null
                    readonly property string undoPhrase: done && done.undo ? root.orfeo.intentPhrase("undo", root.spec.lang) : ""

                    x: Theme.spacingM
                    width: parent.width - Theme.spacingM * 2
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spacingS

                    DIcon {
                        anchors.verticalCenter: parent.verticalCenter
                        name: "check"
                        size: 16
                        color: Theme.primary
                    }

                    StyledText {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 16 - parent.spacing - (undoButton.visible ? undoButton.width + parent.spacing : 0)
                        text: doneRow.done ? doneRow.done.text + (doneRow.done.item ? " «" + doneRow.done.item + "»" : "") : ""
                        font.pixelSize: Theme.fontSizeSmall + 1
                        color: Theme.surfaceText
                        elide: Text.ElideRight
                    }

                    SayButton {
                        id: undoButton

                        anchors.verticalCenter: parent.verticalCenter
                        visible: doneRow.undoPhrase.length > 0
                        label: root.english ? "Undo" : "Deshacer"
                        say: doneRow.undoPhrase
                        small: true
                        onClicked: root.orfeo.sayListed(doneRow.undoPhrase)
                    }
                }
            }

            // How to pick, and every item in the panel.
            Item {
                width: parent.width
                height: Math.max(hint.implicitHeight, panelButton.height) + Theme.spacingM
                visible: root.listShown

                Rectangle {
                    width: parent.width
                    height: 1
                    color: Theme.withAlpha(Theme.surfaceText, 0.08)
                }

                StyledText {
                    id: hint

                    readonly property var example: root.rows.length ? root.rows[Math.min(2, root.rows.length - 1)] : null

                    y: Theme.spacingM + (panelButton.height - height) / 2
                    width: parent.width - (panelButton.visible ? panelButton.width + Theme.spacingM : 0)
                    visible: !!example && !!example.pick
                    text: example && example.pick ? (root.english ? "Say “" + example.pick + "” or click" : "Di «" + example.pick + "» o haz clic") : ""
                    font.pixelSize: Theme.fontSizeSmall
                    color: Theme.surfaceVariantText
                    elide: Text.ElideRight
                }

                SayButton {
                    id: panelButton

                    readonly property int count: root.listShown ? root.listing.count : 0

                    anchors.right: parent.right
                    y: Theme.spacingM
                    visible: root.listShown && root.listing.panel.length > 0
                    label: count > root.rows.length ? (root.english ? "See all " + count : "Ver los " + count) : (root.english ? "Open the panel" : "Abrir el panel")
                    say: root.listShown ? root.listing.panel : ""
                    tinted: true
                    onClicked: root.orfeo.sayListed(say)
                }
            }

            // A choice between two readings (D-069) keeps the linear countdown.
            Item {
                width: parent.width
                height: 6
                visible: root.kind !== "confirm" && !!root.spec.countdown && !!root.orfeo && root.orfeo.pendingActive

                Rectangle {
                    anchors.fill: parent
                    radius: height / 2
                    color: Theme.withAlpha(body.accent, 0.2)
                }

                Rectangle {
                    height: parent.height
                    radius: height / 2
                    color: body.accent
                    width: {
                        const o = root.orfeo;
                        if (!o || o.pendingTotal <= 0)
                            return 0;
                        return parent.width * Math.max(0, Math.min(1, o.pendingLeft / o.pendingTotal));
                    }

                    Behavior on width {
                        NumberAnimation {
                            duration: 100
                        }
                    }
                }
            }
        }
    }
}
