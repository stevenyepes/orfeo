import QtQuick
// Stands in for Quickshell.Io's FileView: tests set `content` (null: no file), then call
// fileChanged() as an edit would; reload() reads it, as the real one reads the disk.
QtObject {
    property string path: ""
    property bool watchChanges: false
    property bool printErrors: true
    property var content: null
    property int reloads: 0
    signal loaded
    signal loadFailed(var error)
    signal fileChanged
    function text() { return content === null ? "" : String(content); }
    function reload() {
        reloads++;
        if (content === null)
            loadFailed(2);
        else
            loaded();
    }
}
