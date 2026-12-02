"""테스트용 가짜 CLIP: 사진의 평균 색으로 물품을 흉내 낸다 (빨강=우산, 파랑=보조배터리, 초록=충전기, 회색=기타)"""
import numpy as np
from PIL import Image

COLORS = {"umbrella": (1, 0, 0), "power bank": (0, 0, 1), "charging cable": (0, 1, 0),
          "person": (.5, .5, .5), "desk": (.5, .5, .5), "room": (.5, .5, .5), "hand": (.5, .5, .5)}
D = 16


def _vec(rgb, seed=0):
    v = np.zeros(D)
    v[:3] = rgb
    v[3:] = np.random.default_rng(seed).normal(0, 0.05, D - 3)
    return v / np.linalg.norm(v)


class FakeBackend:
    name = "fake"

    def encode_images(self, paths):
        out = []
        for p in paths:
            a = np.asarray(Image.open(p).convert("RGB"), dtype=float).mean((0, 1)) / 255
            out.append(_vec(a, abs(hash(p)) % 1000))
        return np.array(out)

    def encode_texts(self, texts):
        out = []
        for t in texts:
            rgb = next((c for k, c in COLORS.items() if k in t), (.3, .3, .3))
            out.append(_vec(rgb, 7))
        return np.array(out)


def make_photo(path, rgb, noise=20, seed=0):
    rng = np.random.default_rng(seed)
    a = np.clip(np.array(rgb, float)[None, None, :] + rng.normal(0, noise, (32, 32, 3)), 0, 255).astype("uint8")
    Image.fromarray(a).save(path)
