"""기능 테스트 (GUI 없이). 실행: python -m unittest discover tests
CLIP 대신 tests/fake_clip.py 의 가짜 모델을 쓴다."""
import datetime as dt
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import inbox
import members
import rental_core as core
from fake_clip import FakeBackend, make_photo
from photo_ai import PhotoAI, report_text

D0 = dt.date(2026, 11, 19)
RED, BLUE, GREEN, GRAY = (220, 30, 30), (30, 30, 220), (30, 200, 30), (128, 128, 128)
HERE = os.path.dirname(os.path.abspath(__file__))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.conn = core.connect(os.path.join(self.tmp, "t.db"))
        core.add_item_type(self.conn, "우산", 3, "an umbrella")
        core.add_item_type(self.conn, "보조배터리", 2, "a portable power bank")
        core.set_settings(self.conn, {"photo_dir": os.path.join(self.tmp, "photos"),
                                      "inbox_dir": os.path.join(self.tmp, "inbox")})
        self.mfile = os.path.join(HERE, "..", "members_sample.xlsx")
        self.check = lambda sid, name: members.check(self.mfile, sid, name)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp)


class TestRental(Base):
    def test_items_created(self):
        ids = [i["item_id"] for i in core.list_items(self.conn)]
        self.assertEqual(ids, ["보조배터리-01", "보조배터리-02", "우산-01", "우산-02", "우산-03"])
        more = core.add_item_type(self.conn, "우산", 2)
        self.assertEqual(more, ["우산-04", "우산-05"])
        t = {x["name"]: x for x in core.item_types(self.conn)}
        self.assertEqual((t["우산"]["total"], t["우산"]["available"], t["우산"]["prompt_en"]), (5, 5, "an umbrella"))

    def test_rent_and_return(self):
        r = core.rent(self.conn, "우산", "홍길동", "20221102", today=D0, member_check=self.check)
        self.assertEqual((r["item_id"], r["due_date"]), ("우산-01", "2026-11-22"))
        r2 = core.rent(self.conn, "우산", "김철수", "20231001", days=1, today=D0, member_check=self.check)
        self.assertEqual(r2["item_id"], "우산-02")
        done = core.return_rental(self.conn, r["id"], today=dt.date(2026, 11, 24))
        self.assertEqual((done["late_days"], done["status"]), (2, "반납"))
        self.assertEqual(core.item_types(self.conn)[1]["available"], 2)
        with self.assertRaises(core.RentalError):
            core.return_rental(self.conn, r["id"])

    def test_rules(self):
        cases = [
            (dict(name="박민수", sid="20999999"), "명단에 없어"),
            (dict(name="김영수", sid="20221102"), "명단상 이름은 '홍길동'"),
            (dict(name="홍길동", sid="2022"), "숫자 8자리"),
            (dict(name="", sid="20221102"), "이름을"),
        ]
        for kw, msg in cases:
            with self.assertRaisesRegex(core.RentalError, msg):
                core.rent(self.conn, "우산", today=D0, member_check=self.check, **kw)
        core.set_settings(self.conn, {"require_member": "0"})
        core.rent(self.conn, "우산", "박민수", "20999999", today=D0, member_check=self.check)

    def test_stock_and_overdue_block(self):
        core.rent(self.conn, "보조배터리", "홍길동", "20221102", days=1, today=D0, member_check=self.check)
        core.rent(self.conn, "보조배터리", "김철수", "20231001", today=D0, member_check=self.check)
        with self.assertRaisesRegex(core.RentalError, "재고가 없습니다"):
            core.rent(self.conn, "보조배터리", "이영희", "20240315", today=D0, member_check=self.check)
        later = D0 + dt.timedelta(days=3)
        self.assertEqual(len(core.overdue(self.conn, later)), 1)
        with self.assertRaisesRegex(core.RentalError, "연체 중"):
            core.rent(self.conn, "우산", "홍길동", "20221102", today=later, member_check=self.check)
        self.assertEqual(core.due_state("2026-11-18", D0), "overdue")
        self.assertEqual(core.due_state("2026-11-20", D0), "soon")
        self.assertEqual(core.due_state("2026-11-25", D0), "")

    def test_item_status_delete_history_stats_export(self):
        core.set_item_status(self.conn, "우산-01", core.CHECK, "살 부러짐")
        r = core.rent(self.conn, "우산", "홍길동", "20221102", today=D0, member_check=self.check)
        self.assertEqual(r["item_id"], "우산-02")       # 점검 필요인 01은 건너뜀
        with self.assertRaises(core.RentalError):
            core.delete_item(self.conn, "우산-02")
        core.delete_item(self.conn, "우산-03")
        core.return_rental(self.conn, r["id"], today=D0 + dt.timedelta(days=5))
        self.assertEqual(len(core.history(self.conn, "홍길동")), 1)
        self.assertEqual(len(core.history(self.conn, "", "반납")), 1)
        s = core.stats(self.conn)
        self.assertEqual((s["total"], s["late"], s["by_type"]["우산"]), (1, 1, 1))
        n = core.export_csv(self.conn, os.path.join(self.tmp, "out.csv"))
        self.assertEqual(n, 1)
        with open(os.path.join(self.tmp, "out.csv"), encoding="utf-8-sig") as f:
            self.assertTrue(f.readline().startswith("번호,물품,이름,학번"))


class TestPhoto(Base):
    def setUp(self):
        super().setUp()
        self.ai = PhotoAI(FakeBackend, model_dir=os.path.join(self.tmp, "model"))
        self.types = {"우산": "an umbrella", "보조배터리": "a portable power bank"}

    def photo(self, name, rgb, seed=0, folder=None):
        folder = folder or self.tmp
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        make_photo(p, rgb, seed=seed)
        return p

    def test_zero_shot_verify(self):
        u = self.photo("u.png", RED)
        b = self.photo("b.png", BLUE)
        self.assertEqual(self.ai.verify(u, "우산", self.types, 0.5)["verdict"], "match")
        v = self.ai.verify(b, "우산", self.types, 0.5)
        self.assertEqual((v["verdict"], v["pred"], v["mode"]), ("mismatch", "보조배터리", "zero-shot"))

    def test_grouped_types(self):
        types = {"충전기-C타입": "a phone charging cable", "충전기-8핀": "a phone charging cable", **self.types}
        g = self.photo("g.png", GREEN)
        v = self.ai.verify(g, "충전기-8핀", types, 0.3)
        self.assertEqual((v["pred"], v["verdict"]), ("충전기-C타입/충전기-8핀", "match"))

    def test_train_and_report(self):
        ds = os.path.join(self.tmp, "dataset")
        for label, rgb in [("우산", RED), ("보조배터리", BLUE), ("기타", GRAY)]:
            for i in range(10):
                self.photo(f"{i}.png", rgb, seed=i, folder=os.path.join(ds, label))
        rep = self.ai.train(ds, self.types, test_ratio=0.3)
        self.assertEqual((rep["n_train"], rep["n_test"]), (21, 9))
        self.assertGreaterEqual(rep["few_shot"]["accuracy"], 0.9)
        self.assertEqual(sum(map(sum, rep["few_shot"]["confusion"])), 9)
        self.assertEqual(self.ai.mode_for("우산"), "few-shot")
        text = report_text(rep)
        self.assertIn("혼동 행렬", text)
        # 다시 불러와도 학습 결과가 남아 있어야 한다
        ai2 = PhotoAI(FakeBackend, model_dir=os.path.join(self.tmp, "model"))
        self.assertEqual(ai2.mode_for("우산"), "few-shot")
        self.assertEqual(ai2.verify(self.photo("x.png", RED, 99), "우산", self.types, 0.5)["verdict"], "match")

    def test_inbox(self):
        r1 = core.rent(self.conn, "우산", "홍길동", "20221102", today=D0, member_check=self.check)
        core.rent(self.conn, "보조배터리", "김철수", "20231001", today=D0, member_check=self.check)
        core.rent(self.conn, "우산", "이영희", "20240315", today=D0, member_check=self.check)
        box = core.get_setting(self.conn, "inbox_dir")
        self.photo("20221102_우산.png", RED, folder=box)               # 맞는 사진 → 자동 반납
        self.photo("사진 - 20231001.png", RED, folder=box)            # 배터리 빌렸는데 우산 사진 → 대기
        self.photo("반납.png", BLUE, folder=box)                       # 학번 없음 → 대기
        self.photo("20999999.png", BLUE, folder=box)                  # 빌린 게 없음 → 대기
        with open(os.path.join(box, "20240315_broken.jpg"), "w") as f:  # 깨진 파일 → 오류 폴더
            f.write("x")
        out = inbox.process_inbox(self.conn, self.ai, today=D0)
        kinds = sorted(k for k, _ in out)
        self.assertEqual(kinds, ["auto", "error", "request", "request", "request"])
        self.assertEqual(core.get_rental(self.conn, r1["id"])["method"], "사진 자동")
        self.assertEqual(inbox.new_photos(box), [])                    # 모두 처리되어 폴더가 비었다
        self.assertTrue(os.listdir(os.path.join(box, "처리오류")))
        reqs = core.requests(self.conn)
        self.assertEqual(len(reqs), 3)
        mism = next(q for q in reqs if q["sid"] == "20231001")
        self.assertIn("보조배터리 을(를) 빌렸는데", mism["reason"])
        self.assertEqual(core.get_rental(self.conn, mism["rental_id"])["status"], "반납 확인 대기")
        core.resolve_request(self.conn, mism["id"], approve=True, today=D0)
        self.assertEqual(core.get_rental(self.conn, mism["rental_id"])["status"], "반납")
        no_sid = next(q for q in reqs if q["sid"] is None)
        with self.assertRaises(core.RentalError):
            core.resolve_request(self.conn, no_sid["id"], approve=True)
        core.resolve_request(self.conn, no_sid["id"], approve=False)
        self.assertEqual(len(core.requests(self.conn)), 1)
        self.assertEqual(inbox.find_sid("IMG_2026_20221102.jpg"), "20221102")
        self.assertIsNone(inbox.find_sid("IMG_202611191530.jpg"))


if __name__ == "__main__":
    unittest.main()


class TestColor(unittest.TestCase):
    """평균 색이 같아 (가짜) CLIP 으로는 구분이 안 되지만, 색 분포는 다른 두 물품"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    @staticmethod
    def checker(path, seed):          # 검정·흰색 반반 → 평균은 회색
        import numpy as np
        from PIL import Image
        rng = np.random.default_rng(seed)
        a = np.zeros((32, 32, 3), "uint8")
        a[:, :16] = 255
        a = np.clip(a.astype(int) + rng.integers(-10, 10, a.shape), 0, 255).astype("uint8")
        Image.fromarray(a).save(path)

    def test_color_selected_when_better(self):
        ds = os.path.join(self.tmp, "dataset")
        for i in range(10):
            os.makedirs(os.path.join(ds, "검흰"), exist_ok=True)
            os.makedirs(os.path.join(ds, "회색"), exist_ok=True)
            self.checker(os.path.join(ds, "검흰", f"{i}.png"), i)
            make_photo(os.path.join(ds, "회색", f"{i}.png"), (128, 128, 128), noise=5, seed=i)
        ai = PhotoAI(FakeBackend, model_dir=os.path.join(self.tmp, "model"))
        rep = ai.train(ds, {}, test_ratio=0.3)
        self.assertGreater(rep["few_shot_color"]["accuracy"], rep["few_shot_clip"]["accuracy"])
        self.assertEqual(rep["features"], "clip+color")
        self.assertIn("CLIP + 색", report_text(rep))
        # 저장된 분류기로 새 사진 판정 (색 정보를 붙여 판정해야 함)
        ai2 = PhotoAI(FakeBackend, model_dir=os.path.join(self.tmp, "model"))
        p = os.path.join(self.tmp, "new.png")
        self.checker(p, 99)
        self.assertEqual(ai2.predict(p, {})["ranked"][0][0], "검흰")
