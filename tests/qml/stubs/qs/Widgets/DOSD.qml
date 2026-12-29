import QtQuick
// Stands in for DMS's DOSD since 2.2: an Item a surface shared by every OSD hosts, which
// takes clicks inside its `maskItem` alone. The content is loaded at the OSD's size.
Item {
    id: dosd
    property alias content: loader.sourceComponent
    property alias contentLoader: loader
    property string osdKind
    property bool enableMouseInteraction
    property int autoHideInterval
    property real osdWidth: 480
    property real osdHeight: 80
    property real surfaceRadius: 28
    property bool attached: true
    readonly property Item maskItem: card
    property bool shouldBeVisible: true
    property var screen: ({ name: "x", width: 1920 })
    function show() {}
    function hide() {}
    width: osdWidth
    height: osdHeight
    Rectangle { id: card; anchors.fill: parent; radius: dosd.surfaceRadius; color: "#1e1c23" }
    Loader { id: loader; width: dosd.osdWidth; height: dosd.osdHeight }
}
