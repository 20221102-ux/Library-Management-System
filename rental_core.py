"""대여 장부 기능 (화면과 분리된 부분)

원본 library_management.py 는 GUI 함수 안에서 SQL을 바로 실행했다.
대여 관리에서는 규칙(납부자·연체·재고 확인, 반납일 계산)이 많아져서
DB 작업을 이 파일로 분리했다. GUI는 이 함수들을 부르기만 한다.

테이블
  item_types       물품 종류 (우산, 보조배터리 …) + 사진 판정용 영어 설명
  items            물품 한 개 한 개 (우산-01, 우산-02 …)  ← 원본 Library 테이블을 바꾼 것
  rentals          대여 기록 (누가, 언제, 반납예정일, 반납일, 연체일, 사진)
  return_requests  반납 확인 대기 (사진 판정이 애매해 관리자가 확인할 반납)
  settings         설정 (명단 파일, 대여 기간, 판정 기준 …)
  audit            변경 기록 (언제 무엇을 했는지)
"""
import csv
import datetime as dt
import re
import sqlite3

# 물품 상태 (원본: 'Available' / 'Issued')
AVAILABLE, RENTED, CHECK = "대여 가능", "대여 중", "점검 필요"
# 대여 기록 상태
R_ACTIVE, R_RETURNED, R_PENDING = "대여 중", "반납", "반납 확인 대기"
# 반납 확인 요청 상태
Q_WAIT, Q_OK, Q_REJECT = "대기", "승인", "거절"

DEFAULT_SETTINGS = {
    "members_file": "",        # 자치회비 납부자 명단 (엑셀 .xlsx 또는 .csv)
    "require_member": "1",     # 1 = 명단에 있는 학생만 대여
    "rental_days": "3",        # 기본 대여 기간(일)
    "threshold": "0.7",        # 사진 자동 반납 기준 확신도
    "inbox_dir": "",           # 학생이 반납 사진을 올리는 폴더
    "photo_dir": "photos",     # 반납 사진 보관 폴더
    "dataset_dir": "dataset",  # 물품 사진 학습 폴더 (dataset/우산/*.jpg …)
    "web_port": "8000",        # 반납 웹페이지 포트
    "web_on": "0",             # 1 = 프로그램을 켤 때 반납 웹페이지도 켜기
    "web_token": "",           # 반납함 QR 의 비밀값 (웹페이지를 처음 켤 때 만듦)
    "require_marker": "1",     # 1 = 사진에 반납함 QR 이 있어야 자동 반납 (토큰이 있을 때만)
    "max_photo_hours": "3",    # 촬영 후 이 시간이 지난 사진은 확인 대기 (0 = 확인 안 함)
}

SID_RE = re.compile(r"^\d{8}$")


class RentalError(Exception):
    """대여·반납 규칙 위반. 메시지는 그대로 화면에 보여준다."""


def connect(path="rental.db"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS item_types (
            name TEXT PRIMARY KEY, prompt_en TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS items (
            item_id TEXT PRIMARY KEY NOT NULL, item_type TEXT NOT NULL,
            note TEXT DEFAULT '', status TEXT NOT NULL DEFAULT '대여 가능',
            sid TEXT DEFAULT '',
            FOREIGN KEY (item_type) REFERENCES item_types(name));
        CREATE TABLE IF NOT EXISTS rentals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id TEXT NOT NULL, item_type TEXT NOT NULL,
            name TEXT NOT NULL, sid TEXT NOT NULL,
            rent_date TEXT NOT NULL, due_date TEXT NOT NULL,
            return_date TEXT, late_days INTEGER,
            photo TEXT, match_prob REAL, method TEXT,
            status TEXT NOT NULL DEFAULT '대여 중');
        CREATE TABLE IF NOT EXISTS return_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, received TEXT NOT NULL,
            sid TEXT, photo TEXT NOT NULL, pred TEXT, prob REAL,
            rental_id INTEGER, reason TEXT, status TEXT NOT NULL DEFAULT '대기');
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS audit (ts TEXT, action TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, received TEXT NOT NULL,
            category TEXT NOT NULL, body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '새 건의', memo TEXT DEFAULT '');
    """)
    return conn


def today_str(today=None):
    return (today or dt.date.today()).isoformat()


def _log(conn, action, detail):
    conn.execute("INSERT INTO audit VALUES (?, ?, ?)",
                 (dt.datetime.now().isoformat(timespec="seconds"), action, detail))


# ---------------- 설정 ----------------
def get_setting(conn, key):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else DEFAULT_SETTINGS.get(key, "")


def set_settings(conn, values):
    for k, v in values.items():
        conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (k, str(v)))
    conn.commit()


# ---------------- 물품 ----------------
def add_item_type(conn, name, count, prompt_en=""):
    """물품 종류를 등록하고 개수만큼 물품 번호를 만든다 (우산-01 …).
    이미 있는 종류면 개수만큼 더 만든다. 반환: 새로 만든 물품 번호 목록"""
    name = name.strip()
    if not name or " " in name:
        raise RentalError("물품 종류 이름을 띄어쓰기 없이 입력하세요 (예: 우산, 충전기-C타입)")
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise RentalError("개수는 숫자로 입력하세요")
    if not 1 <= count <= 200:
        raise RentalError("개수는 1~200 사이로 입력하세요")
    conn.execute("INSERT OR IGNORE INTO item_types (name, prompt_en) VALUES (?, ?)", (name, prompt_en.strip()))
    if prompt_en.strip():
        conn.execute("UPDATE item_types SET prompt_en=? WHERE name=?", (prompt_en.strip(), name))
    existing = [r["item_id"] for r in conn.execute("SELECT item_id FROM items WHERE item_type=?", (name,))]
    nums = [int(m.group(1)) for i in existing if (m := re.search(r"-(\d+)$", i))]
    start = max(nums, default=0) + 1
    new_ids = [f"{name}-{n:02d}" for n in range(start, start + count)]
    conn.executemany("INSERT INTO items (item_id, item_type) VALUES (?, ?)", [(i, name) for i in new_ids])
    _log(conn, "물품 추가", f"{name} {count}개 ({new_ids[0]}~{new_ids[-1]})")
    conn.commit()
    return new_ids


def set_prompt(conn, name, prompt_en):
    """이미 등록한 물품 종류의 영어 설명(사진 판정 문구) 바꾸기"""
    if not conn.execute("SELECT 1 FROM item_types WHERE name=?", (name.strip(),)).fetchone():
        raise RentalError(f"'{name}' 은(는) 등록된 물품 종류가 아닙니다")
    if not prompt_en.strip():
        raise RentalError("영어 설명을 입력하세요 (예: a black folded umbrella)")
    conn.execute("UPDATE item_types SET prompt_en=? WHERE name=?", (prompt_en.strip(), name.strip()))
    _log(conn, "설명 변경", f"{name} → {prompt_en.strip()}")
    conn.commit()


def item_types(conn):
    """→ [{'name', 'prompt_en', 'total', 'rented', 'available'}]"""
    return [dict(r) for r in conn.execute("""
        SELECT t.name, t.prompt_en,
               COUNT(i.item_id) AS total,
               COALESCE(SUM(i.status = '대여 중'), 0) AS rented,
               COALESCE(SUM(i.status = '대여 가능'), 0) AS available
        FROM item_types t LEFT JOIN items i ON i.item_type = t.name
        GROUP BY t.name ORDER BY t.name""")]


def list_items(conn):
    """물품 현황: 물품마다 현재 대여 기록(있으면)을 붙여 돌려준다."""
    return [dict(r) for r in conn.execute("""
        SELECT i.item_id, i.item_type, i.status, i.note,
               r.id AS rental_id, r.name, r.sid, r.rent_date, r.due_date
        FROM items i
        LEFT JOIN rentals r ON r.item_id = i.item_id AND r.status IN ('대여 중', '반납 확인 대기')
        ORDER BY i.item_type, i.item_id""")]


def set_item_status(conn, item_id, status, note=None):
    row = conn.execute("SELECT status FROM items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        raise RentalError(f"{item_id} 물품이 없습니다")
    if row["status"] == RENTED:
        raise RentalError(f"{item_id} 은(는) 대여 중이라 상태를 바꿀 수 없습니다. 먼저 반납 처리하세요")
    conn.execute("UPDATE items SET status=?, note=COALESCE(?, note) WHERE item_id=?", (status, note, item_id))
    _log(conn, "상태 변경", f"{item_id} → {status}")
    conn.commit()


def delete_item(conn, item_id):
    row = conn.execute("SELECT status, item_type FROM items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        raise RentalError(f"{item_id} 물품이 없습니다")
    if row["status"] == RENTED:
        raise RentalError(f"{item_id} 은(는) 대여 중이라 삭제할 수 없습니다")
    conn.execute("DELETE FROM items WHERE item_id=?", (item_id,))
    left = conn.execute("SELECT COUNT(*) FROM items WHERE item_type=?", (row["item_type"],)).fetchone()[0]
    used = conn.execute("SELECT COUNT(*) FROM rentals WHERE item_type=?", (row["item_type"],)).fetchone()[0]
    if left == 0 and used == 0:
        conn.execute("DELETE FROM item_types WHERE name=?", (row["item_type"],))
    _log(conn, "물품 삭제", item_id)
    conn.commit()


# ---------------- 대여 ----------------
def overdue_of(conn, sid, today=None):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM rentals WHERE sid=? AND status='대여 중' AND due_date < ?",
        (sid, today_str(today)))]


def rent(conn, item_type, name, sid, days=None, today=None, item_id=None, member_check=None):
    """물품을 빌려준다. item_id 를 주면 그 물품, 없으면 그 종류의 대여 가능한 첫 물품.
    member_check(sid, name) → (code, 명단상 이름)  code: 0 납부자, 2 없음, 3 이름 다름
    반환: 대여 기록 dict"""
    name, sid = name.strip(), sid.strip()
    if not name:
        raise RentalError("이름을 입력하세요")
    if not SID_RE.match(sid):
        raise RentalError(f"학번은 숫자 8자리입니다 (입력: '{sid}')")
    days = int(days or get_setting(conn, "rental_days"))
    if not 1 <= days <= 30:
        raise RentalError("대여 기간은 1~30일입니다")

    if member_check and get_setting(conn, "require_member") == "1":
        code, listed = member_check(sid, name)
        if code == 2:
            raise RentalError(f"{name}({sid}) 학생은 자치회비 납부자 명단에 없어 대여할 수 없습니다")
        if code == 3:
            raise RentalError(f"학번 {sid} 의 명단상 이름은 '{listed}' 입니다. 이름을 확인하세요")
        if code != 0:
            raise RentalError("납부자 명단을 읽지 못했습니다. 설정에서 명단 파일을 확인하세요")

    late = overdue_of(conn, sid, today)
    if late:
        r = late[0]
        raise RentalError(f"{name}({sid}) 학생은 연체 중인 물품이 있어 대여할 수 없습니다 "
                          f"({r['item_id']}, 반납예정일 {r['due_date']})")

    if item_id:
        row = conn.execute("SELECT * FROM items WHERE item_id=?", (item_id,)).fetchone()
        if not row:
            raise RentalError(f"{item_id} 물품이 없습니다")
        if row["status"] != AVAILABLE:
            raise RentalError(f"{item_id} 은(는) 지금 '{row['status']}' 상태라 빌려줄 수 없습니다")
        item_type = row["item_type"]
    else:
        row = conn.execute("SELECT * FROM items WHERE item_type=? AND status=? ORDER BY item_id LIMIT 1",
                           (item_type, AVAILABLE)).fetchone()
        if not row:
            raise RentalError(f"{item_type} 재고가 없습니다 (모두 대여 중 또는 점검 필요)")
        item_id = row["item_id"]

    t = today or dt.date.today()
    due = t + dt.timedelta(days=days)
    cur = conn.execute(
        "INSERT INTO rentals (item_id, item_type, name, sid, rent_date, due_date) VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, item_type, name, sid, t.isoformat(), due.isoformat()))
    conn.execute("UPDATE items SET status=?, sid=? WHERE item_id=?", (RENTED, sid, item_id))
    _log(conn, "대여", f"{item_id} → {name}({sid}), 반납예정 {due}")
    conn.commit()
    return get_rental(conn, cur.lastrowid)


def get_rental(conn, rental_id):
    row = conn.execute("SELECT * FROM rentals WHERE id=?", (rental_id,)).fetchone()
    return dict(row) if row else None


def active_rentals(conn, sid=None):
    q = "SELECT * FROM rentals WHERE status IN ('대여 중', '반납 확인 대기')"
    args = ()
    if sid:
        q += " AND sid=?"
        args = (sid,)
    return [dict(r) for r in conn.execute(q + " ORDER BY due_date", args)]


def return_rental(conn, rental_id, today=None, photo=None, prob=None, method="관리자 확인"):
    """반납 처리: 반납일·연체일 기록, 물품을 다시 대여 가능으로. 반환: 갱신된 기록"""
    r = get_rental(conn, rental_id)
    if not r:
        raise RentalError(f"대여 기록 {rental_id} 이(가) 없습니다")
    if r["status"] == R_RETURNED:
        raise RentalError(f"이미 반납된 기록입니다 ({r['item_id']}, {r['return_date']})")
    t = today or dt.date.today()
    late = max(0, (t - dt.date.fromisoformat(r["due_date"])).days)
    conn.execute("""UPDATE rentals SET status=?, return_date=?, late_days=?,
                    photo=COALESCE(?, photo), match_prob=COALESCE(?, match_prob), method=? WHERE id=?""",
                 (R_RETURNED, t.isoformat(), late, photo, prob, method, rental_id))
    conn.execute("UPDATE items SET status=?, sid='' WHERE item_id=? AND status=?",
                 (AVAILABLE, r["item_id"], RENTED))
    _log(conn, "반납", f"{r['item_id']} ← {r['name']}({r['sid']}), 연체 {late}일, {method}")
    conn.commit()
    return get_rental(conn, rental_id)


def overdue(conn, today=None):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM rentals WHERE status IN ('대여 중', '반납 확인 대기') AND due_date < ? ORDER BY due_date",
        (today_str(today),))]


def history(conn, keyword="", only=""):
    """대여 기록 검색. keyword: 학번·이름·물품 일부, only: '' | '대여 중' | '연체' | '반납'"""
    q, args = "SELECT * FROM rentals WHERE 1=1", []
    if keyword.strip():
        k = f"%{keyword.strip()}%"
        q += " AND (sid LIKE ? OR name LIKE ? OR item_id LIKE ?)"
        args += [k, k, k]
    if only == "대여 중":
        q += " AND status IN ('대여 중', '반납 확인 대기')"
    elif only == "연체":
        q += " AND status IN ('대여 중', '반납 확인 대기') AND due_date < ?"
        args.append(today_str())
    elif only == "반납":
        q += " AND status = '반납'"
    return [dict(r) for r in conn.execute(q + " ORDER BY id DESC", args)]


def due_state(due_date, today=None):
    """'overdue' | 'soon'(오늘·내일) | ''"""
    if not due_date:
        return ""
    t = today or dt.date.today()
    d = dt.date.fromisoformat(due_date)
    if d < t:
        return "overdue"
    if d <= t + dt.timedelta(days=1):
        return "soon"
    return ""


# ---------------- 반납 확인 대기 ----------------
def add_request(conn, photo, sid=None, pred=None, prob=None, rental_id=None, reason="", received=None):
    cur = conn.execute(
        "INSERT INTO return_requests (received, sid, photo, pred, prob, rental_id, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (received or dt.datetime.now().isoformat(timespec="seconds"), sid, photo, pred, prob, rental_id, reason))
    if rental_id:
        conn.execute("UPDATE rentals SET status=? WHERE id=? AND status=?", (R_PENDING, rental_id, R_ACTIVE))
    _log(conn, "반납 확인 요청", f"{sid} {photo} ({reason})")
    conn.commit()
    return cur.lastrowid


def requests(conn, status=Q_WAIT):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM return_requests WHERE status=? ORDER BY id", (status,))]


def resolve_request(conn, req_id, approve, rental_id=None, today=None):
    """관리자 판단. approve=True 면 반납 처리(rental_id 로 다른 기록을 지정할 수도 있다)."""
    q = conn.execute("SELECT * FROM return_requests WHERE id=?", (req_id,)).fetchone()
    if not q:
        raise RentalError("요청이 없습니다")
    if q["status"] != Q_WAIT:
        raise RentalError("이미 처리된 요청입니다")
    rid = rental_id or q["rental_id"]
    if approve:
        if not rid:
            raise RentalError("어느 대여 기록의 반납인지 선택하세요")
        return_rental(conn, rid, today, photo=q["photo"], prob=q["prob"], method="사진 확인(관리자 승인)")
        conn.execute("UPDATE return_requests SET status=?, rental_id=? WHERE id=?", (Q_OK, rid, req_id))
    else:
        conn.execute("UPDATE return_requests SET status=? WHERE id=?", (Q_REJECT, req_id))
        if rid:
            conn.execute("UPDATE rentals SET status=? WHERE id=? AND status=?", (R_ACTIVE, rid, R_PENDING))
    _log(conn, "반납 확인", f"요청 {req_id} {'승인' if approve else '거절'}")
    conn.commit()


# ---------------- 익명 건의함 ----------------
SUGGEST_CATEGORIES = ["필요한 물품", "물품 고장·분실", "기타 건의"]
S_NEW, S_SEEN, S_DONE = "새 건의", "확인함", "반영함"


def add_suggestion(conn, category, body, received=None):
    """학생이 휴대폰으로 보낸 익명 건의 저장 (학번·이름·접속 주소는 저장하지 않음)"""
    body = (body or "").strip()
    if category not in SUGGEST_CATEGORIES:
        raise RentalError("분류를 골라 주세요")
    if len(body) < 2:
        raise RentalError("내용을 두 글자 이상 써 주세요")
    if len(body) > 500:
        raise RentalError("내용은 500자까지 쓸 수 있어요")
    cur = conn.execute("INSERT INTO suggestions (received, category, body) VALUES (?, ?, ?)",
                       (received or dt.datetime.now().isoformat(timespec="seconds"), category, body))
    conn.commit()
    return cur.lastrowid


def suggestions(conn, status=""):
    q, args = "SELECT * FROM suggestions", ()
    if status:
        q += " WHERE status=?"
        args = (status,)
    return [dict(r) for r in conn.execute(q + " ORDER BY id DESC", args)]


def set_suggestion(conn, sid, status=None, memo=None):
    if not conn.execute("SELECT 1 FROM suggestions WHERE id=?", (sid,)).fetchone():
        raise RentalError("건의가 없습니다")
    if status:
        conn.execute("UPDATE suggestions SET status=? WHERE id=?", (status, sid))
    if memo is not None:
        conn.execute("UPDATE suggestions SET memo=? WHERE id=?", (memo.strip(), sid))
    _log(conn, "건의 처리", f"{sid}번 → {status or ''} {memo or ''}".strip())
    conn.commit()


def delete_suggestion(conn, sid):
    conn.execute("DELETE FROM suggestions WHERE id=?", (sid,))
    _log(conn, "건의 삭제", f"{sid}번")
    conn.commit()


# ---------------- 통계·내보내기 ----------------
WEEKDAYS = "월화수목금토일"


def stats(conn):
    rows = [dict(r) for r in conn.execute("SELECT * FROM rentals")]
    by_type, by_month, by_wd = {}, {}, {w: 0 for w in WEEKDAYS}
    returned = late = 0
    for r in rows:
        by_type[r["item_type"]] = by_type.get(r["item_type"], 0) + 1
        by_month[r["rent_date"][:7]] = by_month.get(r["rent_date"][:7], 0) + 1
        by_wd[WEEKDAYS[dt.date.fromisoformat(r["rent_date"]).weekday()]] += 1
        if r["status"] == R_RETURNED:
            returned += 1
            late += (r["late_days"] or 0) > 0
    auto = sum(1 for r in rows if r["method"] == "사진 자동")
    return {
        "total": len(rows), "returned": returned, "late": late,
        "late_rate": (late / returned) if returned else 0.0,
        "auto_returns": auto,
        "by_type": dict(sorted(by_type.items(), key=lambda x: -x[1])),
        "by_month": dict(sorted(by_month.items())),
        "by_weekday": by_wd,
    }


def export_csv(conn, path):
    """대여 기록을 엑셀에서 열 수 있는 CSV(UTF-8 BOM)로 저장"""
    cols = [("id", "번호"), ("item_id", "물품"), ("name", "이름"), ("sid", "학번"), ("rent_date", "대여일"),
            ("due_date", "반납예정일"), ("return_date", "반납일"), ("late_days", "연체일"),
            ("method", "반납 방법"), ("match_prob", "사진 확신도"), ("status", "상태")]
    rows = conn.execute("SELECT * FROM rentals ORDER BY id").fetchall()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([c[1] for c in cols])
        for r in rows:
            w.writerow(["" if r[c[0]] is None else r[c[0]] for c in cols])
    return len(rows)


def audit_log(conn, limit=200):
    return [dict(r) for r in conn.execute("SELECT * FROM audit ORDER BY rowid DESC LIMIT ?", (limit,))]
