import QtQuick
// Stands in for DMS's DSocket: no socket; it records each path dialled (on a change of
// `connected` to true, as DSocket dials) and each message sent.
Item {
    property string path: ""
    property var parser: null
    property bool connected: false
    property bool linkUp: false
    property var dialled: []
    property var sent: []
    signal connectionStateChanged
    onConnectedChanged: {
        if (connected)
            dialled = dialled.concat([path]);
    }
    function send(data) {
        sent = sent.concat([data]);
    }
}
