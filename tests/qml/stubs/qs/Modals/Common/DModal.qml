import QtQuick
// Stands in for DMS's DModal: no layer-shell window; open()/close() toggle 'shown' and the content loads into a FocusScope.
Item {
    id: m
    property string layerNamespace
    property real cornerRadius
    property color backgroundColor
    property real modalWidth: 400
    property real modalHeight: 300
    property Component content
    // DMS's default: the Top layer, under a fullscreen window.
    property bool useOverlayLayer: false
    readonly property real screenWidth: 1280
    readonly property real screenHeight: 1000
    readonly property alias contentLoader: loader
    readonly property alias modalFocusScope: scope
    property bool shown: false
    signal opened
    signal dialogClosed
    signal backgroundClicked
    function open() { shown = true; opened(); }
    function close() { if (shown) { shown = false; dialogClosed(); } }
    width: modalWidth
    height: modalHeight
    FocusScope {
        id: scope
        anchors.fill: parent
        focus: true
        Rectangle { anchors.fill: parent; color: m.backgroundColor; radius: m.cornerRadius }
        Loader { id: loader; anchors.fill: parent; sourceComponent: m.content }
    }
}
