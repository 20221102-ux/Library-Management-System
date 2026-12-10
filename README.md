# 학생회 복지물품 대여 관리 (LOOP)

<p align="center"><img src="report_images/00_logo.png" width="160" alt="LOOP 로고"></p>

![바뀐 화면](report_images/02_new_ui.png)

> 원본: [Viiddzzz/Library-Management-System](https://github.com/Viiddzzz/Library-Management-System) (Python Tkinter 도서 대출 관리, MIT 라이선스)를 fork 해 수정·확장했습니다.
> 원본 코드 내려받기: https://github.com/Viiddzzz/Library-Management-System/archive/refs/heads/main.zip

## 목차
1. [프로젝트 소개](#1-프로젝트-소개)
2. [설치 방법](#2-설치-방법)
3. [실행 방법](#3-실행-방법)
4. [사용 기술](#4-사용-기술)
5. [사용 예시](#5-사용-예시)
6. [개발자 정보](#6-개발자-정보)

---

## 1. 프로젝트 소개

지능미디어공학과 제4대 학생회 **LOOP**가 자치회비 납부자에게 빌려주는 복지물품(우산·충전기·경광봉)을
종이 장부 대신 관리하는 **Python GUI 프로그램**입니다.

### 왜 만들었나
학생회장으로 대여 사업을 운영하며 겪은 문제를 해결하려고 만들었습니다.

| 문제 | 해결 방법 |
| --- | --- |
| 종이 장부를 잃어버리면 기록이 사라짐 | SQLite DB에 저장, 검색·CSV 내보내기 |
| 납부자인지 매번 엑셀을 열어 확인 | 학번을 넣으면 납부자 명단 엑셀에서 자동 확인 |
| 반납 예정일·연체를 사람이 기억 | 반납 예정일 자동 계산, 연체 빨간색 표시, 연체 학생 대여 차단 |
| 임원이 없으면 반납을 받을 수 없음 | 반납 장소에 두고 휴대폰으로 사진만 올리면 AI가 확인해 자동 반납 |
| 다른 사진으로 반납한 척할 수 있음 | 사진 속 반납 장소 QR 확인 + 촬영 시각 확인 |
| 학생 의견을 받을 창구가 없음 | QR로 들어가는 익명 건의함 |

### 주요 기능
- **물품·대여 관리:** 물품 종류와 개수만 넣으면 `우산-01`, `우산-02` … 번호 자동 생성, 대여 기간 검사, 반납 예정일 계산
- **납부자 명단 확인:** 학생회가 쓰던 엑셀(.xlsx)을 그대로 연결 (첫 줄에 `학번`, `이름`)
- **AI 반납 사진 확인:** CLIP으로 빌린 물품이 맞는지 판정, 학생회 물품 사진으로 학습해 정확도 **97.9%**
- **휴대폰 무인 반납:** 반납 장소의 QR을 찍어 사진을 올리면 10초마다 자동 처리 (노트북과 같은 와이파이 필요)
- **부정 반납 방지:** 사진에 반납 QR이 함께 찍혀 있어야 하고, 3시간보다 오래된 사진은 확인 대기
- **익명 건의함:** 이름·학번 없이 필요한 물품·고장 신고를 받아 '건의함' 탭에서 처리
- **기록·통계:** 대여 기록 검색, 반납 사진 보기, 물품별·월별 대여 수, 연체율
- **LOOP 디자인:** 학생회 로고와 색(#9A2126), 탭 7개(물품 현황 · 대여 기록 · 반납 확인 대기 · 건의함 · 통계 · AI 학습·평가 · 설정)

### 한눈에 보는 사용 흐름

| ① 빌릴 때 | ② 반납할 때 | ③ 건의할 때 |
| --- | --- | --- |
| 학생회실에서 임원이 학번·물품 입력 → [대여] | 반납 장소 QR 포스터를 찍고, 물건과 QR이 함께 보이게 사진 → [반납하기] | 건의함 QR을 찍고 분류·내용만 입력 (익명) |
| ![물품 현황 탭](report_images/03_items_tab.png) | ![반납 포스터](report_images/09_return_poster.png) | ![건의함 포스터](report_images/10_suggest_poster.png) |

### 원본과 비교

| 구분 | 원본 (도서 대출 관리) | 이 프로젝트 |
| --- | --- | --- |
| 관리 대상 | 책 한 권씩 입력 | 물품 종류 + 개수 → 번호 자동 생성 |
| 대출자 | 카드 ID (아무 글자나) | 학번 8자리 + 납부자 명단 확인 |
| 날짜·연체 | 없음 | 반납 예정일, 연체일, 연체 학생 차단 |
| 반납 | "반납됐나요?" 예/아니오 | 반납 사진을 AI로 판정 |
| 무인 반납 | 없음 | 휴대폰 웹페이지 + QR |
| 건의함 | 없음 | 익명 건의함 |
| 화면 | 1개 창, 영어 | 탭 7개, 한국어, 학생회 디자인 |
| 테스트 | 없음 | 자동 테스트 17개 |

원본 버그도 고쳤습니다: 카드 ID 창에서 취소해도 '대출 중'으로 저장되던 문제, 수정 버튼이 겹쳐 생기던 문제, `exec()` 사용, 입력값 검사 없음.

---

## 2. 설치 방법

Windows 기준입니다. 명령 프롬프트(cmd)에서 차례대로 실행합니다.

**① 파이썬 설치**
```bat
winget install -e --id Python.Python.3.11
```
설치 후 cmd를 새로 열고 `py --version` 으로 확인합니다.

**② 코드 받기**
- 이 페이지 위의 **Code** → **Download ZIP** 을 눌러 받고 압축을 풉니다.
- 또는 `git clone https://github.com/20221102-ux/Library-Management-System.git`

**③ 라이브러리 설치** (압축을 푼 폴더에서)
```bat
py -m pip install pillow numpy opencv-python ftfy regex tqdm packaging
py -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
py -m pip install https://github.com/openai/CLIP/archive/refs/heads/main.zip
```

**④ 설치 확인 (선택)**
```bat
py -m unittest discover tests
```
`Ran 17 tests ... OK` 가 나오면 정상입니다.

![테스트 통과](report_images/11_tests_ok.png)

> 납부자 명단, 대여 기록, 반납 사진, 학습 사진, 학습된 모델은 개인정보 보호를 위해 GitHub에 올리지 않았습니다 (`.gitignore`).

---

## 3. 실행 방법

```bat
py library_management.py
```
- 처음 실행할 때 CLIP 모델(약 340MB)을 한 번 내려받습니다 (1~2분).
- `rental.db`(대여 기록), `photos/`(반납 사진), `model/`(학습 결과)이 자동으로 생깁니다.
- torch·CLIP 이 없어도 대여 관리는 동작합니다 (사진 판정만 '사용 불가').

### 처음 한 번 하는 설정

| 순서 | 할 일 | 방법 |
| --- | --- | --- |
| 1 | 납부자 명단 연결 | **설정** 탭 → 명단 파일에서 엑셀(.xlsx) 선택 |
| 2 | 물품 등록 | **물품 현황** 탭 → 물품 이름, 개수, 영어 설명(예: `우산`, `5`, `a black umbrella`) → 추가 |
| 3 | AI 학습 | 물품마다 사진 30장 이상을 `dataset/물품이름/`, 물품이 아닌 사진을 `dataset/기타/` 에 넣고 **AI 학습·평가** 탭 → 학습 |
| 4 | QR 포스터 | **설정** 탭 → 웹페이지 켜기 → 반납·건의함 포스터 저장 → 인쇄해 부착 |

저장되는 포스터 예시 (왼쪽: 반납 장소에 붙이는 반납 포스터, 오른쪽: 학생회실에 붙이는 건의함 포스터)

<p><img src="report_images/09_return_poster.png" width="300"> <img src="report_images/10_suggest_poster.png" width="300"></p>

### 휴대폰 반납이 안 될 때
- 휴대폰과 노트북이 **같은 와이파이**인지 확인합니다. 학교 와이파이가 막으면 노트북 핫스팟을 씁니다.
- 처음 실행 때 Windows 방화벽 창에서 **허용**을 눌러야 합니다.
- 아이폰은 설정 → 카메라 → 포맷 → **높은 호환성**으로 바꿉니다.

---

## 4. 사용 기술

| 분류 | 기술 | 쓰인 곳 |
| --- | --- | --- |
| 언어 | Python 3.11 | 전체 |
| GUI | Tkinter, ttk | 화면 전체 (`library_management.py`) |
| DB | SQLite (sqlite3) | 대여 기록·물품·건의 저장 (`rental_core.py`) |
| AI | OpenAI CLIP ViT-B/32, PyTorch | 반납 사진 판정 (`photo_ai.py`) |
| 학습 | numpy (로지스틱 회귀 직접 구현) | 학생회 물품 사진으로 분류기 학습 |
| 영상 처리 | OpenCV, Pillow | QR 포스터 생성·읽기, 사진 색 정보, 촬영 시각(EXIF) (`marker.py`) |
| 웹 | http.server (표준 라이브러리) | 휴대폰 반납·익명 건의 페이지 (`web_return.py`) |
| 엑셀 | zipfile, xml.etree (표준 라이브러리) | 납부자 명단 읽기 (`members.py`) |
| 동시 처리 | threading, queue | 사진 판정 중에도 화면이 멈추지 않게 |
| 테스트 | unittest | 자동 테스트 17개 (`tests/`) |

### 버전 관리
원본 저장소를 fork한 뒤 단계마다 커밋하고 `main`, `develop` 브랜치에 올렸습니다.

![git push](report_images/12_git_push.png)

![GitHub 저장소](report_images/08_github.png)

### 파일 구조
```
Library-Management-System/
├── library_management.py   # 실행 파일 (GUI) — 원본 수정
├── rental_core.py          # DB와 대여 규칙
├── members.py              # 납부자 명단 읽기
├── photo_ai.py             # CLIP 사진 판정·학습
├── inbox.py                # 반납 사진 자동 처리
├── web_return.py           # 휴대폰 반납·건의 웹페이지
├── marker.py               # QR 포스터·QR 읽기·촬영 시각
├── assets/loop_logo.png    # 학생회 로고
├── tests/                  # 자동 테스트
├── requirements.txt
└── LICENSE                 # MIT (원본 저작권 유지)
```

---

## 5. 사용 예시

### 화면: 원본 → 바뀐 화면

| 원본 (도서 대출 관리) | 바뀐 화면 (LOOP 복지물품 대여) |
| --- | --- |
| ![원본 화면](report_images/01_original_ui.png) | ![바뀐 화면](report_images/02_new_ui.png) |

### 반납 사진이 빌린 물품과 다를 때
보조배터리를 빌렸는데 전화기 사진을 올리자 '기타 99%'로 판정해 반납을 보류합니다.

![반납 창: 다른 물건 판정](report_images/04_return_mismatch.png)

### AI 학습·평가 결과
학생회 물품 사진 155장으로 학습해, 처음 보는 시험 사진 47장에서 정확도를 쟀습니다.

![AI 학습·평가 결과](report_images/05_ai_eval.png)

| 방법 | 정확도 |
| --- | --- |
| 설명만 (기본) | 51.1% |
| 설명만 (색 포함) | 78.7% |
| 사진 학습 (CLIP) | 95.7% |
| **사진 학습 (CLIP + 색)** | **97.9%** |

### 휴대폰 반납
QR 없이 찍은 사진이나 다른 물건 사진은 '반납 확인 대기'로 가고, 정상 사진은 자동 반납됩니다.

![휴대폰 반납 확인 대기](report_images/06_phone_pending.png)

![사진 자동 반납 기록](report_images/07_auto_return.png)

### 코드 예시: 대여 규칙 (`rental_core.py` 일부)
```python
def rent(conn, item_type, name, sid, days=None, today=None, item_id=None, member_check=None):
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
    # … 연체 학생 차단 → 남은 물품 하나를 '대여 중'으로 → 대여 기록 저장
```

실행 결과: 명단에 없는 학번으로 대여하면 화면에 *"홍길동(20990000) 학생은 자치회비 납부자 명단에 없어 대여할 수 없습니다"* 가 뜨고 저장되지 않습니다.

### 코드 예시: 반납 사진 판정 (`photo_ai.py` 일부)
```python
def verify(self, path, expected, types, threshold):
    """빌린 물품(expected)과 사진이 같은지 판정."""
    r = self.predict(path, types, expected)
    pred, prob = r["ranked"][0]
    if not self.same(expected, pred):
        verdict = "mismatch"   # 다른 물건 → 확인 대기
    elif prob < threshold:
        verdict = "low"        # 확신도 낮음 → 확인 대기
    else:
        verdict = "match"      # 자동 반납
    return {"verdict": verdict, "pred": pred, "prob": prob, **r}
```

실행 결과: 위 '반납 사진이 빌린 물품과 다를 때' 그림처럼 판정 물품과 확신도가 표시됩니다.

---

## 6. 개발자 정보

| 구분 | 내용 |
| --- | --- |
| 개발자 | 신웅제 |
| GitHub | [20221102-ux](https://github.com/20221102-ux) |
| 과목 | UNIX시스템프로그래밍 기말 미니 캡스톤 (2026-2학기) |
| 원본 제작자 | [Viiddzzz](https://github.com/Viiddzzz) — Library-Management-System (MIT) |
| 참고 | [OpenAI CLIP](https://github.com/openai/CLIP) |

### 라이선스
MIT — 원본 저작권 표시를 유지합니다 (`LICENSE`).
