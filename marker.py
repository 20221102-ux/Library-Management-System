"""반납 장소 확인: 반납함 QR 코드와 사진 촬영 시각

반납함에 QR 한 장을 붙인다. 이 QR 에는 반납 웹페이지 주소와 비밀값(토큰)이 들어 있다.
  - 학생이 QR 을 찍으면 반납 웹페이지가 열린다.
  - 학생은 물건과 QR 이 함께 보이게 사진을 찍는다.
  - 프로그램은 사진 속 QR 을 읽어 토큰이 맞으면 "반납함 앞에서 찍은 사진"으로 본다.
집에서 물건만 찍어 올리는 부정 반납을 막기 위한 장치다.

QR 읽기·만들기는 OpenCV(cv2)를 쓴다. 없으면 이 확인만 건너뛴다.
"""
import datetime as dt
import secrets

try:
    import cv2
    import numpy as np
except ImportError:  # pip install opencv-python
    cv2 = None


def available():
    return cv2 is not None


def new_token():
    return secrets.token_hex(4)          # 예: '9f2c41ab'


def qr_url(base_url, token):
    return f"{base_url}/?k={token}"


def make_qr(text, size=600):
    """text 를 담은 QR 이미지(흑백 numpy 배열)"""
    if not cv2:
        raise RuntimeError("OpenCV가 없어 QR을 만들 수 없습니다 (pip install opencv-python)")
    qr = cv2.QRCodeEncoder.create().encode(text)
    return cv2.resize(qr, (size, size), interpolation=cv2.INTER_NEAREST)


RETURN_LINES = ["① QR을 찍어 반납 페이지 열기", "② 물건과 이 QR이 함께 보이게 사진 찍기",
                "③ 학번 입력 후 [반납하기]", "QR이 사진에 없으면 관리자 확인 후 반납됩니다"]
SUGGEST_LINES = ["필요한 물품이 있나요? QR을 찍어 알려 주세요", "이름·학번 없이 익명으로 보낼 수 있어요",
                 "필요한 물품 · 고장·분실 · 기타 건의", "학생회 임원만 확인합니다"]


def save_poster(path, url, title="LOOP 복지물품 반납함", lines=None):
    """인쇄용 QR 그림을 저장 (글자는 Pillow 로 한글 출력). lines: 위 1줄, 아래 2줄, 맨 아래 작은 글씨 1줄"""
    top, b1, b2, note = lines or RETURN_LINES
    from PIL import Image, ImageDraw, ImageFont
    qr = Image.fromarray(make_qr(url, 600)).convert("RGB")
    W, H = 760, 1000
    img = Image.new("RGB", (W, H), "white")
    img.paste(qr, ((W - 600) // 2, 170))
    d = ImageDraw.Draw(img)

    def font(size):
        for name in ("malgunbd.ttf", "malgun.ttf", "NanumGothicBold.ttf", "NotoSansCJK-Bold.ttc"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                pass
        return ImageFont.load_default()

    def center(y, text, size):
        f = font(size)
        w = d.textlength(text, font=f)
        d.text(((W - w) / 2, y), text, fill="black", font=f)

    center(40, title, 44)
    center(105, top, 28)
    center(790, b1, 28)
    center(840, b2, 28)
    center(910, note, 22)
    img.save(path)
    return path


def find_token(image_path, token):
    """사진 속 QR 을 읽어 토큰이 들어 있는지 → True / False / None(확인 불가)"""
    if not cv2:
        return None
    img = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_COLOR)  # 한글 경로 대응
    if img is None:
        return None
    det = cv2.QRCodeDetector()
    h, w = img.shape[:2]
    scale = 1600 / max(h, w)
    tries = [img]
    if scale < 1:                                      # 큰 휴대폰 사진은 줄여서 한 번 더
        tries.append(cv2.resize(img, (int(w * scale), int(h * scale))))
    for im in tries:
        for candidate in (im, cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)):
            try:
                data, _, _ = det.detectAndDecode(candidate)
            except cv2.error:
                data = ""
            if data and f"k={token}" in data and "/suggest" not in data:   # 건의함 QR은 반납 증거가 아님
                return True
    return False


def taken_at(image_path):
    """사진에 저장된 촬영 시각(EXIF). 없으면 None"""
    try:
        from PIL import Image
        with Image.open(image_path) as im:     # 파일을 바로 닫아야 윈도우에서 사진을 옮길 수 있다
            exif = im.getexif()
            raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)   # 촬영 시각 / 수정 시각
        return dt.datetime.strptime(raw, "%Y:%m:%d %H:%M:%S") if raw else None
    except Exception:
        return None
