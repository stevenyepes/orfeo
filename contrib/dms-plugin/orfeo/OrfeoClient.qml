import QtQuick
import Quickshell
import Quickshell.Io
import qs.DCommon.Common as DCommon

// Two connections to orfeod: one for requests (status, history, help) and one that
// subscribes to the event stream. DSocket redials with backoff, so a daemon restart
// only costs a few seconds of "disconnected".
Item {
    id: root

    // Another socket than orfeod's, as the fake event source's (contrib/dev/fake_events.py)
    // for trying the UI by hand; "" is orfeod's.
    property string socket: ""
    property string path: socket || (Quickshell.env("XDG_RUNTIME_DIR") || "") + "/orfeo/orfeo.sock"
    property bool active: true

    readonly property bool linked: requests.linkUp
    readonly property bool subscribed: _subscribed && events.linkUp
    // True once the daemon accepted `subscribe` with `ui: true`: it then leaves the
    // feedback to this plugin instead of sending desktop notifications.
    property bool uiAccepted: false

    // DSocket dials on a change of `connected`, not on its initial value.
    property bool _started: false
    property bool _subscribed: false
    property bool _plainSubscribeSent: false
    property int _nextId: 1
    property var _waiting: []

    signal event(var message)
    signal requestsUp
    signal eventsUp
    signal eventsDown

    Component.onCompleted: _started = true

    // A new path is dialled once every binding on it has settled: the sockets drop their
    // link, then dial again, since DSocket dials only on a change of `connected`.
    onPathChanged: {
        if (!_started)
            return;
        _started = false;
        Qt.callLater(() => root._started = true);
    }

    function request(message, callback) {
        if (!requests.linkUp) {
            if (callback)
                callback({ "ok": false, "error": "orfeod no está conectado" });
            return;
        }
        const id = _nextId++;
        _waiting.push({ "id": id, "callback": callback || null });
        const body = Object.assign({}, message, { "id": id });
        requests.send(body);
    }

    function _settle(reply) {
        let index = -1;
        if (reply && reply.id !== undefined)
            index = _waiting.findIndex(w => w.id === reply.id);
        // An unparseable request is answered without its id; replies come in order.
        if (index < 0)
            index = 0;
        if (index >= _waiting.length)
            return;
        const waiter = _waiting.splice(index, 1)[0];
        if (waiter.callback)
            waiter.callback(reply);
    }

    function _failWaiting() {
        const waiting = _waiting;
        _waiting = [];
        for (const w of waiting) {
            if (w.callback)
                w.callback({ "ok": false, "error": "conexión perdida" });
        }
    }

    function _parse(line) {
        const text = line.trim();
        if (!text)
            return null;
        try {
            const value = JSON.parse(text);
            return (value && typeof value === "object") ? value : null;
        } catch (e) {
            console.warn("orfeo: unparseable line from daemon:", e.message);
            return null;
        }
    }

    DCommon.DSocket {
        id: requests
        path: root.path
        connected: root._started && root.active

        parser: SplitParser {
            onRead: line => {
                const reply = root._parse(line);
                if (reply)
                    root._settle(reply);
            }
        }

        onConnectionStateChanged: {
            if (linkUp) {
                root.requestsUp();
            } else {
                root._failWaiting();
            }
        }
    }

    DCommon.DSocket {
        id: events
        path: root.path
        connected: root._started && root.active

        parser: SplitParser {
            onRead: line => {
                const message = root._parse(line);
                if (!message)
                    return;
                if (message.event !== undefined) {
                    root.event(message);
                    return;
                }
                if (message.ok === true && message.subscribed === true) {
                    root._subscribed = true;
                    root.uiAccepted = !root._plainSubscribeSent;
                    root.eventsUp();
                    return;
                }
                if (message.ok === false && !root._subscribed && !root._plainSubscribeSent) {
                    // A daemon without `ui` support rejects the unknown field: subscribe
                    // plainly and let it keep sending its own notifications.
                    root._plainSubscribeSent = true;
                    events.send({ "cmd": "subscribe" });
                }
            }
        }

        onConnectionStateChanged: {
            if (linkUp) {
                root._subscribed = false;
                root._plainSubscribeSent = false;
                root.uiAccepted = false;
                events.send({ "cmd": "subscribe", "ui": true });
            } else {
                const was = root._subscribed;
                root._subscribed = false;
                root.uiAccepted = false;
                if (was)
                    root.eventsDown();
            }
        }
    }
}
