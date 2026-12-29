pragma ComponentBehavior: Bound

import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Common

// The rings `point_at` draws round controls on screen (D-220): one surface per screen,
// over everything, taking no keyboard and no click, shown only while it has a ring.
// The boxes come in the compositor's layout pixels; `orfeo.pointedOn` puts them in this
// screen's own.
PanelWindow {
    id: root

    property var orfeo: null
    property var modelData
    readonly property var rings: orfeo && modelData ? orfeo.pointedOn(modelData) : []

    screen: modelData
    visible: rings.length > 0
    color: "transparent"
    WlrLayershell.namespace: "dms:orfeo-pointer"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.exclusiveZone: -1
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    // An empty input region: every click goes to the window under the ring.
    mask: Region {}

    Repeater {
        model: root.rings

        delegate: Item {
            id: ring

            required property var modelData
            readonly property int pad: 6

            x: modelData.x - pad
            y: modelData.y - pad
            width: modelData.width + pad * 2
            height: modelData.height + pad * 2

            Rectangle {
                anchors.fill: parent
                radius: Theme.cornerRadius + ring.pad
                color: "transparent"
                border.width: 3
                border.color: Theme.primary

                SequentialAnimation on opacity {
                    loops: Animation.Infinite
                    running: root.visible
                    NumberAnimation {
                        from: 1
                        to: 0.45
                        duration: 600
                        easing.type: Easing.InOutQuad
                    }
                    NumberAnimation {
                        from: 0.45
                        to: 1
                        duration: 600
                        easing.type: Easing.InOutQuad
                    }
                }
            }

            Rectangle {
                visible: ring.modelData.n > 0
                width: 26
                height: 26
                radius: 13
                x: -width / 2
                y: -height / 2
                color: Theme.primary

                Text {
                    anchors.centerIn: parent
                    text: ring.modelData.n
                    color: Theme.onPrimary
                    font.pixelSize: 14
                    font.bold: true
                }
            }
        }
    }
}
