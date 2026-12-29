import QtQuick
import qs.DCommon.Widgets

DIcon {
    id: icon

    property var widget: null

    name: widget ? widget.pillIcon : "mic"
    size: widget ? widget.iconSize : 18
    color: widget ? widget.pillColor : "gray"
    filled: !!widget && (widget.look === "listening" || widget.look === "dictating" || widget.look === "latched" || widget.look === "pending")
    opacity: widget && widget.dimmed ? 0.45 : 1

    SequentialAnimation on scale {
        running: !!icon.widget && icon.widget.animated
        loops: Animation.Infinite
        alwaysRunToEnd: true

        NumberAnimation {
            to: icon.widget && icon.widget.look === "busy" ? 0.8 : 1.12
            duration: 550
            easing.type: Easing.InOutSine
        }
        NumberAnimation {
            to: 1
            duration: 550
            easing.type: Easing.InOutSine
        }
    }
}
