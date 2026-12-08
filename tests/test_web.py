"""반납 웹페이지와 반납함 QR·촬영 시각 확인 테스트"""
import datetime as dt
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import inbox
import marker
import rental_core as core
import web_return
from fake_clip import FakeBackend, make_photo
from photo_ai import PhotoAI
from PIL import Image

D0 = dt.date(2026, 12, 2)
NOW = dt.datetime(2026, 12, 2, 11, 0)


def multipart(fields, photo_bytes, ctype="image/jpeg"):
    b = "----loopboundary"
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="p.jpg"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n'.encode() + photo_bytes + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


class TestWeb(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = core.connect(self.db)
        self.box = os.path.join(self.tmp, "inbox")
        core.set_settings(self.conn, {"web_token": "abcd1234", "inbox_dir": self.box,
                                      "photo_dir": os.path.join(self.tmp, "photos"), "require_member": "0"})
        core.add_item_type(self.conn, "우산", 2, "an umbrella")
        self.srv = web_return.WebReturnServer(self.db)
        url = self.srv.start(0)
        self.base = "http://127.0.0.1:" + url.rsplit(":", 1)[1]

    def tearDown(self):
        self.srv.stop()
        self.conn.close()
        shutil.rmtree(self.tmp)

    def post(self, fields, data=b"\xff\xd8fakejpeg", ctype="image/jpeg"):
        body, ct = multipart(fields, data, ctype)
        req = urllib.request.Request(self.base + "/upload", data=body, headers={"Content-Type": ct})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_form_and_upload(self):
        with urllib.request.urlopen(self.base + "/?k=abcd1234") as r:
            self.assertIn('value="abcd1234"', r.read().decode())
        code, text = self.post({"k": "abcd1234", "sid": "20221102"})
        self.assertEqual(code, 200)
        self.assertIn("사진을 받았습니다", text)
        files = os.listdir(self.box)
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].startswith("20221102_") and files[0].endswith(".jpg"))
        self.assertEqual(inbox.find_sid(files[0]), "20221102")

    def test_rejects(self):
        self.assertEqual(self.post({"k": "wrong", "sid": "20221102"})[0], 403)
        self.assertEqual(self.post({"k": "abcd1234", "sid": "2022"})[0], 400)
        self.assertEqual(self.post({"k": "abcd1234", "sid": "20221102"}, ctype="text/plain")[0], 400)
        self.assertFalse(os.path.exists(self.box) and os.listdir(self.box))

    def test_result_page(self):
        core.rent(self.conn, "우산", "홍길동", "20221102", today=D0)
        with urllib.request.urlopen(self.base + "/result?sid=20221102") as r:
            text = r.read().decode()
        self.assertIn("우산-01 — 대여 중", text)
        self.assertNotIn("홍길동", text)          # 이름은 보여주지 않는다

    def test_inbox_marker_and_age(self):
        ai = PhotoAI(FakeBackend, model_dir=os.path.join(self.tmp, "model"))
        for sid in ("20221102", "20231001"):
            core.rent(self.conn, "우산", "학생", sid, today=D0)
        os.makedirs(self.box, exist_ok=True)
        poster = os.path.join(self.tmp, "poster.png")
        marker.save_poster(poster, marker.qr_url("http://1.2.3.4:8000", "abcd1234"))
        # 1) 빨간 우산 사진 + 반납함 QR → 자동 반납
        bg = Image.new("RGB", (3000, 4000), (220, 30, 30))
        bg.paste(Image.open(poster).resize((570, 750)), (1200, 2200))
        bg.save(os.path.join(self.box, "20221102_a.jpg"), quality=90)
        # 2) QR 없는 사진 → 확인 대기
        make_photo(os.path.join(self.box, "20231001_b.png"), (220, 30, 30))
        out = sorted(inbox.process_inbox(self.conn, ai, today=D0))
        self.assertEqual([k for k, _ in out], ["auto", "request"])
        self.assertIn("반납함 QR이 없음", core.requests(self.conn)[0]["reason"])

    def post_suggest(self, fields):
        import urllib.parse
        req = urllib.request.Request(self.base + "/suggest", data=urllib.parse.urlencode(fields).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_suggestion_box(self):
        with urllib.request.urlopen(self.base + "/?k=abcd1234") as r:
            self.assertIn("/suggest?k=abcd1234", r.read().decode())          # 반납 화면에서 건의 링크
        with urllib.request.urlopen(self.base + "/suggest?k=abcd1234") as r:
            self.assertIn("익명 건의함", r.read().decode())
        self.assertEqual(self.post_suggest({"k": "wrong", "category": "필요한 물품", "body": "보조배터리"})[0], 403)
        self.assertEqual(self.post_suggest({"k": "abcd1234", "category": "필요한 물품", "body": "a"})[0], 400)
        code, text = self.post_suggest({"k": "abcd1234", "category": "필요한 물품", "body": "보조배터리도 있었으면 좋겠어요"})
        self.assertEqual(code, 200)
        self.assertIn("건의가 전달됐어요", text)
        self.assertEqual(self.post_suggest({"k": "abcd1234", "category": "기타 건의", "body": "연달아 보내기"})[0], 429)
        rows = core.suggestions(self.conn)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["category"], rows[0]["status"]), ("필요한 물품", "새 건의"))
        self.assertEqual(set(rows[0]), {"id", "received", "category", "body", "status", "memo"})   # 학번·IP 칸 없음
        core.set_suggestion(self.conn, rows[0]["id"], core.S_DONE, "다음 학기 구매")
        self.assertEqual(core.suggestions(self.conn, core.S_DONE)[0]["memo"], "다음 학기 구매")
        core.delete_suggestion(self.conn, rows[0]["id"])
        self.assertEqual(core.suggestions(self.conn), [])

    def test_suggest_qr_is_not_return_proof(self):
        poster = os.path.join(self.tmp, "s.png")
        marker.save_poster(poster, "http://1.2.3.4:8000/suggest?k=abcd1234", "LOOP 익명 건의함", marker.SUGGEST_LINES)
        self.assertFalse(marker.find_token(poster, "abcd1234"))

    def test_old_photo(self):
        p = os.path.join(self.tmp, "old.jpg")
        exif = Image.Exif()
        exif[306] = "2026:11:30 10:00:00"
        Image.new("RGB", (50, 50), (220, 30, 30)).save(p, exif=exif)
        self.assertEqual(marker.taken_at(p), dt.datetime(2026, 11, 30, 10, 0))
        core.set_settings(self.conn, {"web_token": ""})
        probs = inbox.place_problems(self.conn, p, NOW)
        self.assertEqual(len(probs), 1)
        self.assertIn("시간 초과", probs[0])


if __name__ == "__main__":
    unittest.main()
