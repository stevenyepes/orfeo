import QtQuick
// Stands in for DMS's qs.DCommon.Widgets StyledText.
// DMS wraps and elides by default: a label meant for one line must say NoWrap.
Text { color: "white"; font.pixelSize: 14; wrapMode: Text.WordWrap; elide: Text.ElideRight }
