import QtQuick
// Stands in for DMS's DIcon: a box showing the icon's first letter; tests find icons by 'name'.
Rectangle { property string name; property real size: 16; property bool filled; width: size; height: size; radius: 3; color: "transparent"; border.color: "#888"; Text { anchors.centerIn: parent; text: parent.name.charAt(0); color: "#888"; font.pixelSize: 10 } }
