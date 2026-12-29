pragma ComponentBehavior: Bound

import QtQuick
import qs.Common
import qs.Modals.Common
import qs.DCommon.Widgets

// The last listing whole (D-201): every item it numbered, in its sections, opened by
// «muéstralos todos» or the list card's «Ver los N». Numbers run across the sections
// as the daemon gave them, so a filter or a folded section never renumbers what a voice
// would say. Every press sends the daemon's phrase; nothing here builds one.
DModal {
    id: root

    property var orfeo: null
    readonly property var listing: orfeo ? orfeo.listing : null
    readonly property bool english: !!listing && listing.lang === "en"
    readonly property var items: listing ? listing.items : []
    // An emptied listing of to-dos (the last one done, or its add undone) is still one:
    // its field stays for the next.
    readonly property bool todoList: items.length > 0 ? items.every(it => kindOf(it) === "todo.item") : !!listing && listing.intent === "todo_list"
    readonly property bool byNeed: !!listing && listing.sections.some(s => s.key === "asks" || s.key === "read" || s.key === "notice")
    readonly property int pickedN: orfeo ? orfeo.listingFocus : 0
    readonly property var picked: items.find(it => it.n === pickedN) || null
    // "all", "today" or "mail": the to-do tabs, a filter over what the listing holds.
    property string tab: "all"
    // A section's key → true while folded; a key absent folds only the notices.
    property var folded: ({})
    property string _shownIntent: ""
    // The to-do being typed, and why the last one typed was not kept (D-201).
    property string draft: ""
    property string addError: ""
    property bool adding: false
    readonly property var groups: {
        if (!listing)
            return [];
        return listing.sections.map(s => ({
                    "key": s.key,
                    "label": s.label,
                    "items": items.filter(it => it.section === s.key && inTab(it))
                })).filter(g => g.items.length > 0);
    }

    layerNamespace: "dms:orfeo-list"
    // Over a fullscreen window too, as the OSD is: on DMS's Top layer a panel
    // opened by voice there sat unseen beneath the window, asking for the keyboard.
    useOverlayLayer: true
    cornerRadius: 28
    backgroundColor: Theme.surfaceContainer
    modalWidth: Math.min(480, screenWidth - Theme.spacingXL * 2)
    // DMS centres the panel, so any change of height moves its top and its tabs from
    // under the pointer: it is one height whatever it lists, and the rows scroll inside.
    modalHeight: Math.min(720, screenHeight * 0.86)
    onBackgroundClicked: root.orfeo.closeListPanel()
    onDialogClosed: {
        if (root.orfeo && root.orfeo.listPanelOpen)
            root.orfeo.closeListPanel();
    }
    onOpened: Qt.callLater(() => root.modalFocusScope.forceActiveFocus())

    onListingChanged: {
        if (!listing) {
            if (orfeo && orfeo.listPanelOpen)
                orfeo.closeListPanel();
            return;
        }
        if (listing.intent !== _shownIntent)
            _reset();
    }

    onPickedChanged: {
        if (picked && isFolded(picked.section)) {
            const next = Object.assign({}, folded);
            next[picked.section] = false;
            folded = next;
        }
        if (picked && !inTab(picked))
            tab = "all";
    }

    Connections {
        target: root.orfeo

        function onListPanelOpenChanged() {
            if (root.orfeo.listPanelOpen) {
                root._reset();
                root.open();
            } else {
                root.close();
            }
        }
    }

    function _reset() {
        tab = "all";
        folded = ({});
        addError = "";
        _shownIntent = listing ? listing.intent : "";
    }

    function t(es, en) {
        return english ? en : es;
    }

    function kindOf(item) {
        return String(item.kind || "").split("@")[0];
    }

    function isMail(item) {
        return kindOf(item).indexOf("mail.") === 0;
    }

    function fromMail(item) {
        return String(item.origin || "").indexOf("mail.") === 0;
    }

    function inTab(item) {
        if (!todoList || tab === "all")
            return true;
        if (tab === "today")
            return item.section === "over" || item.section === "today";
        return fromMail(item);
    }

    function isFolded(key) {
        if (todoList)
            return false;
        if (folded[key] !== undefined)
            return folded[key];
        return key === "notice" && !!listing && listing.sections.length > 1;
    }

    function toggleFold(key) {
        const next = Object.assign({}, folded);
        next[key] = !isFolded(key);
        folded = next;
    }

    function doneAction(item) {
        return (item.actions || []).find(a => a.role === "done") || null;
    }

    // Typed, it goes to the to-do store as a title, never as words to hear (D-201).
    function addTyped() {
        const title = draft.trim();
        if (!title || adding || !orfeo)
            return;
        adding = true;
        addError = "";
        orfeo.addTodo(title, error => {
            root.adding = false;
            if (error)
                root.addError = error;
            else
                root.draft = "";
        });
    }

    function addPlaceholder() {
        const sample = orfeo ? orfeo.intentPhrase("todo_add", english ? "en" : "es") : "";
        const phrase = sample.replace(/<title>/g, t("comprar pan", "buy bread")).replace(/\s*<[^>]*>/g, "").trim();
        const base = t("Añade un pendiente…", "Add a to-do…");
        return phrase ? base + (english ? "  (or say “" + phrase + "”)" : "  (o di «" + phrase + "»)") : base;
    }

    function say(phrase) {
        if (root.orfeo)
            root.orfeo.sayListed(phrase);
    }

    function headTint(key) {
        switch (key) {
        case "over":
        case "asks":
            return Theme.warning;
        case "today":
            return Theme.primary;
        default:
            return Theme.surfaceVariantText;
        }
    }

    function needText(need) {
        switch (need) {
        case "respond":
            return t("Responder", "Reply");
        case "decide":
            return t("Decidir", "Decide");
        case "do":
            return t("Hacer", "Do");
        case "attend":
            return t("Atender", "Attend");
        default:
            return "";
        }
    }

    function title() {
        if (!listing)
            return "";
        if (todoList)
            return t("Pendientes", "To-dos");
        if (listing.intent === "mail_unread")
            return t("Correos sin leer", "Unread mail");
        if (items.length && items.every(isMail))
            return t("Correos", "Mail");
        return t("Lista", "List");
    }

    // A listing by need says what is asked of you, as the spoken overview does (D-196).
    function overview() {
        if (!byNeed)
            return "";
        const asks = items.filter(it => it.section === "asks").length;
        const important = items.filter(it => it.important === true).length;
        const parts = [];
        if (asks)
            parts.push(english ? asks + " asking you" : asks + (asks === 1 ? " te pide algo" : " te piden algo"));
        if (important)
            parts.push(english ? important + " important" : important + (important === 1 ? " importante" : " importantes"));
        return parts.join(" · ");
    }

    function hint() {
        const example = items.length >= 3 ? items[2] : items.length ? items[items.length - 1] : null;
        if (!example || !example.pick)
            return "";
        const what = todoList ? t("un pendiente", "a to-do") : items.every(isMail) ? t("un correo", "a mail") : t("uno", "one");
        return english ? "Click " + what + " or say “" + example.pick + "” to see what to do with it." : "Haz clic en " + what + " o di «" + example.pick + "» para ver qué hacer con él.";
    }

    // --- pieces ---------------------------------------------------------------------

    // A real button: focusable, Return or Space presses it, its ring shows the focus.
    component Press: Rectangle {
        id: press

        property string accessibleName: ""
        property bool live: true
        readonly property bool hovered: pressArea.containsMouse

        signal activated

        activeFocusOnTab: live
        border.width: activeFocus ? 2 : 0
        border.color: Theme.primary
        Keys.onReturnPressed: if (live)
            press.activated()
        Keys.onSpacePressed: if (live)
            press.activated()

        MouseArea {
            id: pressArea

            anchors.fill: parent
            enabled: press.live
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: press.activated()
        }

        Accessible.role: Accessible.Button
        Accessible.name: press.accessibleName
        Accessible.onPressAction: if (press.live)
            press.activated()
    }

    // An action as a button showing what to say for it, «say» (D-201).
    component SayButton: Press {
        id: button

        property string label: ""
        property string sayText: ""
        property string mark: ""
        property bool filled: false
        property bool warn: false
        readonly property color tint: warn ? Theme.warning : Theme.primary

        width: buttonRow.implicitWidth + Theme.spacingL * 2
        height: 38
        radius: height / 2
        accessibleName: label + (sayText ? " «" + sayText + "»" : "")
        color: !live ? "transparent" : filled ? (hovered ? Theme.withAlpha(tint, 0.86) : tint) : warn ? Theme.withAlpha(tint, hovered ? 0.2 : 0.12) : Theme.withAlpha(Theme.surfaceText, hovered ? 0.08 : 0)
        border.width: activeFocus ? 2 : filled ? 0 : 1
        border.color: activeFocus ? (filled ? Theme.surfaceText : Theme.primary) : Theme.withAlpha(Theme.surfaceText, live ? 0.22 : 0.16)

        Row {
            id: buttonRow

            anchors.centerIn: parent
            spacing: 6

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                text: button.label
                font.pixelSize: Theme.fontSizeMedium
                font.weight: Font.Medium
                color: !button.live ? Theme.surfaceVariantText : button.filled ? Theme.primaryText : button.warn ? button.tint : Theme.surfaceText
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                visible: text.length > 0
                text: button.sayText ? "«" + button.sayText + "»" : button.mark
                font.pixelSize: Theme.fontSizeSmall
                color: button.filled ? Theme.withAlpha(Theme.primaryText, 0.75) : Theme.surfaceVariantText
            }
        }
    }

    component RowNumber: StyledText {
        width: 22
        horizontalAlignment: Text.AlignRight
        font.pixelSize: Theme.fontSizeSmall
        color: Theme.surfaceVariantText
    }

    // --- layout ---------------------------------------------------------------------

    content: Component {
        Item {
            id: body

            readonly property real pad: Theme.spacingXL

            // --- header: title and count, what is asked, the to-do tabs ---------------
            Column {
                id: header

                x: body.pad
                y: Theme.spacingXL
                width: body.width - body.pad * 2
                spacing: Theme.spacingM
                bottomPadding: Theme.spacingS

                Item {
                    width: parent.width
                    height: Math.max(closeButton.height, titleText.height)

                    Row {
                        id: titleText

                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Theme.spacingS

                        StyledText {
                            text: root.title()
                            font.pixelSize: Theme.fontSizeXLarge + 2
                            font.weight: Font.DemiBold
                            color: Theme.surfaceText
                        }

                        StyledText {
                            anchors.baseline: parent.children[0].baseline
                            text: String(root.listing ? root.listing.count : 0)
                            font.pixelSize: Theme.fontSizeXLarge + 2
                            color: Theme.surfaceVariantText
                        }
                    }

                    Press {
                        id: closeButton

                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        width: 40
                        height: 40
                        radius: 20
                        color: hovered ? Theme.withAlpha(Theme.surfaceText, 0.12) : Theme.withAlpha(Theme.surfaceText, 0.06)
                        accessibleName: root.t("Cerrar el panel", "Close the panel")
                        onActivated: root.orfeo.closeListPanel()

                        DIcon {
                            anchors.centerIn: parent
                            name: "close"
                            size: Theme.iconSize - 2
                            color: Theme.surfaceText
                        }
                    }
                }

                Item {
                    width: parent.width
                    height: 44
                    visible: root.todoList

                    Rectangle {
                        anchors.left: parent.left
                        anchors.right: addButton.left
                        anchors.rightMargin: Theme.spacingS
                        height: parent.height
                        radius: 14
                        color: Theme.surfaceContainerHigh
                        border.width: addInput.activeFocus ? 2 : 1
                        border.color: addInput.activeFocus ? Theme.primary : Theme.withAlpha(Theme.surfaceText, 0.12)

                        TextInput {
                            id: addInput

                            anchors.fill: parent
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            verticalAlignment: TextInput.AlignVCenter
                            text: root.draft
                            color: Theme.surfaceText
                            selectionColor: Theme.withAlpha(Theme.primary, 0.4)
                            font.pixelSize: Theme.fontSizeMedium
                            maximumLength: 120
                            clip: true
                            selectByMouse: true
                            activeFocusOnTab: true
                            readOnly: root.adding
                            onTextEdited: root.draft = text
                            onAccepted: root.addTyped()

                            Accessible.role: Accessible.EditableText
                            Accessible.name: root.t("Nuevo pendiente", "New to-do")

                            StyledText {
                                anchors.verticalCenter: parent.verticalCenter
                                width: parent.width
                                visible: addInput.text.length === 0
                                text: root.addPlaceholder()
                                wrapMode: Text.NoWrap
                                elide: Text.ElideRight
                                font.pixelSize: Theme.fontSizeMedium
                                color: Theme.surfaceVariantText
                            }
                        }
                    }

                    Press {
                        id: addButton

                        anchors.right: parent.right
                        width: 44
                        height: 44
                        radius: 14
                        live: root.draft.trim().length > 0 && !root.adding
                        color: live ? (hovered ? Theme.withAlpha(Theme.primary, 0.86) : Theme.primary) : Theme.withAlpha(Theme.surfaceText, 0.08)
                        accessibleName: root.t("Añadir", "Add")
                        onActivated: root.addTyped()

                        DIcon {
                            anchors.centerIn: parent
                            name: "add"
                            size: Theme.iconSize - 4
                            color: addButton.live ? Theme.primaryText : Theme.surfaceVariantText
                        }
                    }
                }

                StyledText {
                    width: parent.width
                    visible: root.todoList && root.addError.length > 0
                    text: root.addError
                    font.pixelSize: Theme.fontSizeSmall
                    color: Theme.error
                    wrapMode: Text.Wrap
                }

                StyledText {
                    width: parent.width
                    visible: text.length > 0
                    text: root.overview()
                    font.pixelSize: Theme.fontSizeMedium
                    color: Theme.surfaceVariantText
                    wrapMode: Text.Wrap
                }

                StyledText {
                    width: parent.width
                    visible: !!root.listing && root.listing.count > root.items.length
                    text: root.t("Se muestran %1 de %2.", "Showing %1 of %2.").arg(root.items.length).arg(root.listing ? root.listing.count : 0)
                    font.pixelSize: Theme.fontSizeSmall
                    color: Theme.surfaceVariantText
                }

                Row {
                    spacing: Theme.spacingS
                    visible: root.todoList

                    Accessible.role: Accessible.PageTabList
                    Accessible.name: root.t("Filtro", "Filter")

                    Repeater {
                        model: [
                            {
                                "key": "all",
                                "label": root.t("Todos", "All"),
                                "count": root.items.length
                            },
                            {
                                "key": "today",
                                "label": root.t("Hoy", "Today"),
                                "count": root.items.filter(it => it.section === "over" || it.section === "today").length
                            },
                            {
                                "key": "mail",
                                "label": root.t("Correos", "Mail"),
                                "count": root.items.filter(root.fromMail).length
                            }
                        ]

                        Press {
                            id: tabButton

                            required property var modelData
                            readonly property bool on: root.tab === modelData.key

                            width: tabRow.implicitWidth + Theme.spacingL * 2
                            height: 34
                            radius: height / 2
                            color: on ? Theme.withAlpha(Theme.primary, 0.18) : hovered ? Theme.withAlpha(Theme.surfaceText, 0.06) : "transparent"
                            border.width: activeFocus ? 2 : 1
                            border.color: activeFocus || on ? Theme.primary : Theme.withAlpha(Theme.surfaceText, 0.16)
                            accessibleName: modelData.label + " " + modelData.count
                            Accessible.role: Accessible.PageTab
                            Accessible.selected: on
                            onActivated: root.tab = modelData.key

                            Row {
                                id: tabRow

                                anchors.centerIn: parent
                                spacing: 6

                                StyledText {
                                    text: tabButton.modelData.label
                                    font.pixelSize: Theme.fontSizeSmall + 1
                                    font.weight: Font.Medium
                                    color: tabButton.on ? Theme.primary : Theme.surfaceText
                                }

                                StyledText {
                                    text: String(tabButton.modelData.count)
                                    font.pixelSize: Theme.fontSizeSmall + 1
                                    color: tabButton.on ? Theme.primary : Theme.surfaceVariantText
                                    opacity: 0.8
                                }
                            }
                        }
                    }
                }
            }

            // --- the sections, numbered across ---------------------------------------
            DFlickable {
                id: scroller

                x: Theme.spacingM
                y: header.y + header.height
                width: body.width - Theme.spacingM * 2
                height: footer.y - y
                contentHeight: listColumn.implicitHeight
                clip: true

                // The row the keyboard or a pick reached, scrolled into view.
                function reveal(target) {
                    if (!target)
                        return;
                    const top = target.mapToItem(listColumn, 0, 0).y;
                    if (top < contentY)
                        contentY = Math.max(0, top - Theme.spacingS);
                    else if (top + target.height > contentY + height)
                        contentY = Math.min(Math.max(0, contentHeight - height), top + target.height - height + Theme.spacingS);
                }

                Column {
                    id: listColumn

                    width: scroller.width
                    spacing: Theme.spacingXS
                    bottomPadding: Theme.spacingM

                    StyledText {
                        width: parent.width
                        visible: root.groups.length === 0
                        topPadding: Theme.spacingL
                        horizontalAlignment: Text.AlignHCenter
                        text: root.todoList && root.items.length === 0 ? root.t("Nada pendiente.", "Nothing to do.") : root.t("Nada aquí.", "Nothing here.")
                        font.pixelSize: Theme.fontSizeMedium
                        color: Theme.surfaceVariantText
                    }

                    Repeater {
                        model: root.groups

                        Column {
                            id: group

                            required property var modelData
                            readonly property bool foldable: !root.todoList
                            readonly property bool isFolded: root.isFolded(modelData.key)

                            width: listColumn.width
                            spacing: 2
                            topPadding: Theme.spacingS

                            Press {
                                id: head

                                width: parent.width
                                height: 32
                                radius: Theme.cornerRadiusS
                                color: "transparent"
                                live: group.foldable
                                activeFocusOnTab: group.foldable
                                accessibleName: group.modelData.label + " " + group.modelData.items.length + (group.isFolded ? ", " + root.t("plegado", "folded") : "")
                                Accessible.role: group.foldable ? Accessible.Button : Accessible.Heading
                                Accessible.expanded: !group.isFolded
                                onActivated: root.toggleFold(group.modelData.key)

                                Row {
                                    x: Theme.spacingM
                                    anchors.verticalCenter: parent.verticalCenter
                                    spacing: Theme.spacingS

                                    StyledText {
                                        text: (group.modelData.label + " · " + group.modelData.items.length).toUpperCase()
                                        font.pixelSize: Theme.fontSizeSmall
                                        font.weight: Font.DemiBold
                                        font.letterSpacing: 0.5
                                        color: root.headTint(group.modelData.key)
                                    }

                                    StyledText {
                                        visible: group.foldable
                                        text: group.isFolded ? root.t("mostrar", "show") : ""
                                        font.pixelSize: Theme.fontSizeSmall
                                        color: Theme.surfaceVariantText
                                    }
                                }

                                onActiveFocusChanged: if (activeFocus)
                                    scroller.reveal(head)
                            }

                            Repeater {
                                model: group.isFolded ? [] : group.modelData.items

                                Loader {
                                    id: slot

                                    required property var modelData
                                    readonly property bool isPicked: modelData.n === root.pickedN

                                    width: group.width
                                    sourceComponent: root.isMail(modelData) ? mailRow : plainRow

                                    function reached(target) {
                                        if (target.activeFocus)
                                            scroller.reveal(slot);
                                    }

                                    Connections {
                                        target: root

                                        function onPickedNChanged() {
                                            if (slot.isPicked)
                                                Qt.callLater(() => scroller.reveal(slot));
                                        }
                                    }

                                    // A to-do, or any item that is no mail: a checkbox when it can be done, the
                                    // rest of the row picks it.
                                    Component {
                                        id: plainRow

                                        Rectangle {
                                            id: row

                                            readonly property var item: slot.modelData
                                            readonly property var done: root.doneAction(item)
                                            readonly property bool isDone: item.acted === "done"

                                            height: 48
                                            radius: Theme.cornerRadius
                                            color: slot.isPicked ? Theme.surfaceContainerHigh : "transparent"
                                            border.width: slot.isPicked ? 1 : 0
                                            border.color: Theme.withAlpha(Theme.primary, 0.35)

                                            Press {
                                                id: check

                                                x: Theme.spacingM
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: 22
                                                height: 22
                                                radius: 7
                                                visible: !!row.done || row.isDone
                                                live: !!row.done && !row.isDone
                                                color: row.isDone ? Theme.primary : hovered ? Theme.withAlpha(Theme.surfaceText, 0.08) : "transparent"
                                                border.width: activeFocus ? 3 : row.isDone ? 0 : 2
                                                border.color: activeFocus ? Theme.primary : Theme.surfaceVariantText
                                                accessibleName: (row.done ? row.done.label : root.t("Hecho", "Done")) + ": " + (row.item.label || "")
                                                Accessible.role: Accessible.CheckBox
                                                Accessible.checkable: true
                                                Accessible.checked: row.isDone
                                                onActivated: root.say(row.done ? row.done.take : "")
                                                onActiveFocusChanged: slot.reached(check)

                                                DIcon {
                                                    anchors.centerIn: parent
                                                    visible: row.isDone
                                                    name: "check"
                                                    size: 16
                                                    color: Theme.primaryText
                                                }
                                            }

                                            Press {
                                                id: pickArea

                                                readonly property real start: check.visible ? check.x + check.width + Theme.spacingS : Theme.spacingS

                                                x: start
                                                width: row.width - start
                                                height: row.height
                                                radius: Theme.cornerRadius
                                                color: hovered && !slot.isPicked ? Theme.withAlpha(Theme.surfaceText, 0.05) : "transparent"
                                                live: !!row.item.pick
                                                accessibleName: row.item.n + ". " + (row.item.label || "") + (row.item.due ? ", " + row.item.due : "") + (row.item.repeat ? ", " + row.item.repeat : "")
                                                Accessible.selected: slot.isPicked
                                                onActivated: root.say(row.item.pick)
                                                onActiveFocusChanged: slot.reached(pickArea)

                                                StyledText {
                                                    x: Theme.spacingS
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    width: (mailIcon.visible ? mailIcon.x : due.visible ? due.x : number.x) - x - Theme.spacingS
                                                    text: row.item.label || ""
                                                    textFormat: Text.PlainText
                                                    font.pixelSize: Theme.fontSizeMedium + 1
                                                    font.strikeout: row.isDone
                                                    color: row.item.acted ? Theme.surfaceVariantText : Theme.surfaceText
                                                    elide: Text.ElideRight
                                                    maximumLineCount: 2
                                                }

                                                DIcon {
                                                    id: mailIcon

                                                    anchors.right: due.visible ? due.left : number.left
                                                    anchors.rightMargin: Theme.spacingS
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    visible: root.fromMail(row.item)
                                                    name: "mail"
                                                    size: 15
                                                    color: Theme.surfaceVariantText
                                                }

                                                StyledText {
                                                    id: due

                                                    anchors.right: number.left
                                                    anchors.rightMargin: Theme.spacingS
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    visible: text.length > 0
                                                    // A to-do that comes back (D-208): the daemon says how often.
                                                    text: (row.item.due || "") + (row.item.repeat ? " ↻" : "")
                                                    font.pixelSize: Theme.fontSizeSmall + 1
                                                    color: row.item.section === "over" ? Theme.warning : Theme.surfaceVariantText
                                                }

                                                RowNumber {
                                                    id: number

                                                    anchors.right: parent.right
                                                    anchors.rightMargin: Theme.spacingM
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    text: String(row.item.n || "")
                                                }
                                            }
                                        }
                                    }

                                    // A mail: who sent it when the data says, the important star, its subject, what
                                    // it asks and what the reader glanced at; the whole row picks it.
                                    Component {
                                        id: mailRow

                                        Press {
                                            id: row

                                            readonly property var item: slot.modelData
                                            readonly property string sender: item.from || ""
                                            readonly property string need: root.needText(item.need)

                                            height: mailColumn.implicitHeight + Theme.spacingM * 2
                                            radius: Theme.cornerRadius
                                            color: slot.isPicked ? Theme.surfaceContainerHigh : hovered ? Theme.withAlpha(Theme.surfaceText, 0.05) : "transparent"
                                            border.width: activeFocus ? 2 : slot.isPicked ? 1 : 0
                                            border.color: activeFocus ? Theme.primary : Theme.withAlpha(Theme.primary, 0.35)
                                            live: !!item.pick
                                            accessibleName: item.n + ". " + (sender ? sender + ": " : "") + (item.label || "") + (item.important ? ", " + root.t("importante", "important") : "") + (need ? ", " + need : "")
                                            Accessible.selected: slot.isPicked
                                            onActivated: root.say(item.pick)
                                            onActiveFocusChanged: slot.reached(row)

                                            Rectangle {
                                                id: avatar

                                                x: Theme.spacingM
                                                y: Theme.spacingM
                                                width: 32
                                                height: 32
                                                radius: 16
                                                color: Theme.surfaceContainerHighest

                                                StyledText {
                                                    anchors.centerIn: parent
                                                    visible: row.sender.length > 0
                                                    text: row.sender.charAt(0).toUpperCase()
                                                    font.pixelSize: Theme.fontSizeSmall + 1
                                                    font.weight: Font.DemiBold
                                                    color: Theme.surfaceText
                                                }

                                                DIcon {
                                                    anchors.centerIn: parent
                                                    visible: row.sender.length === 0
                                                    name: "mail"
                                                    size: 16
                                                    color: Theme.surfaceVariantText
                                                }
                                            }

                                            Column {
                                                id: mailColumn

                                                x: avatar.x + avatar.width + Theme.spacingM
                                                y: Theme.spacingM
                                                width: row.width - x - Theme.spacingM
                                                spacing: 2

                                                Row {
                                                    width: parent.width
                                                    spacing: Theme.spacingS

                                                    StyledText {
                                                        width: parent.width - (star.visible ? star.width + parent.spacing : 0) - (time.visible ? time.width + parent.spacing : 0) - number.width - parent.spacing
                                                        text: row.sender || row.item.label || ""
                                                        textFormat: Text.PlainText
                                                        font.pixelSize: Theme.fontSizeMedium
                                                        font.weight: Font.DemiBold
                                                        font.strikeout: row.item.acted === "done"
                                                        color: row.item.acted ? Theme.surfaceVariantText : Theme.surfaceText
                                                        elide: Text.ElideRight
                                                    }

                                                    DIcon {
                                                        id: star

                                                        anchors.verticalCenter: parent.verticalCenter
                                                        visible: row.item.important === true
                                                        name: "star"
                                                        filled: true
                                                        size: 15
                                                        color: Theme.warning
                                                    }

                                                    StyledText {
                                                        id: time

                                                        anchors.verticalCenter: parent.verticalCenter
                                                        visible: text.length > 0
                                                        text: row.item.due || ""
                                                        font.pixelSize: Theme.fontSizeSmall
                                                        color: Theme.surfaceVariantText
                                                    }

                                                    RowNumber {
                                                        id: number

                                                        anchors.verticalCenter: parent.verticalCenter
                                                        text: String(row.item.n || "")
                                                    }
                                                }

                                                StyledText {
                                                    width: parent.width
                                                    visible: row.sender.length > 0
                                                    text: row.item.label || ""
                                                    textFormat: Text.PlainText
                                                    font.pixelSize: Theme.fontSizeMedium
                                                    color: row.item.acted ? Theme.surfaceVariantText : Theme.surfaceText
                                                    elide: Text.ElideRight
                                                }

                                                Row {
                                                    width: parent.width
                                                    spacing: Theme.spacingS
                                                    visible: chip.visible || glance.text.length > 0

                                                    Rectangle {
                                                        id: chip

                                                        anchors.verticalCenter: parent.verticalCenter
                                                        visible: row.need.length > 0
                                                        width: chipText.implicitWidth + Theme.spacingS * 2
                                                        height: chipText.implicitHeight + 4
                                                        radius: 6
                                                        color: Theme.withAlpha(Theme.warning, 0.14)

                                                        StyledText {
                                                            id: chipText

                                                            anchors.centerIn: parent
                                                            text: row.need
                                                            font.pixelSize: Theme.fontSizeSmall
                                                            font.weight: Font.Medium
                                                            color: Theme.warning
                                                        }
                                                    }

                                                    StyledText {
                                                        id: glance

                                                        anchors.verticalCenter: parent.verticalCenter
                                                        width: parent.width - (chip.visible ? chip.width + parent.spacing : 0)
                                                        text: row.item.glance || ""
                                                        textFormat: Text.PlainText
                                                        font.pixelSize: Theme.fontSizeSmall + 1
                                                        color: Theme.surfaceVariantText
                                                        elide: Text.ElideRight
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

            // --- footer: the picked item's actions, or what to do --------------------
            Item {
                id: footer

                y: body.height - height
                width: body.width
                height: footerColumn.implicitHeight + Theme.spacingL * 2

                Rectangle {
                    anchors.fill: parent
                    radius: root.cornerRadius
                    color: Theme.surfaceContainerLow
                }

                Rectangle {
                    width: parent.width
                    height: root.cornerRadius
                    color: Theme.surfaceContainerLow
                }

                Rectangle {
                    width: parent.width
                    height: 1
                    color: Theme.withAlpha(Theme.surfaceText, 0.08)
                }

                Column {
                    id: footerColumn

                    x: body.pad
                    y: Theme.spacingL
                    width: parent.width - body.pad * 2
                    spacing: Theme.spacingM

                    // «la tres» · the item: the phrase that picked it, and what it is.
                    StyledText {
                        width: parent.width
                        visible: !!root.picked
                        text: root.picked ? (root.picked.pick ? "«" + root.picked.pick + "» · " : "") + root.picked.label : ""
                        textFormat: Text.PlainText
                        font.pixelSize: Theme.fontSizeMedium
                        color: Theme.surfaceText
                        elide: Text.ElideRight
                    }

                    Flow {
                        width: parent.width
                        spacing: Theme.spacingS
                        visible: !!root.picked

                        Repeater {
                            model: root.picked ? root.picked.actions : []

                            SayButton {
                                required property var modelData

                                label: modelData.label || ""
                                sayText: modelData.say || ""
                                filled: modelData.suggested === true
                                warn: modelData.risk === "yellow"
                                onActivated: root.say(modelData.take || "")
                            }
                        }

                        // Archiving waits on Mailspring read-write (P3b): shown, never pressed,
                        // until the daemon offers a real archive action.
                        SayButton {
                            visible: !!root.picked && root.isMail(root.picked) && !(root.picked.actions || []).some(a => a.role === "archive")
                            live: false
                            label: root.t("Archivar", "Archive")
                            mark: "P3b"
                            accessibleName: root.t("Archivar: aún no disponible", "Archive: not available yet")
                        }
                    }

                    // Nothing picked: what the last action did, with its undo, or how to pick.
                    Row {
                        id: statusRow

                        readonly property var done: root.orfeo ? root.orfeo.listingDone : null
                        readonly property string undoPhrase: done && done.undo ? root.orfeo.intentPhrase("undo", root.english ? "en" : "es") : ""
                        // A to-do typed here was never heard, so no phrase undoes it (D-201).
                        readonly property bool typed: !!done && done.typed > 0

                        width: parent.width
                        spacing: Theme.spacingM
                        visible: !root.picked

                        StyledText {
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width - (undoButton.visible ? undoButton.width + parent.spacing : 0)
                            text: statusRow.done ? statusRow.done.text + (statusRow.done.item ? ": «" + statusRow.done.item + "»" : "") : root.hint()
                            textFormat: Text.PlainText
                            font.pixelSize: Theme.fontSizeSmall + 1
                            color: Theme.surfaceVariantText
                            wrapMode: Text.Wrap
                        }

                        SayButton {
                            id: undoButton

                            anchors.verticalCenter: parent.verticalCenter
                            visible: statusRow.typed || statusRow.undoPhrase.length > 0
                            label: root.t("Deshacer", "Undo")
                            sayText: statusRow.typed ? "" : statusRow.undoPhrase
                            onActivated: {
                                if (statusRow.typed)
                                    root.orfeo.undoTyped();
                                else
                                    root.say(statusRow.undoPhrase);
                            }
                        }
                    }
                }
            }
        }
    }
}
