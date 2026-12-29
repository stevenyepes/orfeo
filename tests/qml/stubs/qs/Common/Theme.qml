pragma Singleton
import QtQuick
// Stands in for DMS's Theme: the metrics and colours the plugin reads, in DMS's dark defaults.
QtObject {
    property real cornerRadius: 12
    property real cornerRadiusS: 8
    property real cornerRadiusXL: 28
    property color error: "#ffb4ab"
    property string fontFamily: "Inter"
    property string monoFontFamily: "monospace"
    property real fontSizeSmall: 12
    property real fontSizeMedium: 14
    property real fontSizeLarge: 16
    property real fontSizeXLarge: 20
    property real iconSize: 24
    property real iconSizeSmall: 16
    property real osdHeight: 80
    property color primary: "#a8c7fa"
    property color primaryText: "#062e6f"
    property int shortDuration: 150
    property real spacingXS: 4
    property real spacingS: 8
    property real spacingM: 12
    property real spacingL: 16
    property real spacingXL: 24
    property color success: "#a8dab5"
    property color surface: "#121116"
    property color surfaceContainer: "#1e1c23"
    property color surfaceContainerLow: "#232129"
    property color surfaceContainerHigh: "#2c2a33"
    property color surfaceContainerHighest: "#36343c"
    property color surfaceText: "#e6e1e9"
    property color surfaceVariantText: "#b9b4c1"
    property color tertiary: "#d0bcff"
    property color warning: "#ffb59a"
    function withAlpha(c, a) { return Qt.rgba(c.r, c.g, c.b, a); }
}
