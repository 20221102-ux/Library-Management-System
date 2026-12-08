"""반납 웹페이지: 학생이 휴대폰 브라우저로 학번과 사진을 올리는 작은 웹 서버

학생회 노트북에서 프로그램과 함께 켜 두면, 같은 네트워크(와이파이)의 휴대폰에서
반납함 QR 을 찍어 접속할 수 있다. 올린 사진은 반납 폴더에 '학번_시각.jpg' 로 저장되고,
프로그램이 반납 폴더를 확인해 자동으로 처리한다 (inbox.py).

  GET  /?k=토큰         반납 화면 (학번 입력 + 사진 찍기)
  POST /upload          사진 저장
  GET  /result?sid=학번  내 반납 결과 (물품 이름과 상태만, 이름은 보여주지 않음)
  GET  /suggest?k=토큰  익명 건의 쓰기 (필요한 물품, 고장·분실, 기타)
  POST /suggest         건의 저장 (학번·이름·접속 주소는 저장하지 않음)

Python 표준 라이브러리(http.server)만 쓴다.
"""
import datetime as dt
import html
import os
import re
import socket
import threading
import time
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import rental_core as core

MAX_BYTES = 20 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}

STYLE = """<meta name=viewport content="width=device-width,initial-scale=1">
<style>body{font-family:sans-serif;max-width:480px;margin:24px auto;padding:0 16px;color:#222}
h1{font-size:22px;color:#2f5d8a}input,button{font-size:18px;width:100%;box-sizing:border-box;padding:12px;margin:8px 0}
select,textarea{font-size:18px;width:100%;box-sizing:border-box;padding:12px;margin:8px 0}
button{background:#2f5d8a;color:#fff;border:0;border-radius:8px}.box{background:#f5f3ee;padding:12px;border-radius:8px}
.ok{color:#1b7f3b}.wait{color:#b26a00}.err{color:#c62828}li{margin:6px 0}</style>"""


def local_ip():
    """이 노트북의 네트워크 주소 (휴대폰이 접속할 주소)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))   # 실제로 보내지는 않고, 나가는 길의 내 주소만 알아냄
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def page(title, body):
    return f"<!doctype html><html><head><meta charset=utf-8><title>{title}</title>{STYLE}</head><body>{body}</body></html>"


def form_page(token, msg=""):
    return page("복지물품 반납", f"""
<h1>LOOP 복지물품 반납</h1>
<div class=box>① 물건을 반납함에 두고<br>② <b>물건과 반납함 QR이 함께 보이게</b> 사진을 찍은 뒤<br>③ 학번을 넣고 [반납하기]를 누르세요.</div>
{msg}
<form method=post action=/upload enctype=multipart/form-data>
<input type=hidden name=k value="{html.escape(token)}">
<input name=sid inputmode=numeric pattern="[0-9]{{8}}" maxlength=8 placeholder="학번 8자리" required>
<input type=file name=photo accept="image/*" capture=environment required>
<button>반납하기</button></form>
<p><a href="/result">내 반납 결과 보기</a></p>
<p><a href="/suggest?k={html.escape(token)}">필요한 물품이 있나요? 익명으로 건의하기</a></p>""")


def suggest_page(token, msg="", text=""):
    opts = "".join(f"<option>{c}</option>" for c in core.SUGGEST_CATEGORIES)
    return page("익명 건의함", f"""
<h1>LOOP 익명 건의함</h1>
<div class=box>필요한 복지물품, 고장·분실된 물품, 그 밖의 건의를 남겨 주세요.<br>
<b>이름·학번은 받지 않아요.</b> 학생회 임원만 볼 수 있어요.</div>
{msg}
<form method=post action=/suggest>
<input type=hidden name=k value="{html.escape(token)}">
<select name=category>{opts}</select>
<textarea name=body rows=6 maxlength=500 placeholder="예: 보조배터리도 빌릴 수 있으면 좋겠어요" required>{html.escape(text)}</textarea>
<button>보내기</button></form>""")


class Handler(BaseHTTPRequestHandler):
    db_path = "rental.db"
    server_version = "LOOPReturn/1.0"
    recent = {}                      # 접속 주소 → 마지막 건의 시각 (도배 막기, 메모리에만 잠깐 둠)
    recent_lock = threading.Lock()
    SUGGEST_GAP = 20                 # 같은 휴대폰에서 다음 건의까지 기다릴 초

    def log_message(self, *args):     # 콘솔에 접속 기록을 찍지 않음
        pass

    def _send(self, body, code=200):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _setting(self, key):
        conn = core.connect(self.db_path)     # 요청마다 따로 연결 (스레드마다 다른 연결이 필요)
        try:
            return core.get_setting(conn, key)
        finally:
            conn.close()

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/":
            self._send(form_page(q.get("k", [""])[0]))
        elif url.path == "/suggest":
            self._send(suggest_page(q.get("k", [""])[0]))
        elif url.path == "/result":
            self._send(self.result_page(q.get("sid", [""])[0].strip()))
        else:
            self._send(page("없음", "<p>페이지가 없습니다</p>"), 404)

    def result_page(self, sid):
        form = """<form><input name=sid inputmode=numeric maxlength=8 placeholder="학번 8자리">
<button>결과 보기</button></form>"""
        if not core.SID_RE.match(sid):
            return page("반납 결과", "<h1>내 반납 결과</h1>" + form)
        conn = core.connect(self.db_path)
        try:
            rows = conn.execute("SELECT item_id, due_date, return_date, status, method FROM rentals "
                                "WHERE sid=? ORDER BY id DESC LIMIT 10", (sid,)).fetchall()
            wait = conn.execute("SELECT received, reason FROM return_requests WHERE sid=? AND status='대기' "
                                "ORDER BY id DESC", (sid,)).fetchall()
        finally:
            conn.close()
        items = []
        for r in rows:
            if r["status"] == core.R_RETURNED:
                items.append(f"<li class=ok>{r['item_id']} — 반납 완료 ({r['return_date']}, {r['method']})</li>")
            elif r["status"] == core.R_PENDING:
                items.append(f"<li class=wait>{r['item_id']} — 관리자 확인 중</li>")
            else:
                items.append(f"<li>{r['item_id']} — 대여 중 (반납예정 {r['due_date']})</li>")
        for w in wait:
            items.append(f"<li class=wait>{w['received'][5:16].replace('T', ' ')} 올린 사진 — 관리자 확인 중</li>")
        body = "<ul>" + "".join(items) + "</ul>" if items else "<p>기록이 없습니다.</p>"
        return page("반납 결과", f"<h1>{sid[:4]}****의 반납 결과</h1>{body}"
                                 "<p>사진은 10초쯤 뒤에 처리됩니다. 새로고침해 보세요.</p>" + form)

    def suggest_post(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 20000:
            return self._send(suggest_page("", "<p class=err>내용이 너무 깁니다</p>"), 413)
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        token = form.get("k", [""])[0]
        category, body = form.get("category", [""])[0], form.get("body", [""])[0]
        if token != self._setting("web_token"):
            return self._send(suggest_page(token, "<p class=err>건의함 QR을 다시 찍어 접속하세요.</p>", body), 403)
        ip, now = self.client_address[0], time.time()
        with self.recent_lock:
            if now - self.recent.get(ip, 0) < self.SUGGEST_GAP:
                return self._send(suggest_page(token, "<p class=err>잠시 뒤에 다시 보내 주세요.</p>", body), 429)
        conn = core.connect(self.db_path)
        try:
            core.add_suggestion(conn, category, body)
        except core.RentalError as e:
            return self._send(suggest_page(token, f"<p class=err>{html.escape(str(e))}</p>", body), 400)
        finally:
            conn.close()
        with self.recent_lock:
            self.recent[ip] = now
            for k in [k for k, t in self.recent.items() if now - t > 600]:   # 오래된 기록은 지움
                del self.recent[k]
        self._send(page("건의 완료", f"""<h1 class=ok>건의가 전달됐어요</h1>
<p>소중한 의견 고마워요. 학생회에서 확인한 뒤 반영할게요.</p>
<p><a href="/suggest?k={html.escape(token)}">하나 더 건의하기</a></p>"""))

    def do_POST(self):
        if urlparse(self.path).path == "/suggest":
            return self.suggest_post()
        if urlparse(self.path).path != "/upload":
            return self._send(page("없음", "<p>페이지가 없습니다</p>"), 404)
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BYTES:
            return self._send(form_page("", "<p class=err>사진이 너무 큽니다 (20MB 이하)</p>"), 413)
        body = self.rfile.read(length)
        msg = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {self.headers.get('Content-Type')}\r\n\r\n".encode() + body)
        fields, photo, ctype = {}, None, ""
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if name == "photo":
                photo, ctype = part.get_payload(decode=True), part.get_content_type()
            elif name:
                fields[name] = part.get_content().strip()
        token, sid = fields.get("k", ""), fields.get("sid", "")
        if token != self._setting("web_token"):
            return self._send(form_page(token, "<p class=err>반납함의 QR을 다시 찍어 접속하세요.</p>"), 403)
        if not core.SID_RE.match(sid):
            return self._send(form_page(token, "<p class=err>학번은 숫자 8자리입니다.</p>"), 400)
        if not photo or ctype not in IMAGE_TYPES:
            return self._send(form_page(token, "<p class=err>사진(jpg, png)을 올려 주세요.</p>"), 400)
        box = self._setting("inbox_dir")
        os.makedirs(box, exist_ok=True)
        name = f"{sid}_{dt.datetime.now():%Y%m%d-%H%M%S}{IMAGE_TYPES[ctype]}"
        tmp = os.path.join(box, "." + name)             # 다 쓴 뒤 이름을 바꿔, 반쯤 저장된 파일을 처리하지 않게
        with open(tmp, "wb") as f:
            f.write(photo)
        os.replace(tmp, os.path.join(box, name))
        self._send(page("접수 완료", f"""<h1 class=ok>사진을 받았습니다</h1>
<p>사진을 확인해 자동으로 반납 처리합니다. 사진이 애매하면 관리자가 확인한 뒤 반납됩니다.</p>
<p><a href="/result?sid={sid}">내 반납 결과 보기</a></p>"""))


class WebReturnServer:
    """GUI 에서 켜고 끄는 반납 웹 서버"""

    def __init__(self, db_path):
        self.db_path = db_path
        self.httpd = None

    @property
    def running(self):
        return self.httpd is not None

    def start(self, port=8000):
        handler = type("H", (Handler,), {"db_path": self.db_path})
        self.httpd = ThreadingHTTPServer(("0.0.0.0", int(port)), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return f"http://{local_ip()}:{self.httpd.server_address[1]}"

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
