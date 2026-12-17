"""로컬 서버는 Host 가 이 서버의 loopback 주소가 아닌 요청(DNS rebinding)과, 다른 출처에서 온 변경 요청을 403 으로 거절한다.
Origin 이 없는 요청(CLI·세션 훅이 보내는 것)과 같은 출처의 화면 요청은 그대로 통과한다.
   python3 tests/test_origin_guard.py"""
import http.client, importlib.util, json, os, socketserver, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["AGENT_HUD_HOME"] = tmp
spec = importlib.util.spec_from_file_location("hud", os.path.join(ROOT, "server.py"))
hud = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud)

srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), hud.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]


def call(method, route, host=None, origin=None):
    headers = {"Host": host or f"127.0.0.1:{port}"}
    if origin:
        headers["Origin"] = origin
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, route, b'{"path": "/nonexistent-dir"}' if method == "POST" else None, headers)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


try:
    me = f"http://127.0.0.1:{port}"
    # 허용: 화면(같은 출처, localhost 와 [::1] 포함)과 Origin 없는 CLI·훅 요청
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
        assert call("GET", "/manifest.json", host)[0] == 200, host
        assert call("POST", "/api/register", host, f"http://{host}")[0] == 400, host     # 통과해 라우트가 처리(없는 폴더)
    assert call("POST", "/api/register")[0] == 400
    # 거절: 다른 Host(DNS rebinding), 다른 포트, 다른 출처의 변경 요청, Origin: null
    for host in ("evil.example", f"evil.example:{port}", f"127.0.0.1:{port + 1}", "127.0.0.1"):
        status, body = call("GET", "/api/state", host)
        assert status == 403 and json.loads(body)["ok"] is False, (host, status)
        assert call("POST", "/api/register", host)[0] == 403, host
    for origin in ("http://evil.example", "null", f"http://localhost:{port + 1}", "https://127.0.0.1:%d" % port):
        assert call("POST", "/api/register", None, origin)[0] == 403, origin
    assert not hud.read_json(hud.PROJECTS_FILE, {}).get("/nonexistent-dir")
    print("PASS")
finally:
    srv.shutdown()
    srv.server_close()
