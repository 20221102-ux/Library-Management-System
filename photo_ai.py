"""반납 사진 판정 (CLIP)

두 가지 방식으로 "이 사진이 어떤 물품인지"와 그 확신도(확률)를 낸다.

1) zero-shot (학습 없음)
   CLIP 은 인터넷 이미지·문장 4억 쌍으로 이미 학습된 모델이다.
   사진과 문장("a photo of an umbrella" …)을 같은 공간의 벡터로 바꿔
   코사인 유사도를 구하고, softmax 로 확률을 만든다.

2) few-shot (우리 물품 사진으로 학습)
   dataset/우산/*.jpg, dataset/보조배터리/*.jpg, dataset/기타/*.jpg … 처럼
   물품별 사진을 모아 두면, CLIP 으로 사진을 벡터로 바꾼 뒤
   그 벡터로 로지스틱 회귀 분류기를 학습한다 (CLIP 자체는 그대로).
   사진의 70%로 학습하고 30%로 시험해 정확도를 잰다.

학습된 분류기가 있으면 2)를, 없으면 1)을 쓴다.

CLIP 이 설치되지 않은 컴퓨터에서도 대여 관리는 되도록, CLIP 은 필요할 때만 불러온다.
"""
import datetime as dt
import hashlib
import json
import os
import random

import numpy as np

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
OTHER = "기타"   # 물품이 아닌 사진(사람, 빈 책상 …)
# 물품이 아닌 사진(사람, 책상, 주변 물건 …)을 '기타'로 보내기 위한 문장.
# zero-shot 은 주어진 보기 중에서만 고르므로, 보기에 없는 물건(예: 전화기)은
# 가장 비슷한 물품으로 잘못 판정된다. 학생회실에 흔한 물건을 보기로 넣어 둔다.
OTHER_PROMPTS = [f"a photo of {x}" for x in [
    "a person", "a hand", "an empty desk", "a room", "a floor", "a wall",
    "a telephone", "a smartphone", "a computer keyboard", "a computer mouse", "a laptop", "a monitor",
    "a cup", "a water bottle", "a book", "a notebook", "a pen", "a bag", "a shoe", "a chair",
    "a box", "a remote control", "a calculator", "a wallet", "a snack"]]
THRESHOLDS = [0.3, 0.5, 0.6, 0.7, 0.8, 0.9]


def is_image(path):
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


class ClipBackend:
    """openai/CLIP ViT-B/32 (CPU). 수업 실습에서 설치한 환경을 그대로 쓴다."""
    name = "CLIP ViT-B/32"

    def __init__(self, device="cpu"):
        import clip
        import torch
        from PIL import Image
        self._clip, self._torch, self._Image = clip, torch, Image
        self.model, self.preprocess = clip.load("ViT-B/32", device=device)
        self.model.eval()

    def _norm(self, x):
        x = x.float().cpu().numpy()
        return x / np.linalg.norm(x, axis=1, keepdims=True)

    def encode_images(self, paths):
        out = []
        with self._torch.no_grad():
            for i in range(0, len(paths), 16):
                batch = self._torch.stack([
                    self.preprocess(self._Image.open(p).convert("RGB")) for p in paths[i:i + 16]])
                out.append(self._norm(self.model.encode_image(batch)))
        return np.concatenate(out) if out else np.zeros((0, 512), np.float32)

    def encode_texts(self, texts):
        with self._torch.no_grad():
            return self._norm(self.model.encode_text(self._clip.tokenize(texts)))


def softmax(z):
    z = z - z.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


COLOR_WEIGHT = 0.5   # CLIP 벡터(길이 1)에 붙일 색 정보의 크기


def color_feats(paths):
    """사진의 색 분포 → 숫자 15개 (CLIP 숫자 옆에 붙여 학습)
    - 색이 뚜렷한 화소(채도·밝기 충분): 색상(Hue)을 12칸으로 나눠 비율 (주황 경광봉 등)
    - 색이 거의 없는 화소: 검정 / 회색 / 흰색 3칸 비율 (검은 우산·충전기 등)
    사진 가장자리는 배경일 때가 많아 가운데 80%만 본다."""
    from PIL import Image
    out = []
    for p in paths:
        with Image.open(p) as im:
            im = im.convert("RGB")
            w, h = im.size
            im = im.crop((w // 10, h // 10, w - w // 10, h - h // 10)).resize((64, 64))
            hsv = np.asarray(im.convert("HSV"), dtype=float).reshape(-1, 3)
        H, S, V = hsv[:, 0], hsv[:, 1], hsv[:, 2]
        chroma = (S > 60) & (V > 60)
        f = np.zeros(15)
        f[:12] = np.histogram(H[chroma], bins=12, range=(0, 256))[0]
        gray = ~chroma
        f[12] = np.sum(gray & (V < 70))
        f[13] = np.sum(gray & (V >= 70) & (V < 190))
        f[14] = np.sum(gray & (V >= 190))
        f = np.sqrt(f / max(f.sum(), 1))           # 비율의 제곱근: 작은 색 영역도 반영
        out.append(f / (np.linalg.norm(f) or 1) * COLOR_WEIGHT)
    return np.array(out)


def train_logreg(X, y, n_classes, l2=1e-3, iters=500, lr=1.0):
    """로지스틱 회귀(소프트맥스 회귀)를 경사하강법으로 학습. X: (n, d) 정규화된 CLIP 벡터"""
    n, d = X.shape
    W = np.zeros((n_classes, d))
    b = np.zeros(n_classes)
    Y = np.eye(n_classes)[y]
    Xs = X * 10.0                       # 정규화 벡터는 값이 작아 스케일을 키워 학습을 빠르게
    for _ in range(iters):
        P = softmax(Xs @ W.T + b)
        G = (P - Y) / n
        W -= lr * (G.T @ Xs + l2 * W)
        b -= lr * G.sum(axis=0)
    return W * 10.0, b                  # 원래 스케일의 X 에 바로 쓸 수 있게 되돌림


class PhotoAI:
    def __init__(self, backend_factory=ClipBackend, model_dir="model"):
        self.backend_factory = backend_factory
        self.backend = None
        self.model_dir = model_dir
        os.makedirs(model_dir, exist_ok=True)
        self.probe = None               # {'W', 'b', 'classes', 'meta'}
        self._cache = {}
        self._load_cache()
        self._load_probe()

    # ---------- 준비 ----------
    def load(self):
        """CLIP 불러오기 (처음 한 번, 몇 초 걸림). 실패하면 예외."""
        if self.backend is None:
            self.backend = self.backend_factory()
        return self

    @property
    def ready(self):
        return self.backend is not None

    def _cache_path(self):
        # v2: 저장 이름을 사진 경로 대신 해시값으로 (윈도우 경로의 \ 와 한글 때문에 이름이 겹치던 문제 수정)
        return os.path.join(self.model_dir, "embeddings_v2.npz")

    def _probe_path(self):
        return os.path.join(self.model_dir, "probe.npz")

    def _load_cache(self):
        try:
            data = np.load(self._cache_path(), allow_pickle=False)
            self._cache = {k: data[k] for k in data.files}
        except (OSError, ValueError):
            self._cache = {}

    def _save_cache(self):
        if self._cache:
            np.savez(self._cache_path(), **self._cache)

    def _load_probe(self):
        try:
            data = np.load(self._probe_path(), allow_pickle=False)
            self.probe = {"W": data["W"], "b": data["b"], "classes": list(data["classes"]),
                          "meta": json.loads(str(data["meta"]))}
        except (OSError, ValueError, KeyError):
            self.probe = None

    def clear_probe(self):
        self.probe = None
        if os.path.exists(self._probe_path()):
            os.remove(self._probe_path())

    # ---------- 벡터 ----------
    @staticmethod
    def _key(path):
        """사진마다 고유한 짧은 이름: 경로·수정시각·크기의 해시 (사진을 고치면 다시 계산)"""
        st = os.stat(path)
        raw = f"{os.path.abspath(path)}|{int(st.st_mtime)}|{st.st_size}"
        return "e" + hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def embed(self, paths, progress=None):
        """사진 → CLIP 벡터. 한 번 계산한 사진은 저장해 두고 다시 쓴다."""
        self.load()
        keys = [self._key(p) for p in paths]
        todo = [(p, k) for p, k in zip(paths, keys) if k not in self._cache]
        for i in range(0, len(todo), 16):
            chunk = todo[i:i + 16]
            vecs = self.backend.encode_images([p for p, _ in chunk])
            for (_, k), v in zip(chunk, vecs):
                self._cache[k] = v.astype(np.float32)
            if progress:
                progress(min(i + 16, len(todo)), len(todo))
        if todo:
            self._save_cache()
        return np.stack([self._cache[k] for k in keys]) if keys else np.zeros((0, 512))

    # ---------- zero-shot ----------
    @staticmethod
    def zero_shot_classes(types):
        """types: {물품 종류: 영어 설명}. 설명이 같은 물품은 한 종류로 묶는다(이름을 '/'로 연결).
        → (종류 이름 목록, 종류별 문장 목록)"""
        by_desc = {}
        for name, desc in types.items():
            desc = (desc or "").strip()
            if desc:
                by_desc.setdefault(desc, []).append(name)
        names = ["/".join(v) for v in by_desc.values()]
        prompts = [[f"a photo of {d}"] for d in by_desc]
        names.append(OTHER)
        prompts.append(OTHER_PROMPTS)
        return names, prompts

    def zero_shot_probs(self, X, types):
        names, prompts = self.zero_shot_classes(types)
        flat = [p for ps in prompts for p in ps]
        T = self.backend.encode_texts(flat)
        P = softmax(100.0 * X @ T.T)
        out, i = np.zeros((len(X), len(names))), 0
        for j, ps in enumerate(prompts):           # 한 종류에 문장이 여러 개면 확률을 더한다
            out[:, j] = P[:, i:i + len(ps)].sum(axis=1)
            i += len(ps)
        return names, out

    # ---------- few-shot ----------
    def probe_features(self):
        return self.probe["meta"].get("features", "clip") if self.probe else "clip"

    def probe_probs(self, X, paths=None):
        if self.probe_features() == "clip+color":     # 색 정보도 붙여서 학습한 분류기
            X = np.hstack([X, color_feats(paths)])
        return self.probe["classes"], softmax(X @ self.probe["W"].T + self.probe["b"])

    def mode_for(self, expected=None):
        if self.probe and (expected is None or any(expected in c.split("/") for c in self.probe["classes"])):
            return "few-shot"
        return "zero-shot"

    # ---------- 판정 ----------
    def predict(self, path, types, expected=None):
        """→ {'mode', 'ranked': [(종류, 확률) …]}"""
        X = self.embed([path])
        mode = self.mode_for(expected)
        names, P = self.probe_probs(X, [path]) if mode == "few-shot" else self.zero_shot_probs(X, types)
        ranked = sorted(zip(names, P[0].tolist()), key=lambda x: -x[1])
        return {"mode": mode, "ranked": ranked}

    @staticmethod
    def same(expected, label):
        return expected in label.split("/")

    def verify(self, path, expected, types, threshold):
        """빌린 물품(expected)과 사진이 같은지 판정.
        → {'verdict': 'match'|'mismatch'|'low', 'pred', 'prob', 'mode', 'ranked'}"""
        r = self.predict(path, types, expected)
        pred, prob = r["ranked"][0]
        if not self.same(expected, pred):
            verdict = "mismatch"
        elif prob < threshold:
            verdict = "low"
        else:
            verdict = "match"
        return {"verdict": verdict, "pred": pred, "prob": prob, **r}

    # ---------- 학습·평가 ----------
    @staticmethod
    def scan_dataset(dataset_dir):
        """dataset/종류/사진 → {종류: [사진 경로 …]}"""
        data = {}
        if not os.path.isdir(dataset_dir):
            return data
        for label in sorted(os.listdir(dataset_dir)):
            folder = os.path.join(dataset_dir, label)
            if os.path.isdir(folder):
                files = sorted(os.path.join(folder, f) for f in os.listdir(folder) if is_image(f))
                if files:
                    data[label] = files
        return data

    @staticmethod
    def split(data, test_ratio=0.3, seed=0):
        """종류마다 같은 비율로 나눈다 (층화 분할). 시험 사진은 학습에 쓰지 않는다."""
        rng = random.Random(seed)
        train, test = [], []
        for label, files in data.items():
            files = files[:]
            rng.shuffle(files)
            n_test = max(1, round(len(files) * test_ratio)) if len(files) >= 2 else 0
            test += [(f, label) for f in files[:n_test]]
            train += [(f, label) for f in files[n_test:]]
        return train, test

    @staticmethod
    def evaluate(truth, preds, probs, labels):
        """정확도, 종류별 정확도, 혼동 행렬, 기준값별 자동승인·보류·오승인 비율"""
        n = len(truth)
        ok = [PhotoAI.same(t, p) if "/" in p else t == p for t, p in zip(truth, preds)]
        per = {}
        for t, o in zip(truth, ok):
            a = per.setdefault(t, [0, 0])
            a[0] += o
            a[1] += 1
        idx = {l: i for i, l in enumerate(labels)}
        cm = [[0] * len(labels) for _ in labels]
        for t, p in zip(truth, preds):
            row = next((idx[l] for l in labels if l == t or PhotoAI.same(t, l)), None)
            if row is not None and p in idx:
                cm[row][idx[p]] += 1
        table = []
        for th in THRESHOLDS:
            auto = sum(1 for o, pr in zip(ok, probs) if o and pr >= th)
            wrong = sum(1 for o, pr in zip(ok, probs) if not o and pr >= th)
            table.append({"threshold": th, "auto": auto / n if n else 0,
                          "hold": sum(1 for pr in probs if pr < th) / n if n else 0,
                          "false": wrong / n if n else 0})
        return {"n": n, "accuracy": sum(ok) / n if n else 0,
                "per_class": {k: v[0] / v[1] for k, v in per.items()},
                "per_class_n": {k: v[1] for k, v in per.items()},
                "labels": labels, "confusion": cm, "thresholds": table}

    def train(self, dataset_dir, types, test_ratio=0.3, seed=0, progress=None):
        """학습·평가 후 분류기를 저장하고 보고서(dict)를 돌려준다."""
        data = self.scan_dataset(dataset_dir)
        if len(data) < 2:
            raise ValueError(f"'{dataset_dir}' 에 물품별 폴더가 2개 이상 필요합니다 (예: dataset/우산, dataset/기타)")
        small = [k for k, v in data.items() if len(v) < 5]
        train, test = self.split(data, test_ratio, seed)
        labels = list(data.keys())
        all_paths = [f for f, _ in train + test]
        X_all = self.embed(all_paths, progress)
        pos = {p: i for i, p in enumerate(all_paths)}
        Xtr = X_all[[pos[f] for f, _ in train]]
        Xte = X_all[[pos[f] for f, _ in test]]
        ytr = np.array([labels.index(l) for _, l in train])
        truth = [l for _, l in test]

        # 1) zero-shot 시험 (학습 없음)
        zs_types = {k: v for k, v in types.items() if v}
        zs_names, zsP = self.zero_shot_probs(Xte, zs_types)
        zs_pred = [zs_names[i] for i in zsP.argmax(1)]
        zs = self.evaluate(truth, zs_pred, zsP.max(1).tolist(), zs_names)

        # 2) few-shot: 학습 사진으로 분류기 학습 → 시험 사진으로 평가
        #    (가) CLIP 숫자만   (나) CLIP 숫자 + 색 분포  두 가지를 비교한다
        C_all = color_feats(all_paths)
        Ctr = C_all[[pos[f] for f, _ in train]]
        Cte = C_all[[pos[f] for f, _ in test]]

        def fit_eval(Xa, Xb):
            W, b = train_logreg(Xa, ytr, len(labels))
            P = softmax(Xb @ W.T + b)
            return self.evaluate(truth, [labels[i] for i in P.argmax(1)], P.max(1).tolist(), labels)

        fs_clip = fit_eval(Xtr, Xte)
        fs_color = fit_eval(np.hstack([Xtr, Ctr]), np.hstack([Xte, Cte]))
        use_color = fs_color["accuracy"] > fs_clip["accuracy"]   # 더 정확할 때만 색 정보 사용
        fs = fs_color if use_color else fs_clip
        features = "clip+color" if use_color else "clip"

        # 최종 분류기는 모든 사진으로 다시 학습해 저장
        y_all = np.array([labels.index(l) for _, l in train + test])
        W, b = train_logreg(np.hstack([X_all, C_all]) if use_color else X_all, y_all, len(labels))
        meta = {"trained": dt.datetime.now().isoformat(timespec="seconds"),
                "n_images": len(all_paths), "per_class": {k: len(v) for k, v in data.items()},
                "test_accuracy": fs["accuracy"], "zero_shot_accuracy": zs["accuracy"],
                "features": features, "clip_accuracy": fs_clip["accuracy"], "color_accuracy": fs_color["accuracy"]}
        np.savez(self._probe_path(), W=W, b=b, classes=np.array(labels), meta=json.dumps(meta, ensure_ascii=False))
        self._load_probe()
        return {"zero_shot": zs, "few_shot": fs, "few_shot_clip": fs_clip, "few_shot_color": fs_color,
                "features": features, "n_train": len(train), "n_test": len(test),
                "classes": labels, "small": small, "meta": meta,
                "missing_prompt": [k for k in labels if k != OTHER and not types.get(k)]}


def report_text(rep):
    """학습·평가 보고서를 화면에 보여줄 글로"""
    zs, fs = rep["zero_shot"], rep["few_shot"]
    L = [f"사진 {rep['n_train'] + rep['n_test']}장 (학습 {rep['n_train']} / 시험 {rep['n_test']}), "
         f"종류: {', '.join(rep['classes'])}", ""]
    L.append(f"■ 정확도 (시험 사진 {fs['n']}장)")
    fc, fk = rep["few_shot_clip"], rep["few_shot_color"]
    used = "CLIP + 색 정보" if rep["features"] == "clip+color" else "CLIP만"
    L.append(f"  zero-shot (학습 없음)            {zs['accuracy'] * 100:5.1f}%")
    L.append(f"  few-shot (우리 사진, CLIP만)     {fc['accuracy'] * 100:5.1f}%")
    L.append(f"  few-shot (우리 사진, CLIP + 색)  {fk['accuracy'] * 100:5.1f}%")
    L.append(f"  → 저장해서 쓰는 방식: {used}")
    L.append("")
    L.append("■ 종류별 정확도          zero-shot    CLIP만   CLIP+색")

    def cell(d, k):
        v = d["per_class"].get(k)
        return "-" if v is None else f"{v * 100:5.1f}%"
    for k in rep["classes"]:
        n = fs["per_class_n"].get(k, 0)
        L.append(f"  {k:<14} ({n:2d}장)  {cell(zs, k):>8}  {cell(fc, k):>8}  {cell(fk, k):>8}")
    L.append("")
    L.append(f"■ 혼동 행렬 (few-shot {used}, 행 = 실제, 열 = 예측)")
    labels = fs["labels"]
    L.append("  " + " " * 14 + "".join(f"[{i + 1}]".rjust(5) for i in range(len(labels))))
    for i, row in enumerate(fs["confusion"]):
        L.append(f"  [{i + 1}] {labels[i]:<10}" + "".join(str(c).rjust(5) for c in row))
    L.append("")
    L.append(f"■ 기준값별 결과 (few-shot {used})   자동 반납   확인 대기   오승인")
    for t in fs["thresholds"]:
        L.append(f"  기준 {t['threshold']:.1f}               {t['auto'] * 100:6.1f}%    "
                 f"{t['hold'] * 100:6.1f}%   {t['false'] * 100:5.1f}%")
    L.append("  * 오승인: 다른 물건인데 확신도가 기준 이상인 경우. 실제 반납에서는 빌린 물품과")
    L.append("    다르면 확인 대기로 넘어가므로, 오승인이 0%에 가까운 가장 낮은 기준을 고르면 된다.")
    if rep["small"]:
        L.append(f"\n※ 사진이 5장 미만인 종류: {', '.join(rep['small'])} (20장 이상 권장)")
    if rep["missing_prompt"]:
        L.append(f"※ 영어 설명이 없어 zero-shot 에서 빠진 종류: {', '.join(rep['missing_prompt'])}")
    return "\n".join(L)
