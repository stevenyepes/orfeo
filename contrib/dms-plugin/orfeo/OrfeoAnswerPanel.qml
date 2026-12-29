import QtQuick
import Quickshell
import qs.Common
import qs.Modals.Common
import qs.DCommon.Widgets

// A long answer (D-094, D-141): a card with who answered, what was asked, the answer's
// Markdown beside the sources it came from, and the voice's controls; open until Esc, a
// click outside, the close button or "cierra la respuesta". A modal of DMS's own, so it
// takes keyboard focus (for Esc) and follows the theme; it is shown on the focused screen.
DModal {
    id: root

    property var orfeo: null
    readonly property var answer: orfeo ? orfeo.panel : ({})
    readonly property bool english: answer.lang === "en"
    readonly property var sources: answer.sources || []
    readonly property bool session: answer.intent === "session_open"
    readonly property bool speaking: !!orfeo && orfeo.speaking
    // The listing this answer numbered, while it is still the newest (D-201): «Ver los
    // N» sends its panel phrase, as the OSD's list card does.
    readonly property var listing: orfeo && orfeo.listing && answer.listing && orfeo.listing.id === answer.listing && orfeo.listing.panel ? orfeo.listing : null
    readonly property var blocks: parseBlocks(answer.answer)
    property bool copied: false

    layerNamespace: "dms:orfeo-answer"
    // Over a fullscreen window too, as the OSD is: on DMS's Top layer a panel
    // opened by voice there sat unseen beneath the window, asking for the keyboard.
    useOverlayLayer: true
    cornerRadius: 28
    backgroundColor: Theme.surfaceContainer
    modalWidth: Math.min(860, screenWidth - Theme.spacingXL * 2)
    modalHeight: Math.min(screenHeight * 0.82, contentLoader && contentLoader.item ? contentLoader.item.implicitHeight : 360)
    onBackgroundClicked: root.orfeo.closePanel()
    onDialogClosed: {
        copied = false;
        if (root.orfeo && root.orfeo.panelOpen)
            root.orfeo.closePanel();
    }
    onOpened: Qt.callLater(() => root.modalFocusScope.forceActiveFocus())

    Connections {
        target: root.orfeo

        function onPanelOpenChanged() {
            if (root.orfeo.panelOpen)
                root.open();
            else
                root.close();
        }
    }

    function t(es, en) {
        return english ? en : es;
    }

    function trustWord(trust) {
        return trust === "cloud" ? t("nube", "cloud") : trust === "lan" ? "LAN" : trust === "local" ? "local" : "";
    }

    // --- Markdown -------------------------------------------------------------------
    //
    // Parsed here into blocks rather than handed to Text.MarkdownText, which cannot box
    // a code block or raise a citation. Every character the model wrote is escaped; the
    // HTML is only what these functions emit: no image (it would be fetched) and no link
    // target (a link the model wrote is shown, never opened).

    function css(c) {
        return "#" + [c.r, c.g, c.b].map(v => ("0" + Math.round(v * 255).toString(16)).slice(-2)).join("");
    }

    function escaped(text) {
        return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }

    readonly property var _superscripts: ({
            "⁰": "0",
            "¹": "1",
            "²": "2",
            "³": "3",
            "⁴": "4",
            "⁵": "5",
            "⁶": "6",
            "⁷": "7",
            "⁸": "8",
            "⁹": "9"
        })

    function citation(numbers) {
        return "<span style=\"color:" + css(Theme.primary) + "; font-weight:600;\"><sup>" + numbers + "</sup></span>";
    }

    function inline(text) {
        const accent = css(Theme.primary);
        const codeBack = css(Qt.tint(Theme.surfaceContainer, Theme.withAlpha(Theme.surfaceText, 0.1)));
        return (text || "").split(/(`[^`\n]+`)/g).map((part, i) => {
            if (i % 2)
                return "<span style=\"font-family:'" + Theme.monoFontFamily + "'; background-color:" + codeBack + ";\">&nbsp;" + escaped(part.slice(1, -1)) + "&nbsp;</span>";
            let s = escaped(part);
            s = s.replace(/!?\[([^\]\n]+)\]\([^)\n]*\)/g, (m, label) => "<span style=\"color:" + accent + ";\">" + label + "</span>");
            // "tarde [1]", "[2][3]", "[1, 2]", "[^1]", "minuto²": raised, against the word.
            s = s.replace(/(?:\s*\[\^?\d{1,2}(?:\s*[,–-]\s*\d{1,2})*\])+/g, m => citation((m.match(/\d{1,2}(?:\s*[–-]\s*\d{1,2})?/g) || []).map(n => n.replace(/\s+/g, "")).join(",")));
            s = s.replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹]+/g, m => citation(m.split("").map(d => root._superscripts[d]).join("")));
            s = s.replace(/\*\*(?=\S)([^*\n]+?)\*\*/g, "<b>$1</b>").replace(/__(?=\S)([^_\n]+?)__/g, "<b>$1</b>");
            s = s.replace(/(^|[^*\w])\*(?=\S)([^*\n]+?)\*(?!\w)/g, "$1<i>$2</i>").replace(/(^|[^_\w])_(?=\S)([^_\n]+?)_(?!\w)/g, "$1<i>$2</i>");
            return s.replace(/~~(?=\S)([^~\n]+?)~~/g, "<s>$1</s>");
        }).join("");
    }

    function cells(line) {
        return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => inline(c.trim()));
    }

    function tableHtml(header, rows) {
        const line = css(Qt.tint(Theme.surfaceContainer, Theme.withAlpha(Theme.surfaceText, 0.14)));
        const row = cs => "<tr>" + cs.map(c => "<td>" + c + "</td>").join("") + "</tr>";
        return "<table width=\"100%\" cellspacing=\"0\" cellpadding=\"8\" border=\"1\" style=\"border-collapse:collapse; border-color:" + line + ";\">" + "<tr>" + header.map(c => "<th align=\"left\">" + c + "</th>").join("") + "</tr>" + rows.map(row).join("") + "</table>";
    }

    readonly property var _listItem: /^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$/
    readonly property var _fence: /^\s*(```|~~~)\s*([\w+#.-]*)/

    function startsBlock(line, next) {
        return _fence.test(line) || /^#{1,6}\s/.test(line) || /^\s*>/.test(line) || _listItem.test(line) || /^\s*([-*_])(\s*\1){2,}\s*$/.test(line) || (line.indexOf("|") >= 0 && /^\s*\|?\s*:?-{2,}/.test(next || ""));
    }

    function parseBlocks(markdown) {
        const lines = (markdown || "").replace(/\r/g, "").split("\n");
        const out = [];
        let i = 0;
        while (i < lines.length) {
            const line = lines[i];
            const fence = _fence.exec(line);
            if (fence) {
                const code = [];
                i++;
                while (i < lines.length && lines[i].trim().indexOf(fence[1]) !== 0)
                    code.push(lines[i++]);
                i++;
                out.push({
                    "kind": "code",
                    "text": code.join("\n"),
                    "lang": fence[2] || ""
                });
            } else if (!line.trim()) {
                i++;
            } else if (/^#{1,6}\s/.test(line)) {
                const level = /^#+/.exec(line)[0].length;
                out.push({
                    "kind": "heading",
                    "level": level,
                    "html": inline(line.replace(/^#+\s+/, "").replace(/\s+#+\s*$/, ""))
                });
                i++;
            } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
                out.push({
                    "kind": "rule"
                });
                i++;
            } else if (/^\s*>/.test(line)) {
                const quoted = [];
                while (i < lines.length && /^\s*>/.test(lines[i]))
                    quoted.push(lines[i++].replace(/^\s*>\s?/, ""));
                out.push({
                    "kind": "quote",
                    "html": quoted.map(q => q.trim() ? inline(q) : "<br>").join(" ")
                });
            } else if (_listItem.test(line)) {
                const items = [];
                while (i < lines.length) {
                    const item = _listItem.exec(lines[i]);
                    if (item) {
                        const ordered = /\d/.test(item[2]);
                        let body = item[3];
                        let marker = ordered ? item[2].replace(")", ".") : "•";
                        const task = /^\[([ xX])\]\s+/.exec(body);
                        if (task && !ordered) {
                            marker = task[1] === " " ? "☐" : "☑";
                            body = body.slice(task[0].length);
                        }
                        items.push({
                            "depth": Math.min(3, Math.floor(item[1].replace(/\t/g, "  ").length / 2)),
                            "marker": marker,
                            "ordered": ordered,
                            "text": body
                        });
                        i++;
                    } else if (lines[i].trim() && /^\s+/.test(lines[i]) && items.length) {
                        items[items.length - 1].text += " " + lines[i++].trim();
                    } else if (!lines[i].trim() && i + 1 < lines.length && _listItem.test(lines[i + 1])) {
                        i++;
                    } else {
                        break;
                    }
                }
                out.push({
                    "kind": "list",
                    "items": items.map(it => ({
                                "depth": it.depth,
                                "marker": it.marker,
                                "ordered": it.ordered,
                                "html": inline(it.text)
                            }))
                });
            } else if (line.indexOf("|") >= 0 && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
                const header = cells(line);
                const rows = [];
                i += 2;
                while (i < lines.length && lines[i].indexOf("|") >= 0 && lines[i].trim())
                    rows.push(cells(lines[i++]));
                out.push({
                    "kind": "table",
                    "html": tableHtml(header, rows)
                });
            } else {
                const para = [];
                while (i < lines.length && lines[i].trim() && (!para.length || !startsBlock(lines[i], lines[i + 1])))
                    para.push(lines[i++]);
                out.push({
                    "kind": "paragraph",
                    "html": para.map((p, k) => inline(p.trim()) + (k < para.length - 1 ? (/( {2}|\\)$/.test(p) ? "<br>" : " ") : "")).join("")
                });
            }
        }
        return out;
    }

    // --- sources --------------------------------------------------------------------

    // Each source is {url, title} (D-144); the title is a stranger's text, shown only as
    // plain text. An empty one is read from the link's path instead.
    function sourceUrl(source) {
        return source && typeof source === "object" ? String(source.url || "") : "";
    }

    function sourceName(source) {
        const title = source && typeof source === "object" ? String(source.title || "") : "";
        return title || sourceTitle(sourceUrl(source));
    }

    function sourceHost(url) {
        const m = /^[a-z][a-z0-9+.-]*:\/\/([^/?#:]+)/i.exec(url || "");
        return m ? m[1].replace(/^www\./i, "") : (url || "");
    }

    function sourceTitle(url) {
        const path = (url || "").replace(/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*/i, "").replace(/[?#].*$/, "");
        // The last part of the path with letters in it: "…/daily-weather-forecast/123456".
        const parts = path.split("/").filter(p => /[a-z]/i.test(p));
        if (!parts.length)
            return sourceHost(url);
        let last = parts[parts.length - 1];
        try {
            last = decodeURIComponent(last);
        } catch (e) {}
        last = last.replace(/\.(html?|php|aspx?)$/i, "").replace(/[-_+]+/g, " ").trim();
        return last ? last.charAt(0).toUpperCase() + last.slice(1) : sourceHost(url);
    }

    function openable(url) {
        return /^https?:\/\/\S+$/i.test(url || "");
    }

    Timer {
        id: copiedTimer
        interval: 1500
        onTriggered: root.copied = false
    }

    // --- pieces ---------------------------------------------------------------------

    component Chip: Rectangle {
        id: chip

        property string text: ""
        property string icon: ""
        property color tint: Theme.surfaceVariantText

        width: chipRow.implicitWidth + Theme.spacingM * 2
        height: 28
        radius: height / 2
        color: Theme.withAlpha(tint, 0.14)

        Row {
            id: chipRow

            anchors.centerIn: parent
            spacing: Theme.spacingXS

            DIcon {
                anchors.verticalCenter: parent.verticalCenter
                visible: chip.icon.length > 0
                name: chip.icon
                size: Theme.fontSizeMedium
                color: chip.tint
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                text: chip.text
                font.pixelSize: Theme.fontSizeSmall
                font.weight: Font.Medium
                color: chip.tint
            }
        }
    }

    // A footer button: filled for the voice, outlined for the rest.
    component Pill: Rectangle {
        id: pill

        property string icon: ""
        property string label: ""
        property string accessibleName: label
        property bool filled: false
        property bool wave: false

        signal clicked

        width: pillRow.implicitWidth + Theme.spacingL * 2
        height: 40
        radius: height / 2
        color: filled ? (pillHover.containsMouse ? Theme.withAlpha(Theme.primary, 0.86) : Theme.primary) : (pillHover.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.08) : "transparent")
        border.width: filled ? 0 : 1
        border.color: activeFocus ? Theme.primary : Theme.withAlpha(Theme.surfaceText, 0.22)
        activeFocusOnTab: true
        Keys.onReturnPressed: pill.clicked()
        Keys.onSpacePressed: pill.clicked()

        Row {
            id: pillRow

            anchors.centerIn: parent
            spacing: Theme.spacingS

            // While the voice speaks: four bars, as the OSD's wave (D-139).
            Row {
                anchors.verticalCenter: parent.verticalCenter
                height: 14
                spacing: 2
                visible: pill.wave

                Repeater {
                    model: 4

                    Rectangle {
                        id: bar

                        required property int index

                        anchors.verticalCenter: parent.verticalCenter
                        width: 3
                        height: 4
                        radius: 1.5
                        color: pill.filled ? Theme.surface : Theme.primary

                        SequentialAnimation on height {
                            running: pill.wave && pill.visible
                            loops: Animation.Infinite

                            PauseAnimation {
                                duration: bar.index * 90
                            }
                            NumberAnimation {
                                to: 14
                                duration: 260
                                easing.type: Easing.InOutSine
                            }
                            NumberAnimation {
                                to: 4
                                duration: 260
                                easing.type: Easing.InOutSine
                            }
                            PauseAnimation {
                                duration: (3 - bar.index) * 90
                            }
                        }
                    }
                }
            }

            DIcon {
                anchors.verticalCenter: parent.verticalCenter
                visible: !pill.wave && pill.icon.length > 0
                name: pill.icon
                size: Theme.iconSizeSmall + 2
                color: pill.filled ? Theme.surface : Theme.surfaceText
            }

            StyledText {
                anchors.verticalCenter: parent.verticalCenter
                text: pill.label
                font.pixelSize: Theme.fontSizeMedium
                font.weight: Font.Medium
                color: pill.filled ? Theme.surface : Theme.surfaceText
            }
        }

        MouseArea {
            id: pillHover

            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: pill.clicked()
        }

        Accessible.role: Accessible.Button
        Accessible.name: pill.accessibleName
        Accessible.onPressAction: pill.clicked()
    }

    // One block of the answer, faded and lifted in after the ones before it: the whole
    // answer is in within 600 ms (it arrives whole; nothing pretends to stream it).
    component Reveal: Item {
        id: reveal

        property int order: 0
        property int count: 1
        default property alias inner: holder.data

        implicitHeight: holder.childrenRect.height
        opacity: 0

        Item {
            id: holder

            width: reveal.width
            height: childrenRect.height
            y: 8
        }

        SequentialAnimation {
            running: true

            PauseAnimation {
                duration: reveal.count > 1 ? Math.round(380 * Math.min(1, reveal.order / (reveal.count - 1))) : 0
            }
            ParallelAnimation {
                NumberAnimation {
                    target: reveal
                    property: "opacity"
                    to: 1
                    duration: 220
                    easing.type: Easing.OutCubic
                }
                NumberAnimation {
                    target: holder
                    property: "y"
                    to: 0
                    duration: 220
                    easing.type: Easing.OutCubic
                }
            }
        }
    }

    component Prose: Text {
        textFormat: Text.RichText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.fontSizeLarge
        lineHeightMode: Text.ProportionalHeight
        lineHeight: 1.6
        color: Theme.surfaceText
    }

    // --- layout ---------------------------------------------------------------------

    content: Component {
        Item {
            id: body

            readonly property real pad: Theme.spacingXL
            readonly property real sideWidth: root.sources.length ? 240 : 0

            implicitHeight: pad + header.height + (asked.visible ? Theme.spacingL + asked.height : 0) + Theme.spacingXL + Math.max(answerColumn.implicitHeight, sourceColumn.implicitHeight) + Theme.spacingXL + footer.height

            // --- header: who answered, and the close button -------------------------
            Item {
                id: header

                x: body.pad
                y: body.pad
                width: body.width - body.pad * 2
                height: Math.max(closeButton.height, chips.height)

                Flow {
                    id: chips

                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - closeButton.width - Theme.spacingM
                    spacing: Theme.spacingS

                    // Which model answered (D-072), in the warning colour when it is not
                    // on this machine; a voice session's is Claude, in the cloud (D-137).
                    Chip {
                        readonly property string where: root.trustWord(root.answer.trust)

                        visible: text.length > 0
                        icon: root.session ? "terminal" : "neurology"
                        text: root.answer.model ? root.answer.model + (where ? " · " + where : "") : (root.answer.badge || "")
                        tint: root.answer.badgeRemote || (root.answer.trust && root.answer.trust !== "local") ? Theme.warning : Theme.surfaceVariantText
                    }

                    Chip {
                        visible: root.sources.length > 0
                        icon: "travel_explore"
                        text: (root.answer.intent === "ask_web" ? "SearXNG · " : "") + root.sources.length + " " + (root.sources.length === 1 ? root.t("fuente", "source") : root.t("fuentes", "sources"))
                        tint: Theme.primary
                    }
                }

                Rectangle {
                    id: closeButton

                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 40
                    height: 40
                    radius: 20
                    color: closeHover.containsMouse ? Theme.withAlpha(Theme.surfaceText, 0.12) : Theme.withAlpha(Theme.surfaceText, 0.06)
                    border.width: activeFocus ? 2 : 0
                    border.color: Theme.primary
                    activeFocusOnTab: true
                    Keys.onReturnPressed: root.orfeo.closePanel()
                    Keys.onSpacePressed: root.orfeo.closePanel()

                    DIcon {
                        anchors.centerIn: parent
                        name: "close"
                        size: Theme.iconSize - 2
                        color: Theme.surfaceText
                    }

                    MouseArea {
                        id: closeHover

                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.orfeo.closePanel()
                    }

                    DTooltipHost {
                        target: closeButton
                        hoverArea: closeHover
                        text: root.t("Cerrar", "Close")
                    }

                    Accessible.role: Accessible.Button
                    Accessible.name: root.t("Cerrar la respuesta", "Close the answer")
                    Accessible.onPressAction: root.orfeo.closePanel()
                }
            }

            // --- what was asked; a session's answer names its session instead --------
            Column {
                id: asked

                readonly property string text: root.session ? (root.answer.pet ? root.answer.pet + " " : "") + (root.answer.session || "") : (root.answer.question || "")

                x: body.pad
                y: header.y + header.height + Theme.spacingL
                width: body.width - body.pad * 2
                spacing: Theme.spacingXS
                visible: text.length > 0

                StyledText {
                    text: root.session ? root.t("Sesión con Claude", "Claude session") : root.t("Preguntaste", "You asked")
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Font.Medium
                    font.letterSpacing: 0.4
                    color: Theme.surfaceVariantText
                }

                StyledText {
                    width: parent.width
                    text: asked.text
                    textFormat: Text.PlainText
                    font.pixelSize: Math.round(Theme.fontSizeXLarge * 1.3)
                    font.weight: Font.Bold
                    color: Theme.surfaceText
                    wrapMode: Text.Wrap
                    maximumLineCount: 3
                    elide: Text.ElideRight
                }
            }

            // --- the answer, and the sources beside it --------------------------------
            Item {
                id: middle

                x: body.pad
                y: (asked.visible ? asked.y + asked.height : header.y + header.height) + Theme.spacingXL
                width: body.width - body.pad * 2
                height: footer.y - y - Theme.spacingL

                DFlickable {
                    id: scroller

                    width: parent.width - (body.sideWidth ? body.sideWidth + Theme.spacingXL : 0)
                    height: parent.height
                    contentHeight: answerColumn.implicitHeight
                    clip: true

                    Column {
                        id: answerColumn

                        width: scroller.width - Theme.spacingS
                        spacing: Theme.spacingM

                        Repeater {
                            model: root.blocks

                            Reveal {
                                id: block

                                required property var modelData
                                required property int index

                                width: answerColumn.width
                                order: index
                                count: root.blocks.length

                                Loader {
                                    width: block.width
                                    sourceComponent: ({
                                            "heading": headingBlock,
                                            "code": codeBlock,
                                            "list": listBlock,
                                            "quote": quoteBlock,
                                            "rule": ruleBlock,
                                            "table": tableBlock
                                        })[block.modelData.kind] || paragraphBlock

                                    property var data_: block.modelData
                                    property bool first: block.index === 0
                                }
                            }
                        }
                    }
                }

                DFlickable {
                    id: sideScroller

                    anchors.right: parent.right
                    width: body.sideWidth
                    height: parent.height
                    visible: root.sources.length > 0
                    contentHeight: sourceColumn.implicitHeight
                    clip: true

                    Column {
                        id: sourceColumn

                        width: sideScroller.width
                        spacing: Theme.spacingS

                        StyledText {
                            text: root.t("Fuentes", "Sources")
                            font.pixelSize: Theme.fontSizeSmall
                            font.weight: Font.Medium
                            font.letterSpacing: 0.4
                            color: Theme.surfaceVariantText
                            bottomPadding: Theme.spacingXS
                        }

                        Repeater {
                            model: root.sources

                            Rectangle {
                                id: source

                                required property var modelData
                                required property int index
                                readonly property string url: root.sourceUrl(modelData)
                                readonly property string shownTitle: root.sourceName(modelData)
                                readonly property bool live: root.openable(url)

                                width: sourceColumn.width
                                height: sourceRow.implicitHeight + Theme.spacingM * 2
                                radius: Theme.cornerRadius
                                color: sourceHover.containsMouse && live ? Theme.withAlpha(Theme.surfaceText, 0.1) : Theme.withAlpha(Theme.surfaceText, 0.05)
                                border.width: activeFocus ? 2 : 0
                                border.color: Theme.primary
                                activeFocusOnTab: live
                                Keys.onReturnPressed: root.orfeo.openLink(source.url, root.answer.lang)
                                Keys.onSpacePressed: root.orfeo.openLink(source.url, root.answer.lang)

                                Row {
                                    id: sourceRow

                                    x: Theme.spacingM
                                    y: Theme.spacingM
                                    width: parent.width - Theme.spacingM * 2
                                    spacing: Theme.spacingM

                                    Rectangle {
                                        width: 24
                                        height: 24
                                        radius: Theme.cornerRadiusS
                                        color: Theme.withAlpha(Theme.primary, 0.18)

                                        StyledText {
                                            anchors.centerIn: parent
                                            text: String(source.index + 1)
                                            font.pixelSize: Theme.fontSizeSmall
                                            font.weight: Font.Bold
                                            color: Theme.primary
                                        }
                                    }

                                    Column {
                                        width: parent.width - 24 - parent.spacing
                                        spacing: 2

                                        StyledText {
                                            width: parent.width
                                            text: source.shownTitle
                                            textFormat: Text.PlainText
                                            font.pixelSize: Theme.fontSizeMedium
                                            font.weight: Font.Medium
                                            color: Theme.surfaceText
                                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                                            maximumLineCount: 2
                                            elide: Text.ElideRight
                                        }

                                        StyledText {
                                            width: parent.width
                                            visible: text !== source.shownTitle
                                            text: root.sourceHost(source.url)
                                            textFormat: Text.PlainText
                                            font.pixelSize: Theme.fontSizeSmall
                                            color: Theme.surfaceVariantText
                                            elide: Text.ElideRight
                                        }
                                    }
                                }

                                MouseArea {
                                    id: sourceHover

                                    anchors.fill: parent
                                    enabled: source.live
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.orfeo.openLink(source.url, root.answer.lang)
                                }

                                DTooltipHost {
                                    target: source
                                    hoverArea: sourceHover
                                    text: source.url
                                }

                                Accessible.role: Accessible.Link
                                Accessible.name: root.t("Abrir fuente ", "Open source ") + (source.index + 1) + ": " + source.shownTitle + ", " + root.sourceHost(source.url)
                                Accessible.onPressAction: root.orfeo.openLink(source.url, root.answer.lang)
                            }
                        }
                    }
                }
            }

            // --- footer: the voice, copy, more; how to close ---------------------------
            Item {
                id: footer

                y: body.height - height
                width: body.width
                height: 72

                // The card's lower corners rounded, the strip's upper edge square.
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

                Row {
                    id: actions

                    x: body.pad
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spacingS

                    // The answer is said by asking for it as a voice would, «léela en
                    // voz alta» (D-145): the daemon says the last answer shown, even with
                    // tts off. While the voice speaks, the same place stops it.
                    Pill {
                        visible: !root.speaking
                        icon: "volume_up"
                        label: root.t("Leer en voz alta", "Read aloud")
                        accessibleName: root.t("Leer la respuesta en voz alta", "Read the answer aloud")
                        onClicked: root.orfeo.sayIntent("answer_say_panel", root.answer.lang)
                    }

                    Pill {
                        visible: root.speaking
                        filled: true
                        wave: true
                        label: root.t("Detener", "Stop")
                        accessibleName: root.t("Detener la voz", "Stop the voice")
                        onClicked: root.orfeo.hush()
                    }

                    Pill {
                        icon: root.copied ? "check" : "content_copy"
                        label: root.copied ? root.t("Copiado", "Copied") : root.t("Copiar", "Copy")
                        accessibleName: root.t("Copiar la respuesta", "Copy the answer")
                        onClicked: {
                            // The Markdown as the model wrote it, only on this click.
                            Quickshell.clipboardText = root.answer.answer || "";
                            root.copied = true;
                            copiedTimer.restart();
                        }
                    }

                    Pill {
                        visible: root.answer.more === true
                        icon: "unfold_more"
                        label: root.t("Cuéntame más", "Tell me more")
                        onClicked: root.orfeo.sayIntent("ask_more", root.answer.lang)
                    }

                    Pill {
                        visible: !!root.listing
                        icon: "list"
                        label: root.listing ? root.t("Ver los ", "See all ") + root.listing.count : ""
                        accessibleName: root.t("Ver la lista en el panel", "Open the list in the panel")
                        onClicked: root.orfeo.sayListed(root.listing.panel)
                    }
                }

                Row {
                    anchors.right: parent.right
                    anchors.rightMargin: body.pad
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.spacingS
                    visible: actions.width + width + Theme.spacingXL + body.pad * 2 <= body.width

                    StyledText {
                        anchors.verticalCenter: parent.verticalCenter
                        text: root.t("Di «cierra la respuesta»", "Say “close the answer”")
                        font.pixelSize: Theme.fontSizeSmall
                        color: Theme.surfaceVariantText
                    }

                    DKeycap {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "Esc"
                    }
                }
            }

            // --- one component per kind of block -------------------------------------
            Component {
                id: paragraphBlock

                Prose {
                    width: parent ? parent.width : 0
                    text: parent ? parent.data_.html : ""
                }
            }

            Component {
                id: tableBlock

                Prose {
                    width: parent ? parent.width : 0
                    topPadding: Theme.spacingXS
                    bottomPadding: Theme.spacingXS
                    lineHeight: 1.3
                    text: parent ? parent.data_.html : ""
                }
            }

            Component {
                id: headingBlock

                Prose {
                    readonly property int level: parent ? parent.data_.level : 1

                    width: parent ? parent.width : 0
                    topPadding: parent && !parent.first ? Theme.spacingS : 0
                    text: parent ? parent.data_.html : ""
                    lineHeight: 1.25
                    font.pixelSize: level <= 1 ? Theme.fontSizeXLarge + 4 : level === 2 ? Theme.fontSizeXLarge : Theme.fontSizeLarge + 1
                    font.weight: Font.Bold
                }
            }

            Component {
                id: codeBlock

                Rectangle {
                    id: code

                    readonly property var data_: parent ? parent.data_ : ({})

                    width: parent ? parent.width : 0
                    height: codeColumn.implicitHeight + Theme.spacingM * 2
                    radius: Theme.cornerRadius
                    color: Theme.surfaceContainerLow
                    border.width: 1
                    border.color: Theme.withAlpha(Theme.surfaceText, 0.08)

                    Column {
                        id: codeColumn

                        x: Theme.spacingM
                        y: Theme.spacingM
                        width: parent.width - Theme.spacingM * 2
                        spacing: Theme.spacingXS

                        StyledText {
                            visible: text.length > 0
                            text: code.data_.lang || ""
                            font.pixelSize: Theme.fontSizeSmall - 1
                            font.family: Theme.monoFontFamily
                            color: Theme.surfaceVariantText
                        }

                        Text {
                            width: parent.width
                            text: code.data_.text || ""
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                            font.family: Theme.monoFontFamily
                            font.pixelSize: Theme.fontSizeMedium - 1
                            lineHeightMode: Text.ProportionalHeight
                            lineHeight: 1.35
                            color: Theme.surfaceText
                        }
                    }
                }
            }

            Component {
                id: listBlock

                Column {
                    id: list

                    readonly property var data_: parent ? parent.data_ : ({})

                    width: parent ? parent.width : 0
                    spacing: Theme.spacingXS

                    Repeater {
                        model: list.data_.items || []

                        Row {
                            id: listRow

                            required property var modelData

                            spacing: 0

                            Item {
                                width: listRow.modelData.depth * 20
                                height: 1
                            }

                            Prose {
                                width: 26
                                text: listRow.modelData.marker
                                textFormat: Text.PlainText
                                color: listRow.modelData.ordered ? Theme.surfaceVariantText : Theme.primary
                                font.weight: listRow.modelData.ordered ? Font.Medium : Font.Bold
                            }

                            Prose {
                                width: list.width - listRow.modelData.depth * 20 - 26
                                text: listRow.modelData.html
                            }
                        }
                    }
                }
            }

            Component {
                id: quoteBlock

                Item {
                    id: quote

                    readonly property var data_: parent ? parent.data_ : ({})

                    width: parent ? parent.width : 0
                    height: quoteText.implicitHeight

                    Rectangle {
                        width: 3
                        height: parent.height
                        radius: 1.5
                        color: Theme.withAlpha(Theme.primary, 0.6)
                    }

                    Prose {
                        id: quoteText

                        x: Theme.spacingM + 3
                        width: parent.width - x
                        text: quote.data_.html || ""
                        color: Theme.surfaceVariantText
                        font.italic: true
                    }
                }
            }

            Component {
                id: ruleBlock

                Item {
                    width: parent ? parent.width : 0
                    height: Theme.spacingM

                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width
                        height: 1
                        color: Theme.withAlpha(Theme.surfaceText, 0.12)
                    }
                }
            }
        }
    }
}
