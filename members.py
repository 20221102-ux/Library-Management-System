#!/usr/bin/env python3
"""자치회비 납부자 명단(엑셀)에서 학번을 찾아 대여 자격을 확인한다.

명단은 엑셀 파일(.xlsx)을 그대로 읽는다. CSV(.csv)도 된다.
첫 번째 시트의 첫 줄은 제목 줄이고, 그 아래에 한 사람씩 적는다.

    학번      | 이름   | 학년 | 납부일
    20221102  | 홍길동 | 3    | 2026-03-02

'학번', '이름' 제목이 있는 열을 찾아 쓰므로 열 순서는 바뀌어도 된다.
(제목이 없으면 1열 = 학번, 2열 = 이름으로 본다)

외부 라이브러리 없이 표준 라이브러리만 쓴다: .xlsx 파일은 사실 XML 파일들을
zip으로 묶은 것이라 zipfile + xml.etree 로 직접 읽을 수 있다.

GUI 에서는 check(명단경로, 학번, 이름) → (코드, 명단상 이름) 을 쓴다.
  코드 0 = 납부자, 2 = 명단에 없음, 3 = 이름이 다름, 1 = 명단을 읽을 수 없음
"""
import csv
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

EXIT_MEMBER, EXIT_ERROR, EXIT_NOTFOUND, EXIT_NAMEDIFF = 0, 1, 2, 3
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def col_index(ref):
    """셀 주소의 열 번호: 'A1' → 0, 'C7' → 2, 'AA3' → 26"""
    letters = re.match(r"[A-Z]+", ref).group()
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1


def read_xlsx(path):
    """첫 번째 시트를 [[칸, 칸, ...], ...] 로 읽는다."""
    with zipfile.ZipFile(path) as z:
        # 문자열은 sharedStrings.xml 에 모아 두고 셀에는 번호만 적혀 있다
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))

        # 첫 번째 시트 파일 찾기 (workbook.xml → 관계 파일)
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        first = wb.find("m:sheets/m:sheet", NS).get(REL_NS)
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in rels if r.get("Id") == first)
        sheet_path = target.lstrip("/") if target.startswith("/") else "xl/" + target

        rows = []
        for row in ET.fromstring(z.read(sheet_path)).iter(f"{{{NS['m']}}}row"):
            cells = {}
            for c in row.findall("m:c", NS):
                kind, v = c.get("t"), c.find("m:v", NS)
                if kind == "s":                       # 공유 문자열
                    val = shared[int(v.text)]
                elif kind == "inlineStr":             # 셀 안에 직접 적힌 문자열
                    val = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
                else:                                 # 숫자 (학번이 숫자로 저장된 경우 20221102.0 → 20221102)
                    val = v.text if v is not None else ""
                    if re.fullmatch(r"\d+\.0", val):
                        val = val[:-2]
                cells[col_index(c.get("r"))] = val.strip()
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
        return rows


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:   # utf-8-sig: 엑셀이 붙이는 BOM 제거
        return [[c.strip() for c in row] for row in csv.reader(f)]


def load_members(path):
    """→ {학번: (이름, 줄 전체)}"""
    rows = read_xlsx(path) if path.lower().endswith((".xlsx", ".xlsm")) else read_csv(path)
    sid_col, name_col, start = 0, 1, 0
    if rows and "학번" in rows[0]:                  # 제목 줄에서 열 위치 찾기
        sid_col = rows[0].index("학번")
        name_col = rows[0].index("이름") if "이름" in rows[0] else None
        start = 1
    members = {}
    for row in rows[start:]:
        sid = row[sid_col] if sid_col < len(row) else ""
        if not sid.isdigit():
            continue                                # 빈 줄, 메모 줄 건너뛰기
        name = row[name_col] if name_col is not None and name_col < len(row) else ""
        members[sid] = (name, row)
    return members


_cache = {}   # 경로 → (수정시각, 명단)  엑셀을 고치면 다시 읽는다


def load_cached(path):
    import os
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    members = load_members(path)
    _cache[path] = (mtime, members)
    return members


def check(path, sid, name=None):
    """→ (코드, 명단상 이름)"""
    try:
        members = load_cached(path)
    except Exception:
        return EXIT_ERROR, ""
    if sid not in members:
        return EXIT_NOTFOUND, ""
    listed = members[sid][0]
    if name and listed and listed != name:
        return EXIT_NAMEDIFF, listed
    return EXIT_MEMBER, listed


def main(argv):
    if len(argv) < 3:
        print(f"사용법: {argv[0]} 명단.xlsx 학번 [이름]\n       {argv[0]} 명단.xlsx --list", file=sys.stderr)
        return EXIT_ERROR
    path, sid = argv[1], argv[2]
    want_name = argv[3] if len(argv) > 3 else None
    try:
        members = load_members(path)
    except FileNotFoundError:
        print(f"ERROR\t명단 파일이 없습니다: {path}", file=sys.stderr)
        return EXIT_ERROR
    except (zipfile.BadZipFile, KeyError, ET.ParseError, StopIteration, UnicodeDecodeError) as e:
        print(f"ERROR\t명단 파일을 읽을 수 없습니다 ({e}). 엑셀에서 .xlsx 또는 CSV UTF-8로 저장하세요", file=sys.stderr)
        return EXIT_ERROR

    if sid == "--list":
        for s, (name, row) in members.items():
            print("\t".join(row))
        print(f"납부자 {len(members)}명", file=sys.stderr)
        return EXIT_MEMBER

    if sid not in members:
        print(f"NOTFOUND\t{sid}")
        return EXIT_NOTFOUND
    name = members[sid][0]
    if want_name and name and name != want_name:
        print(f"NAMEDIFF\t{sid}\t{name}")
        return EXIT_NAMEDIFF
    print(f"MEMBER\t{sid}\t{name}")
    return EXIT_MEMBER


if __name__ == "__main__":
    sys.exit(main(sys.argv))
