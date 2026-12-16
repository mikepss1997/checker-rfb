"""Bridge HTTP->HTTP proxy com auth (para chromium, que nao suporta http+auth em alguns casos).

Uso: python3 bridge_socks.py <porta> <usuario> <senha_upstream>
"""

import socket
import sys
import threading

import socks

UP_HOST = "select.gmproxys.com"
UP_PORT = 1000


def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        try:
            a.shutdown(socket.SHUT_RD)
        except OSError:
            pass
        try:
            b.shutdown(socket.SHUT_RD)
        except OSError:
            pass


def upstream():
    s = socks.socksocket()
    s.set_proxy(socks.HTTP, UP_HOST, UP_PORT, True, USER, PASS)
    s.settimeout(40)
    return s


def handle(client):
    try:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = client.recv(8192)
            if not chunk:
                client.close()
                return
            data += chunk
        linha = data.split(b"\r\n")[0].decode(errors="replace")
        metodo, alvo, _ = linha.split(" ", 2)
        if metodo == "CONNECT":
            host, port = alvo.split(":")
            up = upstream()
            up.connect((host, int(port)))
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            # GET/POST absoluto (http simples): extrai host da URL
            rest = data
            url = alvo.split("://", 1)[1]
            hostport = url.split("/", 1)[0]
            host, port = (hostport.split(":") + [80])[:2]
            caminho = "/" + url.split("/", 1)[1] if "/" in url else "/"
            up = upstream()
            up.connect((host, int(port)))
            nova = linha.replace(alvo, caminho).encode() + b"\r\n"
            corpo = data.split(b"\r\n", 1)[1]
            up.sendall(nova + corpo)
            client.sendall(b"HTTP/1.1 200 OK\r\n"[:0])  # resposta vem do upstream
            pipe(up, client)
            client.close()
            return
        t1 = threading.Thread(target=pipe, args=(client, up), daemon=True)
        t2 = threading.Thread(target=pipe, args=(up, client), daemon=True)
        t1.start()
        t2.start()
    except Exception as e:
        try:
            client.sendall(b"HTTP/1.1 502 bridge\r\n\r\n")
        except OSError:
            pass
        print("bridge erro:", e, flush=True)
        client.close()


USER, PASS = sys.argv[2], sys.argv[3]

srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", int(sys.argv[1])))
srv.listen(64)
print(f"bridge on 127.0.0.1:{sys.argv[1]} -> {UP_HOST}:{UP_PORT}", flush=True)
while True:
    c, _ = srv.accept()
    c.settimeout(60)
    threading.Thread(target=handle, args=(c,), daemon=True).start()
