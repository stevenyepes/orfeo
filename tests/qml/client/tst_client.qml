import QtQuick
import QtTest

Item {
    OrfeoClient {
        id: c
    }

    function sockets() {
        const out = [];
        for (let i = 0; i < c.children.length; i++)
            if (c.children[i].dialled !== undefined)
                out.push(c.children[i]);
        return out;
    }

    TestCase {
        name: "ClientSocket"

        function init() {
            c.socket = "";
            wait(0);
            for (const s of sockets())
                s.dialled = [];
        }

        function test_orfeods_socket_by_default() {
            compare(c.path, "/run/user/1000/orfeo/orfeo.sock");
            compare(sockets().length, 2);
        }

        function test_another_socket_is_dialled_once_set() {
            c.socket = "/tmp/fake/orfeo.sock";
            compare(c.path, "/tmp/fake/orfeo.sock");
            wait(0);
            for (const s of sockets()) {
                verify(s.connected);
                compare(s.dialled, ["/tmp/fake/orfeo.sock"]);
            }
            c.socket = "";
            wait(0);
            for (const s of sockets())
                compare(s.dialled, ["/tmp/fake/orfeo.sock", "/run/user/1000/orfeo/orfeo.sock"]);
        }
    }
}
