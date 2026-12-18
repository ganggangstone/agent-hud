"""대시보드 포트에 다른 프로그램이 떠 있으면 Agent HUD로 치지 않는다.
열려 있기만 하면 '이미 떠 있다'고 보고 끝내던 때, 옛 설치본이 쓰던 7717을 다른 대시보드가
물려받자 새 서버가 뜨자마자 끝나기를 반복했다.
   python3 tests/test_port_owner.py"""
import http.client, http.server, importlib.util, json, os, socketserver, threading
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)


def serve(handler):
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Other(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<!doctype html><title>something else</title>"
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass


def check_http(port):
    def request(method, route, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request(method, route, body)
            reply = connection.getresponse()
            data = reply.read()
            assert int(reply.getheader("Content-Length")) == len(data)
            return reply.status, reply.getheader("Content-Type"), data
        finally:
            connection.close()

    for route, mime in (("/", "text/html; charset=utf-8"), ("/icon.png", "image/png"),
                        ("/manifest.json", "application/manifest+json")):
        status, content_type, body = request("GET", route)
        assert status == 200 and content_type == mime and body

    def post(route, body=None):
        status, content_type, raw = request("POST", route, body)
        assert content_type == "application/json; charset=utf-8"
        return status, json.loads(raw)

    for body in (b"{", b"[]", b"null", b'"string"'):
        for route in ("/api/group", "/api/activate", "/api/worktrees"):
            assert post(route, body) == (400, {"ok": False, "error": "bad request"})
    nested = b"[" * 3000 + b"]" * 3000
    assert post("/api/group", nested) == (400, {"ok": False, "error": "bad request"})
    assert post("/api/missing", b"{")[0] == 404
    with patch.object(hud, "PROJECT_DIR", "/known"), patch.object(hud, "known_projects", return_value=["/known"]), \
            patch.object(hud, "assign_set", return_value=(True, "")) as assign, \
            patch.object(hud, "snapshot_group", return_value=(True, "")) as snapshot:
        status, result = post("/api/activate")
        assert status == 200 and result["ok"] is True and result["error"] == ""
        assert "agy_preview" in result
        assign.assert_called_once_with("", "/known")
        assert post("/api/group", b'{"action":"snapshot","group":"video"}') == (
            400, {"ok": False, "error": "unknown project"})
        snapshot.assert_not_called()
        assert post("/api/group", b'{"action":"snapshot","group":"video","project":"/known"}')[0] == 200
        snapshot.assert_called_once_with("video", "/known")
    with patch.object(hud, "pick_folder", return_value=None), patch.object(hud, "brew_prefix", return_value=None):
        assert post("/api/pick-folder", b"{") == (200, {"ok": False, "path": ""})
        assert post("/api/update", b"{") == (400, {"ok": False, "error": "not a Homebrew install"})


def main():
    other = serve(Other)
    port = other.server_address[1]
    assert not hud.hud_alive(port), "다른 프로그램을 Agent HUD로 봤다"
    other.shutdown()

    me = serve(hud.Handler)
    try:
        assert hud.hud_alive(me.server_address[1]), "Agent HUD를 못 알아봤다"
        check_http(me.server_address[1])
    finally:
        me.shutdown()
        me.server_close()
    print("PASS")


if __name__ == "__main__":
    main()
