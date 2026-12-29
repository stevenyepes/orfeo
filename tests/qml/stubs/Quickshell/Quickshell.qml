pragma Singleton
import QtQuick
// Stands in for the Quickshell singleton: the screens the daemon puts its OSD on, and env().
QtObject {
    property var screens: [{ name: "DP-1" }]
    property string clipboardText: ""
    function env(name) { return name === "XDG_RUNTIME_DIR" ? "/run/user/1000" : ""; }
}
