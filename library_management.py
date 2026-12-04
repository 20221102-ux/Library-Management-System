# 학생회 복지물품 대여 관리 (LOOP)
# 원본: Viiddzzz/Library-Management-System (도서 대출 관리, MIT)
#   - 원본 화면 구성(왼쪽 입력, 오른쪽 위 버튼, 오른쪽 아래 표)과 함수 이름을 살려 대여 관리로 고쳤다.
#   - 책 → 물품(우산-01 …), 대출자 카드 ID → 학번, Available/Issued → 대여 가능/대여 중
#   - 추가: 납부자 명단 확인, 반납예정일·연체 색상, 대여 기록, 반납 사진 AI 판정,
#           반납 폴더 자동 처리, 반납 확인 대기, 통계, AI 학습·평가, 설정
#   - 원본 버그 수정: 카드 ID 입력 창에서 취소해도 '대출 중'이 되던 문제, 수정 버튼이
#     누를 때마다 겹쳐 생기던 문제, exec() 사용, 입력값 검사 없음, 고정 글꼴

# Importing all necessary modules
import datetime as dt
import os
import queue
import shutil
import sys
import threading

from tkinter import *
import tkinter.ttk as ttk
import tkinter.messagebox as mb
import tkinter.filedialog as fd

import inbox
import marker
import members
import rental_core as core
import web_return
from photo_ai import PhotoAI, report_text, OTHER

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)                      # 더블클릭으로 실행해도 같은 폴더에 DB·사진이 생기게
DB_PATH = os.path.join(BASE_DIR, "rental.db")

# Connecting to Database  (원본: library.db 의 Library 테이블 → rental.db, rental_core.py 참고)
connector = core.connect(DB_PATH)
ai = PhotoAI(model_dir=os.path.join(BASE_DIR, "model"))
ai_lock = threading.Lock()              # 사진 AI는 한 번에 한 작업만
web = web_return.WebReturnServer(DB_PATH)   # 휴대폰 반납 웹페이지
ai_state = {"status": "불러오는 중", "error": ""}

try:
    from PIL import Image, ImageTk
except ImportError:                     # 사진 미리보기만 안 되고 나머지는 동작
    Image = ImageTk = None


# ======================= 공통 도우미 =======================
ui_queue = queue.Queue()   # 다른 스레드 → 화면 스레드로 넘길 일 (tkinter 는 화면 스레드에서만 만져야 한다)


def run_bg(work, done):
    """오래 걸리는 작업(CLIP)을 따로 돌리고, 끝나면 화면 스레드에서 done(결과, 오류) 호출"""
    def target():
        try:
            res, err = work(), None
        except Exception as e:  # 화면에 그대로 보여준다
            res, err = None, e
        ui_queue.put(lambda: done(res, err))
    threading.Thread(target=target, daemon=True).start()


def pump_ui():
    """0.1초마다 다른 스레드가 맡긴 화면 작업을 처리"""
    while True:
        try:
            job = ui_queue.get_nowait()
        except queue.Empty:
            break
        job()
    root.after(100, pump_ui)


def member_check(sid, name):
    path = core.get_setting(connector, "members_file")
    if not path:
        return 1, ""
    return members.check(path, sid, name)


def types_dict():
    return {t["name"]: t["prompt_en"] for t in core.item_types(connector)}


def thumbnail(path, size=260):
    if not (Image and path and os.path.exists(path)):
        return None
    try:
        with Image.open(path) as im:      # 파일을 바로 닫는다
            img = im.copy()
        img.thumbnail((size, size))
        return ImageTk.PhotoImage(img)
    except OSError:
        return None


def pct(p):
    return "" if p is None else f"{p * 100:.0f}%"


def keep_photo(src, sid, label):
    """반납 사진을 photos 폴더로 복사해 보관 → 저장 경로"""
    photo_dir = core.get_setting(connector, "photo_dir")
    os.makedirs(photo_dir, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(photo_dir, f"{stamp}_{sid}_{label}{os.path.splitext(src)[1].lower()}")
    shutil.copy2(src, dst)
    return dst


def open_file(path):
    if not path or not os.path.exists(path):
        mb.showinfo("사진 없음", "저장된 사진이 없습니다")
        return
    if sys.platform.startswith("win"):
        os.startfile(path)
    else:
        win = Toplevel(root)
        win.title(os.path.basename(path))
        img = thumbnail(path, 600)
        Label(win, image=img).pack()
        win.img = img


# ======================= Functions (물품 현황 탭) =======================
def display_records():
    """물품 표 새로 그리기 (원본 display_records)"""
    global tree
    tree.delete(*tree.get_children())
    for r in core.list_items(connector):
        tag = "check" if r["status"] == core.CHECK else core.due_state(r["due_date"])
        tree.insert("", END, iid=r["item_id"], tags=(tag,),
                    values=(r["item_id"], r["item_type"], r["status"], r["name"] or "",
                            r["sid"] or "", r["rent_date"] or "", r["due_date"] or "", r["note"] or ""))
    stock = "   ".join(f"{t['name']} {t['available']}/{t['total']}" for t in core.item_types(connector))
    late = len(core.overdue(connector))
    wait = len(core.requests(connector))
    summary.set(f"남은 수량  {stock or '(물품을 추가하세요)'}      연체 {late}건      반납 확인 대기 {wait}건")
    item_type_cb["values"] = [t["name"] for t in core.item_types(connector)]
    tabs.tab(2, text=f"반납 확인 대기 ({wait})" if wait else "반납 확인 대기")


def clear_fields():
    """입력 칸 비우기 (원본은 exec() 로 변수를 지웠다 → 직접 지정)"""
    for v in (item_type, item_count, prompt_en, renter_name, renter_sid):
        v.set("")
    item_count.set("1")
    rent_days.set(core.get_setting(connector, "rental_days"))
    try:
        tree.selection_remove(tree.selection())
    except TclError:
        pass


def clear_and_display():
    clear_fields()
    display_records()
    display_history()
    display_requests()


def add_record():
    """물품 종류와 개수 등록 (원본 add_record: 책 한 권 추가)"""
    try:
        name = item_type.get().strip()
        known = types_dict()
        desc = prompt_en.get().strip() or known.get(name, "")
        if not desc and not mb.askyesno(
                "영어 설명 없음", "영어 설명이 없으면 학습 전에는 사진 판정을 할 수 없습니다.\n그래도 추가할까요?"):
            return
        ids = core.add_item_type(connector, name, item_count.get(), desc)
    except core.RentalError as e:
        mb.showerror("추가할 수 없음", str(e))
        return
    clear_and_display()
    mb.showinfo("물품 추가", f"{ids[0]} ~ {ids[-1]} ({len(ids)}개)를 추가했습니다")


def change_prompt():
    """물품 종류의 영어 설명 바꾸기 (색을 넣으면 학습 없이 판정할 때 더 정확해짐)"""
    try:
        core.set_prompt(connector, item_type.get(), prompt_en.get())
    except core.RentalError as e:
        mb.showerror("설명 바꾸기", str(e))
        return
    mb.showinfo("설명 바꾸기", f"{item_type.get()} 의 설명을 '{prompt_en.get().strip()}'(으)로 바꿨습니다")
    clear_and_display()


def show_prompt(event=None):
    """물품 종류를 고르면 지금 설명을 보여줌"""
    prompt_en.set(types_dict().get(item_type.get(), ""))


def view_record(event=None):
    """표에서 고른 물품의 정보를 왼쪽 칸에 채우기 (원본 view_record)"""
    sel = tree.focus()
    if not sel:
        return
    row = tree.item(sel)["values"]
    item_type.set(row[1])
    prompt_en.set(types_dict().get(row[1], ""))
    if row[3]:
        renter_name.set(row[3])
        renter_sid.set(str(row[4]))


def rent_record():
    """대여 (원본 change_availability 의 'Issued' 부분 + issuer_card)
    표에서 '대여 가능' 물품을 골랐으면 그 물품, 아니면 고른 종류의 첫 물품을 빌려준다."""
    sel = tree.focus()
    chosen = sel if sel and tree.item(sel)["values"][2] == core.AVAILABLE else None
    if not chosen and not item_type.get().strip():
        mb.showerror("물품 선택", "표에서 빌려줄 물품을 고르거나, 물품 종류를 선택하세요")
        return
    try:
        r = core.rent(connector, item_type.get().strip(), renter_name.get(), renter_sid.get(),
                      days=rent_days.get(), item_id=chosen, member_check=member_check)
    except core.RentalError as e:
        mb.showerror("대여할 수 없음", str(e))
        return
    except ValueError:
        mb.showerror("대여할 수 없음", "대여 기간은 숫자로 입력하세요")
        return
    clear_and_display()
    mb.showinfo("대여 완료", f"{r['item_id']} → {r['name']}({r['sid']})\n반납예정일 {r['due_date']}")


def remove_record():
    """물품 삭제 (원본 remove_record)"""
    sel = tree.focus()
    if not sel:
        mb.showerror("물품 선택", "삭제할 물품을 표에서 고르세요")
        return
    if not mb.askyesno("물품 삭제", f"{sel} 을(를) 삭제할까요?\n(대여 기록은 남습니다)"):
        return
    try:
        core.delete_item(connector, sel)
    except core.RentalError as e:
        mb.showerror("삭제할 수 없음", str(e))
    clear_and_display()


def toggle_check():
    """점검 필요 ↔ 대여 가능 (고장·분실 물품을 대여에서 빼기)"""
    sel = tree.focus()
    if not sel:
        mb.showerror("물품 선택", "물품을 표에서 고르세요")
        return
    status = tree.item(sel)["values"][2]
    try:
        if status == core.CHECK:
            core.set_item_status(connector, sel, core.AVAILABLE, "")
        else:
            note = simple_input("점검 필요", f"{sel} 의 상태 메모 (예: 살 부러짐)")
            if note is None:        # 취소하면 아무것도 바꾸지 않는다 (원본 버그 수정)
                return
            core.set_item_status(connector, sel, core.CHECK, note)
    except core.RentalError as e:
        mb.showerror("바꿀 수 없음", str(e))
    display_records()


def simple_input(title, prompt):
    import tkinter.simpledialog as sd
    return sd.askstring(title, prompt, parent=root)


def change_availability():
    """반납 처리 (원본 change_availability 의 반납 부분을 사진 확인 창으로 바꿈)"""
    sel = tree.focus()
    if not sel or tree.item(sel)["values"][2] != core.RENTED:
        mb.showerror("물품 선택", "반납할 '대여 중' 물품을 표에서 고르세요")
        return
    rental = next((r for r in core.active_rentals(connector) if r["item_id"] == sel), None)
    if rental:
        ReturnDialog(rental)


class ReturnDialog:
    """반납 창: 사진을 고르면 CLIP 으로 빌린 물품이 맞는지 확인한 뒤 반납"""

    def __init__(self, rental):
        self.r = rental
        self.photo = None
        self.result = None
        w = self.win = Toplevel(root)
        w.title("반납 처리")
        w.transient(root)
        w.after(100, self._grab)
        info = (f"{rental['item_id']}  ←  {rental['name']} ({rental['sid']})\n"
                f"대여일 {rental['rent_date']}   반납예정일 {rental['due_date']}")
        late = (dt.date.today() - dt.date.fromisoformat(rental["due_date"])).days
        if late > 0:
            info += f"   (연체 {late}일)"
        Label(w, text=info, font=lbl_font, justify=LEFT).pack(padx=16, pady=(14, 6), anchor=W)
        self.img_lbl = Label(w, text="(사진 없음)", width=34, height=12, bg="#f0efec")
        self.img_lbl.pack(padx=16, pady=6)
        self.msg = StringVar(value="반납 사진을 고르면 빌린 물품이 맞는지 확인합니다.")
        self.msg_lbl = Label(w, textvariable=self.msg, font=lbl_font, wraplength=380, justify=LEFT)
        self.msg_lbl.pack(padx=16, pady=6, anchor=W)
        bar = Frame(w)
        bar.pack(pady=(4, 14))
        Button(bar, text="사진 선택…", font=btn_font, command=self.choose).pack(side=LEFT, padx=4)
        self.ok_btn = Button(bar, text="사진 없이 반납", font=btn_font, bg=btn_hlb_bg, fg="white", command=self.finish)
        self.ok_btn.pack(side=LEFT, padx=4)
        Button(bar, text="취소", font=btn_font, command=w.destroy).pack(side=LEFT, padx=4)

    def _grab(self):
        try:
            self.win.grab_set()     # 반납 창이 열려 있는 동안 다른 창 클릭 막기
        except TclError:
            pass

    def choose(self):
        path = fd.askopenfilename(parent=self.win, title="반납 사진",
                                  filetypes=[("사진", "*.jpg *.jpeg *.png *.webp *.bmp")])
        if not path:
            return
        self.photo, self.result = path, None
        img = thumbnail(path)
        if img:
            self.img_lbl.config(image=img, text="", width=0, height=0)
            self.img_lbl.image = img
        if ai_state["status"] != "준비됨":
            self.msg.set(f"사진 AI를 쓸 수 없어 판정 없이 사진만 보관합니다 ({ai_state['status']})")
            self.ok_btn.config(text="반납 완료", state=NORMAL)
            return
        self.msg.set("사진 확인 중…")
        self.msg_lbl.config(fg="black")
        self.ok_btn.config(state=DISABLED)
        threshold = float(core.get_setting(connector, "threshold"))
        types = types_dict()

        def work():
            with ai_lock:
                return ai.verify(path, self.r["item_type"], types, threshold)
        run_bg(work, self.show)

    def show(self, v, err):
        if not self.win.winfo_exists():
            return
        self.ok_btn.config(state=NORMAL)
        if err:
            self.msg.set(f"사진을 판정하지 못했습니다: {err}")
            self.ok_btn.config(text="그래도 반납")
            return
        self.result = v
        top3 = ", ".join(f"{n} {pct(p)}" for n, p in v["ranked"][:3])
        if v["verdict"] == "match":
            self.msg.set(f"✔ {self.r['item_type']} 맞음 (확신도 {pct(v['prob'])}, {v['mode']})\n{top3}")
            self.msg_lbl.config(fg="green4")
            self.ok_btn.config(text="반납 완료")
        else:
            why = (f"{self.r['item_type']} 을(를) 빌렸는데 사진은 '{v['pred']}'(으)로 보입니다"
                   if v["verdict"] == "mismatch" else f"확신도가 낮습니다 ({pct(v['prob'])})")
            self.msg.set(f"✖ {why}\n{top3}\n물품을 직접 확인한 경우에만 강제 반납하세요.")
            self.msg_lbl.config(fg="red3")
            self.ok_btn.config(text="강제 반납")

    def finish(self):
        method, prob, saved = "관리자 확인", None, None
        if self.photo:
            if self.result and self.result["verdict"] != "match":
                if not mb.askyesno("강제 반납", "사진 판정이 맞지 않습니다. 물품을 직접 확인했나요?", parent=self.win):
                    return
                method = "강제 반납"
            elif self.result:
                method = "사진 확인"
            prob = self.result["prob"] if self.result else None
            saved = keep_photo(self.photo, self.r["sid"], self.r["item_type"])
        try:
            done = core.return_rental(connector, self.r["id"], photo=saved, prob=prob, method=method)
        except core.RentalError as e:
            mb.showerror("반납할 수 없음", str(e), parent=self.win)
            return
        self.win.destroy()
        clear_and_display()
        late = f" (연체 {done['late_days']}일)" if done["late_days"] else ""
        mb.showinfo("반납 완료", f"{done['item_id']} ← {done['name']}({done['sid']}){late}")


# ======================= 대여 기록 탭 =======================
def display_history():
    hist_tree.delete(*hist_tree.get_children())
    for r in core.history(connector, hist_kw.get(), "" if hist_filter.get() == "전체" else hist_filter.get()):
        tag = core.due_state(r["due_date"]) if r["status"] != core.R_RETURNED else ""
        hist_tree.insert("", END, iid=str(r["id"]), tags=(tag,), values=(
            r["id"], r["item_id"], r["name"], r["sid"], r["rent_date"], r["due_date"], r["return_date"] or "",
            "" if r["late_days"] is None else r["late_days"], r["method"] or "", pct(r["match_prob"]), r["status"]))


def export_history():
    path = fd.asksaveasfilename(defaultextension=".csv", initialfile=f"대여기록_{dt.date.today()}.csv",
                                filetypes=[("CSV (엑셀에서 열기)", "*.csv")])
    if path:
        n = core.export_csv(connector, path)
        mb.showinfo("내보내기", f"대여 기록 {n}건을 저장했습니다\n{path}")


def history_photo(event=None):
    sel = hist_tree.focus()
    if sel:
        open_file(core.get_rental(connector, int(sel))["photo"])


# ======================= 반납 확인 대기 탭 =======================
def display_requests():
    req_tree.delete(*req_tree.get_children())
    for q in core.requests(connector):
        req_tree.insert("", END, iid=str(q["id"]), values=(q["id"], q["received"][5:16].replace("T", " "),
                                                           q["sid"] or "", q["reason"]))
    show_request()


def show_request(event=None):
    sel = req_tree.focus()
    req_choice_cb.set("")
    if not sel or not req_tree.exists(sel):
        req_img.config(width=44, height=14, image="", text="(요청을 고르세요)")
        req_info.set("")
        req_choice_cb["values"] = []
        return
    q = next(x for x in core.requests(connector) if x["id"] == int(sel))
    img = thumbnail(q["photo"], 320)
    req_img.config(width=0 if img else 44, height=0 if img else 14, image=img or "", text="" if img else "(사진을 열 수 없음)")
    req_img.image = img
    cands = core.active_rentals(connector, q["sid"]) if q["sid"] else []
    if not cands:
        cands = core.active_rentals(connector)
    req_cands.clear()
    req_cands.extend(cands)
    req_choice_cb["values"] = [f"{r['item_id']} - {r['name']}({r['sid']}) 예정 {r['due_date']}" for r in cands]
    pick = next((i for i, r in enumerate(cands) if r["id"] == q["rental_id"]), 0 if q["sid"] and cands else None)
    if pick is not None:
        req_choice_cb.current(pick)
    req_info.set(f"학번 {q['sid'] or '없음'}   사진 판정: {q['pred'] or '-'} {pct(q['prob'])}\n사유: {q['reason']}")


def resolve(approve):
    sel = req_tree.focus()
    if not sel:
        mb.showerror("요청 선택", "처리할 요청을 고르세요")
        return
    rid = None
    if approve:
        i = req_choice_cb.current()
        if i < 0:
            mb.showerror("대여 기록 선택", "어느 대여 기록의 반납인지 고르세요")
            return
        rid = req_cands[i]["id"]
    try:
        q = next(x for x in core.requests(connector) if x["id"] == int(sel))
        core.resolve_request(connector, int(sel), approve, rental_id=rid)
        if approve and add_to_dataset.get():
            label = req_cands[req_choice_cb.current()]["item_type"]
            folder = os.path.join(core.get_setting(connector, "dataset_dir"), label)
            os.makedirs(folder, exist_ok=True)
            shutil.copy2(q["photo"], folder)
    except (core.RentalError, OSError) as e:
        mb.showerror("처리할 수 없음", str(e))
    clear_and_display()


def poll_inbox(manual=False):
    """반납 폴더 확인 (10초마다 자동). 사진 판정은 따로 돌린다."""
    box = core.get_setting(connector, "inbox_dir")
    if not box:
        inbox_status.set("반납 폴더가 설정되지 않았습니다 (설정 탭)")
    elif ai_state["status"] != "준비됨":
        inbox_status.set(f"반납 폴더: {box}   (사진 AI {ai_state['status']} — 준비되면 확인합니다)")
    elif inbox.new_photos(box) and not ai_lock.locked():
        inbox_status.set(f"반납 폴더: {box}   새 사진 처리 중…")

        def work():
            with ai_lock:
                conn = core.connect(DB_PATH)      # 다른 스레드에서는 별도 연결을 쓴다
                try:
                    return inbox.process_inbox(conn, ai)
                finally:
                    conn.close()

        def done(res, err):
            for kind, text in (res or []):
                mark = {"auto": "✔", "request": "?", "error": "✖"}[kind]
                inbox_log.insert(0, f"{dt.datetime.now():%H:%M} {mark} {text}")
            if err:
                inbox_log.insert(0, f"{dt.datetime.now():%H:%M} ✖ {err}")
            clear_and_display()
            inbox_status.set(f"반납 폴더: {box}   마지막 확인 {dt.datetime.now():%H:%M:%S}")
        run_bg(work, done)
    else:
        inbox_status.set(f"반납 폴더: {box}   마지막 확인 {dt.datetime.now():%H:%M:%S}")
    if not manual:
        root.after(10000, poll_inbox)


# ======================= 통계 탭 =======================
def display_stats():
    s = core.stats(connector)
    L = [f"전체 대여 {s['total']}건   반납 {s['returned']}건   연체 반납 {s['late']}건 "
         f"(연체율 {s['late_rate'] * 100:.1f}%)   사진 자동 반납 {s['auto_returns']}건", ""]

    def bars(title, d):
        L.append(f"■ {title}")
        top = max(d.values(), default=0) or 1
        for k, v in d.items():
            L.append(f"  {k:<10} {'█' * round(v / top * 30):<30} {v}")
        L.append("")
    bars("물품별 대여", s["by_type"])
    bars("월별 대여", s["by_month"])
    bars("요일별 대여", s["by_weekday"])
    late = core.overdue(connector)
    L.append(f"■ 현재 연체 {len(late)}건")
    for r in late:
        L.append(f"  {r['item_id']}  {r['name']}({r['sid']})  반납예정 {r['due_date']}")
    L.append("")
    L.append("■ 최근 변경 기록")
    for a in core.audit_log(connector, 15):
        L.append(f"  {a['ts'].replace('T', ' ')}  {a['action']}  {a['detail']}")
    stats_text.config(state=NORMAL)
    stats_text.delete("1.0", END)
    stats_text.insert(END, "\n".join(L))
    stats_text.config(state=DISABLED)


# ======================= AI 학습·평가 탭 =======================
def display_ai():
    ds = core.get_setting(connector, "dataset_dir")
    data = PhotoAI.scan_dataset(ds)
    counts = "   ".join(f"{k} {len(v)}장" for k, v in data.items()) or "사진 없음"
    if ai.probe:
        m = ai.probe["meta"]
        used = "CLIP + 색 정보" if m.get("features") == "clip+color" else "CLIP만"
        model = (f"학습됨 ({m['trained'].replace('T', ' ')}, 사진 {m['n_images']}장, "
                 f"시험 정확도 {m['test_accuracy'] * 100:.1f}%, {used}) → few-shot 판정 사용")
    else:
        model = "학습 안 됨 → zero-shot 판정 사용 (영어 설명으로 판정)"
    ai_info.set(f"사진 AI: {ai_state['status']}{(' — ' + ai_state['error']) if ai_state['error'] else ''}\n"
                f"학습 폴더: {os.path.abspath(ds)}\n  {counts}\n분류기: {model}")


def train_ai():
    if ai_state["status"] != "준비됨":
        mb.showerror("사진 AI", f"사진 AI를 쓸 수 없습니다 ({ai_state['status']})")
        return
    ds = core.get_setting(connector, "dataset_dir")
    types = types_dict()
    ai_progress.set("학습 사진을 CLIP 벡터로 바꾸는 중…")

    def progress(i, n):
        ui_queue.put(lambda: ai_progress.set(f"사진 벡터 계산 {i}/{n}"))

    def work():
        with ai_lock:
            return ai.train(ds, types, progress=progress)

    def done(rep, err):
        if err:
            ai_progress.set("")
            mb.showerror("학습 실패", str(err))
            return
        ai_progress.set("학습 완료")
        set_ai_text(report_text(rep))
        display_ai()
    run_bg(work, done)


def reset_ai():
    if mb.askyesno("학습 결과 지우기", "학습한 분류기를 지우고 zero-shot(영어 설명) 판정으로 돌아갈까요?"):
        ai.clear_probe()
        display_ai()


def try_photo():
    if ai_state["status"] != "준비됨":
        mb.showerror("사진 AI", f"사진 AI를 쓸 수 없습니다 ({ai_state['status']})")
        return
    path = fd.askopenfilename(title="시험할 사진", filetypes=[("사진", "*.jpg *.jpeg *.png *.webp *.bmp")])
    if not path:
        return
    types = types_dict()

    def work():
        with ai_lock:
            return ai.predict(path, types)

    def done(r, err):
        if err:
            mb.showerror("판정 실패", str(err))
            return
        lines = [f"{os.path.basename(path)}  ({r['mode']})"] + \
                [f"  {n:<20} {'█' * round(p * 30):<30} {p * 100:5.1f}%" for n, p in r["ranked"]]
        set_ai_text("\n".join(lines))
    run_bg(work, done)


def set_ai_text(text):
    ai_text.config(state=NORMAL)
    ai_text.delete("1.0", END)
    ai_text.insert(END, text)
    ai_text.config(state=DISABLED)


def open_dataset():
    ds = os.path.abspath(core.get_setting(connector, "dataset_dir"))
    os.makedirs(ds, exist_ok=True)
    for t in list(types_dict()) + [OTHER]:
        os.makedirs(os.path.join(ds, t), exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(ds)
    else:
        mb.showinfo("학습 폴더", ds)
    display_ai()


def load_ai():
    def work():
        with ai_lock:
            return ai.load()

    def done(_, err):
        if err:
            ai_state.update(status="사용 불가", error=f"{type(err).__name__}: {err}")
        else:
            ai_state.update(status="준비됨", error="")
        ai_label.set(f"사진 AI: {ai_state['status']}")
        display_ai()
    run_bg(work, done)


# ======================= 설정 탭 =======================
SETTING_FIELDS = [
    ("members_file", "자치회비 납부자 명단 (엑셀)", "file"),
    ("require_member", "명단에 있는 학생만 대여", "check"),
    ("rental_days", "기본 대여 기간 (일)", "text"),
    ("threshold", "자동 반납 기준 확신도 (0~1)", "text"),
    ("inbox_dir", "반납 폴더 (학생이 사진을 올리는 곳)", "dir"),
    ("photo_dir", "반납 사진 보관 폴더", "dir"),
    ("dataset_dir", "물품 사진 학습 폴더", "dir"),
    ("require_marker", "사진에 반납함 QR이 있어야 자동 반납", "check"),
    ("max_photo_hours", "촬영 후 허용 시간 (시간, 0 = 확인 안 함)", "text"),
    ("web_port", "반납 웹페이지 포트", "text"),
]


def load_settings():
    for key, _, kind in SETTING_FIELDS:
        setting_vars[key].set(core.get_setting(connector, key))
    show_member_count()


def save_settings():
    vals = {k: v.get().strip() for k, v in setting_vars.items()}
    try:
        if not 1 <= int(vals["rental_days"]) <= 30:
            raise ValueError
        if not 0 < float(vals["threshold"]) <= 1:
            raise ValueError
        if float(vals["max_photo_hours"]) < 0 or not 1024 <= int(vals["web_port"]) <= 65535:
            raise ValueError
    except ValueError:
        mb.showerror("설정", "대여 기간은 1~30, 기준 확신도는 0~1, 허용 시간은 0 이상,\n포트는 1024~65535 사이 숫자로 입력하세요")
        return
    core.set_settings(connector, vals)
    show_member_count()
    clear_and_display()
    display_ai()
    mb.showinfo("설정", "저장했습니다")


def show_member_count():
    path = setting_vars["members_file"].get()
    if not path:
        member_info.set("명단 파일을 지정하세요. 첫 줄에 '학번', '이름' 제목이 있는 엑셀이면 됩니다.")
        return
    try:
        member_info.set(f"납부자 {len(members.load_cached(path))}명을 읽었습니다")
    except Exception as e:
        member_info.set(f"명단을 읽을 수 없습니다: {e}")


def ensure_web_ready():
    """반납 폴더와 QR 비밀값이 없으면 만들어 둔다"""
    vals = {}
    if not core.get_setting(connector, "inbox_dir"):
        vals["inbox_dir"] = os.path.join(BASE_DIR, "inbox")
    if not core.get_setting(connector, "web_token"):
        vals["web_token"] = marker.new_token()
    if vals:
        core.set_settings(connector, vals)
        load_settings()


def toggle_web():
    """반납 웹페이지 켜기 / 끄기"""
    if web.running:
        web.stop()
        core.set_settings(connector, {"web_on": "0"})
    else:
        ensure_web_ready()
        try:
            web.start(core.get_setting(connector, "web_port"))
        except OSError as e:
            mb.showerror("반납 웹페이지", f"웹페이지를 켤 수 없습니다 ({e}).\n다른 포트 번호로 바꿔 보세요.")
            return
        core.set_settings(connector, {"web_on": "1"})
    show_web_status()


def web_address():
    return marker.qr_url(f"http://{web_return.local_ip()}:{core.get_setting(connector, 'web_port')}",
                         core.get_setting(connector, "web_token"))


def show_web_status():
    if web.running:
        web_info.set(f"켜짐 — 휴대폰 접속 주소: {web_address()}\n"
                     "같은 와이파이의 휴대폰에서 이 주소(또는 QR 포스터)로 접속합니다.")
        web_btn.config(text="반납 웹페이지 끄기")
    else:
        web_info.set("꺼짐")
        web_btn.config(text="반납 웹페이지 켜기")


def save_poster():
    if not marker.available():
        mb.showerror("QR 포스터", "OpenCV가 없어 QR을 만들 수 없습니다.\ncmd에서: py -m pip install opencv-python")
        return
    ensure_web_ready()
    path = fd.asksaveasfilename(defaultextension=".png", initialfile="반납함_QR.png", filetypes=[("그림", "*.png")])
    if not path:
        return
    marker.save_poster(path, web_address())
    open_file(path)


def new_web_token():
    if mb.askyesno("QR 다시 만들기", "새 QR을 만들면 예전에 붙인 QR 포스터는 더 이상 쓸 수 없습니다.\n계속할까요?"):
        core.set_settings(connector, {"web_token": marker.new_token()})
        show_web_status()
        save_poster()


def browse(key, kind):
    if kind == "file":
        p = fd.askopenfilename(filetypes=[("엑셀/CSV", "*.xlsx *.csv")])
    else:
        p = fd.askdirectory()
    if p:
        setting_vars[key].set(p)


# Variables  (원본: 노랑·파랑 배경 → 차분한 색, 설치 안 된 글꼴 → 맑은 고딕)
lf_bg = "#f5f3ee"            # Left Frame Background Color
rtf_bg = "#f5f3ee"           # Right Top Frame Background Color
btn_hlb_bg = "#2f5d8a"       # Background color for Head Labels and Buttons
FONT = "Malgun Gothic" if sys.platform.startswith("win") else "Noto Sans CJK KR"
lbl_font = (FONT, 10)
entry_font = (FONT, 10)
btn_font = (FONT, 10)

# Initializing the main GUI window
root = Tk()
root.title("학생회 복지물품 대여 관리")
root.geometry("1180x760")
root.minsize(1000, 600)

top = Frame(root, bg=btn_hlb_bg)
top.pack(side=TOP, fill=X)
Label(top, text="LOOP 학생회 복지물품 대여 관리", font=(FONT, 14, "bold"), bg=btn_hlb_bg, fg="white").pack(side=LEFT, padx=12, pady=6)
ai_label = StringVar(value="사진 AI: 불러오는 중…")
Label(top, textvariable=ai_label, font=lbl_font, bg=btn_hlb_bg, fg="white").pack(side=RIGHT, padx=12)

style = ttk.Style()
style.configure("Treeview", font=entry_font, rowheight=24)
style.configure("Treeview.Heading", font=(FONT, 10, "bold"))
style.configure("TNotebook.Tab", font=(FONT, 10), padding=(12, 4))

tabs = ttk.Notebook(root)
tabs.pack(fill=BOTH, expand=True)

# StringVars
item_type, item_count, prompt_en = StringVar(), StringVar(value="1"), StringVar()
renter_name, renter_sid, rent_days = StringVar(), StringVar(), StringVar()
summary = StringVar()

# ---------- 탭 1: 물품 현황 (원본 화면을 고친 것) ----------
tab_items = Frame(tabs)
tabs.add(tab_items, text="물품 현황")

# Frames
left_frame = Frame(tab_items, bg=lf_bg, width=290)
left_frame.pack(side=LEFT, fill=Y)
left_frame.pack_propagate(False)
right = Frame(tab_items)
right.pack(side=LEFT, fill=BOTH, expand=True)
RT_frame = Frame(right, bg=rtf_bg)
RT_frame.pack(side=TOP, fill=X)
RB_frame = Frame(right)
RB_frame.pack(side=TOP, fill=BOTH, expand=True)


def field(parent, text, var, widget=None):
    Label(parent, text=text, bg=lf_bg, font=lbl_font, anchor=W).pack(fill=X, padx=18, pady=(8, 1))
    w = widget or Entry(parent, font=entry_font, textvariable=var)
    w.pack(fill=X, padx=18)
    return w


# Left Frame — 물품 추가
Label(left_frame, text="물품 추가", bg=lf_bg, font=(FONT, 11, "bold")).pack(anchor=W, padx=18, pady=(12, 0))
item_type_cb = field(left_frame, "물품 종류 (예: 우산)", item_type,
                     ttk.Combobox(left_frame, textvariable=item_type, font=entry_font))
field(left_frame, "개수", item_count)
field(left_frame, "영어 설명 (사진 판정용, 예: an umbrella)", prompt_en)
pbar = Frame(left_frame, bg=lf_bg)
pbar.pack(fill=X, padx=18, pady=(10, 4))
Button(pbar, text="물품 추가", font=btn_font, bg=btn_hlb_bg, fg="white", command=add_record).pack(side=LEFT, fill=X, expand=True)
Button(pbar, text="설명 바꾸기", font=btn_font, command=change_prompt).pack(side=LEFT, fill=X, expand=True, padx=(6, 0))
item_type_cb.bind("<<ComboboxSelected>>", show_prompt)

ttk.Separator(left_frame).pack(fill=X, padx=12, pady=10)

# Left Frame — 대여
Label(left_frame, text="대여하기", bg=lf_bg, font=(FONT, 11, "bold")).pack(anchor=W, padx=18)
Label(left_frame, text="표에서 물품을 고르거나 위의 종류를 선택", bg=lf_bg, font=(FONT, 9), fg="gray30").pack(anchor=W, padx=18)
field(left_frame, "이름", renter_name)
field(left_frame, "학번 (8자리)", renter_sid)
field(left_frame, "대여 기간 (일)", rent_days, Spinbox(left_frame, from_=1, to=30, textvariable=rent_days, font=entry_font))
Button(left_frame, text="대여", font=btn_font, bg=btn_hlb_bg, fg="white", command=rent_record).pack(fill=X, padx=18, pady=(10, 4))
clear = Button(left_frame, text="입력 지우기", font=btn_font, command=clear_fields)
clear.pack(fill=X, padx=18, pady=4)

# Right Top Frame
for text, cmd in [("반납 처리", change_availability), ("점검 필요 / 해제", toggle_check),
                  ("물품 삭제", remove_record), ("새로고침", clear_and_display)]:
    Button(RT_frame, text=text, font=btn_font, bg=btn_hlb_bg, fg="white", width=14, command=cmd).pack(side=LEFT, padx=6, pady=10)
Label(RB_frame, textvariable=summary, font=(FONT, 10, "bold"), anchor=W).pack(side=TOP, fill=X, padx=8, pady=(6, 2))

# Right Bottom Frame
cols = ("물품 번호", "종류", "상태", "대여자", "학번", "대여일", "반납예정일", "메모")
tree = ttk.Treeview(RB_frame, selectmode=BROWSE, columns=cols, show="headings")
YScrollbar = Scrollbar(RB_frame, orient=VERTICAL, command=tree.yview)
YScrollbar.pack(side=RIGHT, fill=Y)
tree.config(yscrollcommand=YScrollbar.set)
for c, w in zip(cols, (110, 100, 80, 90, 90, 95, 95, 160)):
    tree.heading(c, text=c, anchor=CENTER)
    tree.column(c, width=w, anchor=CENTER)
tree.tag_configure("overdue", background="#fbd5d5")   # 연체: 빨강
tree.tag_configure("soon", background="#fdf0c2")      # 반납일 오늘·내일: 노랑
tree.tag_configure("check", foreground="gray50")      # 점검 필요
tree.pack(fill=BOTH, expand=True, padx=(8, 0), pady=(0, 8))
tree.bind("<<TreeviewSelect>>", view_record)
tree.bind("<Double-1>", lambda e: change_availability())

# ---------- 탭 2: 대여 기록 ----------
tab_hist = Frame(tabs)
tabs.add(tab_hist, text="대여 기록")
bar = Frame(tab_hist)
bar.pack(fill=X, padx=8, pady=8)
hist_kw, hist_filter = StringVar(), StringVar(value="전체")
Label(bar, text="학번·이름·물품", font=lbl_font).pack(side=LEFT)
e = Entry(bar, textvariable=hist_kw, font=entry_font, width=18)
e.pack(side=LEFT, padx=6)
e.bind("<Return>", lambda ev: display_history())
ttk.Combobox(bar, textvariable=hist_filter, values=["전체", "대여 중", "연체", "반납"], width=8,
             state="readonly", font=entry_font).pack(side=LEFT, padx=6)
Button(bar, text="검색", font=btn_font, command=display_history).pack(side=LEFT, padx=4)
Button(bar, text="엑셀로 내보내기 (CSV)", font=btn_font, command=export_history).pack(side=RIGHT, padx=4)
Label(bar, text="더블클릭: 반납 사진 보기", font=(FONT, 9), fg="gray30").pack(side=RIGHT, padx=8)
hcols = ("번호", "물품", "이름", "학번", "대여일", "반납예정일", "반납일", "연체일", "반납 방법", "확신도", "상태")
hist_tree = ttk.Treeview(tab_hist, columns=hcols, show="headings")
for c, w in zip(hcols, (50, 110, 80, 90, 95, 95, 95, 60, 150, 60, 100)):
    hist_tree.heading(c, text=c)
    hist_tree.column(c, width=w, anchor=CENTER)
hist_tree.tag_configure("overdue", background="#fbd5d5")
hist_tree.tag_configure("soon", background="#fdf0c2")
hist_tree.pack(fill=BOTH, expand=True, padx=8, pady=(0, 8))
hist_tree.bind("<Double-1>", history_photo)

# ---------- 탭 3: 반납 확인 대기 ----------
tab_req = Frame(tabs)
tabs.add(tab_req, text="반납 확인 대기")
inbox_status = StringVar()
rbar = Frame(tab_req)
rbar.pack(fill=X, padx=8, pady=8)
Label(rbar, textvariable=inbox_status, font=lbl_font, anchor=W).pack(side=LEFT)
Button(rbar, text="지금 확인", font=btn_font, command=lambda: poll_inbox(manual=True)).pack(side=RIGHT)
body = PanedWindow(tab_req, orient=HORIZONTAL)
body.pack(fill=BOTH, expand=True, padx=8, pady=(0, 8))
lpane = Frame(body)
req_tree = ttk.Treeview(lpane, columns=("번호", "받은 시각", "학번", "사유"), show="headings", height=10)
for c, w in zip(("번호", "받은 시각", "학번", "사유"), (45, 95, 85, 300)):
    req_tree.heading(c, text=c)
    req_tree.column(c, width=w, anchor=W if c == "사유" else CENTER)
req_tree.pack(fill=BOTH, expand=True)
req_tree.bind("<<TreeviewSelect>>", show_request)
Label(lpane, text="반납 폴더 처리 기록", font=lbl_font, anchor=W).pack(fill=X, pady=(8, 0))
inbox_log = Listbox(lpane, font=entry_font, height=7)
inbox_log.pack(fill=X)
body.add(lpane, width=560)
rpane = Frame(body)
req_img = Label(rpane, text="(요청을 고르세요)", bg="#f0efec", width=44, height=14)
req_img.pack(pady=4)
req_info = StringVar()
Label(rpane, textvariable=req_info, font=lbl_font, justify=LEFT, wraplength=420).pack(anchor=W, pady=4)
Label(rpane, text="반납할 대여 기록", font=lbl_font).pack(anchor=W)
req_cands = []
req_choice_cb = ttk.Combobox(rpane, state="readonly", font=entry_font, width=48)
req_choice_cb.pack(anchor=W, pady=2)
add_to_dataset = BooleanVar(value=False)
Checkbutton(rpane, text="사진이 정말 이 물품이면 체크 → 학습 사진에 추가 (AI가 틀린 사진을 고쳐 가르치기)", variable=add_to_dataset,
            font=(FONT, 9)).pack(anchor=W, pady=4)
rb = Frame(rpane)
rb.pack(anchor=W, pady=6)
Button(rb, text="승인 (반납 처리)", font=btn_font, bg=btn_hlb_bg, fg="white", command=lambda: resolve(True)).pack(side=LEFT, padx=4)
Button(rb, text="거절", font=btn_font, command=lambda: resolve(False)).pack(side=LEFT, padx=4)
body.add(rpane)

# ---------- 탭 4: 통계 ----------
tab_stats = Frame(tabs)
tabs.add(tab_stats, text="통계")
stats_text = Text(tab_stats, font=("Consolas" if sys.platform.startswith("win") else "monospace", 10), state=DISABLED)
stats_text.pack(fill=BOTH, expand=True, padx=8, pady=8)

# ---------- 탭 5: AI 학습·평가 ----------
tab_ai = Frame(tabs)
tabs.add(tab_ai, text="AI 학습·평가")
ai_info, ai_progress = StringVar(), StringVar()
Label(tab_ai, textvariable=ai_info, font=lbl_font, justify=LEFT, anchor=W).pack(fill=X, padx=10, pady=(10, 4))
abar = Frame(tab_ai)
abar.pack(fill=X, padx=10)
for text, cmd in [("학습 폴더 열기", open_dataset), ("학습 및 평가", train_ai),
                  ("사진 한 장 시험", try_photo), ("학습 결과 지우기", reset_ai)]:
    Button(abar, text=text, font=btn_font, command=cmd).pack(side=LEFT, padx=4)
Label(abar, textvariable=ai_progress, font=lbl_font, fg="gray30").pack(side=LEFT, padx=10)
ai_text = Text(tab_ai, font=("Consolas" if sys.platform.startswith("win") else "monospace", 10), state=DISABLED)
ai_text.pack(fill=BOTH, expand=True, padx=10, pady=8)
set_ai_text("학습 방법\n"
            "1. [학습 폴더 열기]를 누르면 물품 종류별 폴더와 '기타' 폴더가 생깁니다.\n"
            "2. 폴더마다 그 물품 사진을 20~30장 넣습니다 (장소·각도·조명을 바꿔서).\n"
            "   '기타'에는 사람, 빈 책상, 손 같은 물품이 아닌 사진을 넣습니다.\n"
            "3. [학습 및 평가]를 누르면 사진의 70%로 학습하고 30%로 시험해\n"
            "   정확도, 종류별 정확도, 혼동 행렬, 기준값별 자동 반납률을 보여줍니다.\n"
            "4. 결과를 보고 설정 탭의 '자동 반납 기준 확신도'를 정합니다.")

# ---------- 탭 6: 설정 ----------
tab_set = Frame(tabs)
tabs.add(tab_set, text="설정")
setting_vars = {}
grid = Frame(tab_set)
grid.pack(anchor=NW, padx=16, pady=16)
for row, (key, text, kind) in enumerate(SETTING_FIELDS):
    Label(grid, text=text, font=lbl_font, anchor=W).grid(row=row, column=0, sticky=W, pady=6, padx=(0, 12))
    v = setting_vars[key] = StringVar()
    if kind == "check":
        Checkbutton(grid, variable=v, onvalue="1", offvalue="0").grid(row=row, column=1, sticky=W)
    else:
        Entry(grid, textvariable=v, font=entry_font, width=60).grid(row=row, column=1, sticky=W)
    if kind in ("file", "dir"):
        Button(grid, text="찾기", font=btn_font, command=lambda k=key, t=kind: browse(k, t)).grid(row=row, column=2, padx=6)
member_info = StringVar()
Label(tab_set, textvariable=member_info, font=lbl_font, fg="gray25").pack(anchor=W, padx=16)
Button(tab_set, text="저장", font=btn_font, bg=btn_hlb_bg, fg="white", width=12, command=save_settings).pack(anchor=W, padx=16, pady=12)
Label(tab_set, font=(FONT, 9), fg="gray30", justify=LEFT, text=(
    "반납 폴더: 학생이 반납 사진을 올리는 공유 폴더(OneDrive·구글 드라이브 동기화 폴더 등).\n"
    "파일 이름에 학번 8자리가 있으면 그 학생의 대여 기록과 맞춰 자동으로 반납을 처리하고,\n"
    "판정이 애매하면 '반납 확인 대기'로 보냅니다. 10초마다 확인합니다.")).pack(anchor=W, padx=16)
ttk.Separator(tab_set).pack(fill=X, padx=16, pady=12)
Label(tab_set, text="휴대폰 반납 웹페이지", font=(FONT, 11, "bold")).pack(anchor=W, padx=16)
web_info = StringVar(value="꺼짐")
Label(tab_set, textvariable=web_info, font=lbl_font, justify=LEFT).pack(anchor=W, padx=16, pady=4)
wbar = Frame(tab_set)
wbar.pack(anchor=W, padx=16, pady=4)
web_btn = Button(wbar, text="반납 웹페이지 켜기", font=btn_font, bg=btn_hlb_bg, fg="white", command=toggle_web)
web_btn.pack(side=LEFT, padx=(0, 6))
Button(wbar, text="반납함 QR 포스터 저장", font=btn_font, command=save_poster).pack(side=LEFT, padx=6)
Button(wbar, text="QR 다시 만들기", font=btn_font, command=new_web_token).pack(side=LEFT, padx=6)
Label(tab_set, font=(FONT, 9), fg="gray30", justify=LEFT, text=(
    "QR 포스터를 출력해 반납함에 붙이세요. 학생이 QR을 찍으면 반납 페이지가 열리고,\n"
    "물건과 QR이 함께 보이게 찍은 사진만 자동 반납됩니다(반납함 앞에서 찍었다는 확인).\n"
    "처음 켤 때 윈도우 방화벽 창이 뜨면 '허용'을 누르세요.")).pack(anchor=W, padx=16)


def on_tab(event=None):
    name = tabs.tab(tabs.select(), "text")
    if name.startswith("통계"):
        display_stats()
    elif name.startswith("AI"):
        display_ai()


tabs.bind("<<NotebookTabChanged>>", on_tab)

load_settings()
clear_and_display()
load_ai()
if core.get_setting(connector, "web_on") == "1":   # 지난번에 켜 두었으면 다시 켜기
    toggle_web()
pump_ui()
root.after(3000, poll_inbox)

# Finalizing the window
root.mainloop()
