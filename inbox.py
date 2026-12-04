"""반납 폴더 처리: 학생이 올린 반납 사진을 자동으로 처리한다.

학생은 반납 장소에 물건을 두고 사진을 찍어 공유 폴더(반납 폴더)에 올린다.
파일 이름 어딘가에 학번 8자리가 있으면 된다.
  예) 20221102.jpg, 20221102_우산.jpg, 사진 - 20221102.png
  (OneDrive '파일 요청' 링크로 올리면 이름 칸에 학번을 적게 하면 파일 이름에 붙는다)

처리 결과
  자동 반납   : 그 학생의 대여 물품과 사진이 같고 확신도가 기준 이상
  확인 대기   : 학번이 없음 / 대여 중인 물품이 없음 / 다른 물건으로 보임 / 확신도 낮음
처리한 사진은 photos 폴더로 옮겨 다시 처리되지 않게 한다.
"""
import datetime as dt
import os
import re
import shutil

import marker
import rental_core as core
from photo_ai import is_image

SID_IN_NAME = re.compile(r"(?<!\d)(\d{8})(?!\d)")


def find_sid(filename):
    m = SID_IN_NAME.search(os.path.basename(filename))
    return m.group(1) if m else None


def new_photos(inbox_dir):
    if not inbox_dir or not os.path.isdir(inbox_dir):
        return []
    files = [os.path.join(inbox_dir, f) for f in os.listdir(inbox_dir)
             if is_image(f) and not f.startswith(("~", "."))]
    return sorted(files, key=os.path.getmtime)


def store_photo(src, photo_dir, sid, label, now=None):
    """photos/날짜_학번_물품.jpg 로 옮긴다 (같은 이름이 있으면 번호를 붙인다)"""
    os.makedirs(photo_dir, exist_ok=True)
    stamp = (now or dt.datetime.now()).strftime("%Y%m%d-%H%M%S")
    ext = os.path.splitext(src)[1].lower()
    base = f"{stamp}_{sid or '학번없음'}_{label}"
    dst = os.path.join(photo_dir, base + ext)
    n = 1
    while os.path.exists(dst):
        n += 1
        dst = os.path.join(photo_dir, f"{base}_{n}{ext}")
    shutil.move(src, dst)
    return dst


def place_problems(conn, path, now=None):
    """반납함 앞에서 방금 찍은 사진인지 확인 → 문제 목록 (없으면 [])"""
    problems = []
    token = core.get_setting(conn, "web_token")
    if token and core.get_setting(conn, "require_marker") == "1":
        found = marker.find_token(path, token)
        if found is False:
            problems.append("사진에 반납함 QR이 없음")
        elif found is None:
            problems.append("반납함 QR을 확인할 수 없음(OpenCV 없음)")
    hours = float(core.get_setting(conn, "max_photo_hours") or 0)
    taken = marker.taken_at(path)
    if hours > 0 and taken and (now or dt.datetime.now()) - taken > dt.timedelta(hours=hours):
        problems.append(f"{taken:%m-%d %H:%M}에 찍은 사진 ({hours:g}시간 초과)")
    return problems


def process_one(conn, ai, path, today=None, now=None):
    """사진 한 장 처리 → (결과, 설명)  결과: 'auto' | 'request'"""
    photo_dir = core.get_setting(conn, "photo_dir")
    threshold = float(core.get_setting(conn, "threshold"))
    types = {t["name"]: t["prompt_en"] for t in core.item_types(conn)}
    sid = find_sid(path)

    if not sid:
        dst = store_photo(path, photo_dir, None, "확인필요", now)
        core.add_request(conn, dst, reason="파일 이름에 학번이 없음")
        return "request", f"{os.path.basename(path)}: 파일 이름에 학번이 없어 확인 대기로 보냄"

    rentals = [r for r in core.active_rentals(conn, sid) if r["status"] == core.R_ACTIVE]
    if not rentals:
        dst = store_photo(path, photo_dir, sid, "확인필요", now)
        core.add_request(conn, dst, sid=sid, reason="대여 중인 물품이 없음")
        return "request", f"{sid}: 대여 중인 물품이 없어 확인 대기로 보냄"

    # 그 학생이 빌린 물품 중 사진과 가장 잘 맞는 기록을 고른다
    best = None
    for r in rentals:
        v = ai.verify(path, r["item_type"], types, threshold)
        score = (v["verdict"] == "match", v["verdict"] != "mismatch", v["prob"])
        if best is None or score > best[0]:
            best = (score, r, v)
    _, r, v = best
    problems = place_problems(conn, path, now)
    if v["verdict"] == "match" and not problems:
        dst = store_photo(path, photo_dir, sid, r["item_type"], now)
        core.return_rental(conn, r["id"], today, photo=dst, prob=v["prob"], method="사진 자동")
        return "auto", f"{r['item_id']} ← {r['name']}({sid}) 자동 반납 (확신도 {v['prob'] * 100:.0f}%)"

    if v["verdict"] == "mismatch":
        problems.insert(0, f"{r['item_type']} 을(를) 빌렸는데 사진은 '{v['pred']}'(으)로 보임")
    elif v["verdict"] == "low":
        problems.insert(0, f"확신도 낮음 ({v['prob'] * 100:.0f}% < 기준 {threshold * 100:.0f}%)")
    reason = ", ".join(problems)
    dst = store_photo(path, photo_dir, sid, "확인필요", now)
    core.add_request(conn, dst, sid=sid, pred=v["pred"], prob=v["prob"], rental_id=r["id"], reason=reason)
    return "request", f"{sid}: {reason} → 확인 대기"


def process_inbox(conn, ai, today=None):
    """반납 폴더의 새 사진을 모두 처리 → [(결과, 설명) …]"""
    out = []
    for path in new_photos(core.get_setting(conn, "inbox_dir")):
        try:
            out.append(process_one(conn, ai, path, today))
        except Exception as e:  # 깨진 사진 등: 오류 폴더로 옮겨 다시 처리하지 않게 한다
            try:
                err_dir = os.path.join(os.path.dirname(path), "처리오류")
                os.makedirs(err_dir, exist_ok=True)
                shutil.move(path, os.path.join(err_dir, os.path.basename(path)))
            except OSError:
                pass
            out.append(("error", f"{os.path.basename(path)}: {e}"))
    return out
