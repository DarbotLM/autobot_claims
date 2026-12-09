"""Render a narrated 1080p status video for each claim in docs/claims.csv.

    python a2swe/pipeline/render.py --claims '["SAMPLE-1001"]' --force --out .pipeline/out
    python a2swe/pipeline/render.py --claims '["changed"]' --out .pipeline/out

Writes <out>/videos/<claim>.mp4 (what the Studio tab plays), <claim>.json (the script, voice and
source commit behind it) and <claim>.jpg (a poster), then <out>/render.json listing the claims done.
Narration is Kokoro (kokoro-onnx), one clip per sentence so captions follow the voice exactly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claims as C  # noqa: E402

RENDERER = "autobot-status-video/1"
W, H, FPS, SR = 1920, 1080, 30, 24000
CACHE = Path(os.environ.get("AUTOBOT_CACHE", C.ROOT / ".pipeline" / "cache"))
MODEL = Path(os.environ.get("KOKORO_MODEL", CACHE / "kokoro-v1.0.onnx"))
VOICES = Path(os.environ.get("KOKORO_VOICES", CACHE / "voices-v1.0.bin"))
VOICE = os.environ.get("KOKORO_VOICE", "af_heart")

INK = (241, 245, 249)
SOFT = (203, 213, 225)
MUTED = (148, 163, 184)
SKY = (125, 211, 252)
BLUE = (59, 130, 246)
TEAL = (45, 212, 191)
VIOLET = (139, 92, 246)
AMBER = (251, 191, 36)
LEFT, RIGHT_X, RIGHT_W = 120, 980, 820


# ---------------------------------------------------------------- drawing kit

def geist_file() -> Path:
    target = CACHE / "Geist-Variable.ttf"
    if not target.exists():
        from fontTools.ttLib import TTFont
        source = next((C.ROOT / "docs" / "assets").glob("geist-latin-wght-normal-*.woff2"))
        CACHE.mkdir(parents=True, exist_ok=True)
        font = TTFont(str(source))
        font.flavor = None
        font.save(str(target))
    return target


@lru_cache(maxsize=None)
def font(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    face = ImageFont.truetype(str(geist_file()), size)
    face.set_variation_by_axes([weight])
    return face


def rgba(color: tuple[int, int, int], alpha: float = 1.0) -> tuple[int, int, int, int]:
    return (*color, round(255 * alpha))


def wrap(text: str, face: ImageFont.FreeTypeFont, width: int, max_lines: int = 99) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words, line = paragraph.split(), ""
        for word in words:
            trial = f"{line} {word}".strip()
            if face.getlength(trial) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and face.getlength(lines[-1] + "...") > width:
            lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
        lines[-1] = lines[-1].rstrip(" ,.;:") + "..."
    return lines


def text_image(text: str, size: int, weight: int, color, width: int, max_lines: int = 99,
               leading: float = 1.25, tracking: float = 0.0) -> np.ndarray:
    face = font(size, weight)
    lines = wrap(text, face, width, max_lines) if not tracking else [text]
    ascent, descent = face.getmetrics()
    step = round(size * leading)
    canvas = Image.new("RGBA", (width + 8, step * (len(lines) - 1) + ascent + descent + 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    fill = color if len(color) == 4 else rgba(color)
    for i, line in enumerate(lines):
        if tracking:
            x = 0.0
            for ch in line:
                draw.text((x, i * step), ch, font=face, fill=fill)
                x += face.getlength(ch) + tracking
        else:
            draw.text((0, i * step), line, font=face, fill=fill)
    return trim(np.asarray(canvas))


def trim(img: np.ndarray) -> np.ndarray:
    alpha = img[..., 3]
    ys, xs = np.nonzero(alpha)
    if len(xs) == 0:
        return img[:1, :1]
    return img[: ys.max() + 2, : xs.max() + 2]


def supersampled(width: int, height: int, paint: Callable[[ImageDraw.ImageDraw, int], None],
                 scale: int = 3) -> Image.Image:
    big = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    paint(ImageDraw.Draw(big), scale)
    return big.resize((width, height), Image.LANCZOS)


def panel(width: int, height: int, radius: int = 22, fill=(255, 255, 255, 13),
          border=(255, 255, 255, 30)) -> Image.Image:
    def paint(draw: ImageDraw.ImageDraw, s: int) -> None:
        draw.rounded_rectangle((0, 0, width * s - 1, height * s - 1), radius * s, fill=fill,
                               outline=border, width=max(1, s))
    return supersampled(width, height, paint)


def paste(base: Image.Image, img: np.ndarray | Image.Image, x: int, y: int) -> None:
    layer = img if isinstance(img, Image.Image) else Image.fromarray(img)
    base.alpha_composite(layer, (x, y))


def fact_card(label: str, value: str, width: int, value_size: int = 34, max_lines: int = 2,
              pad: int = 30) -> np.ndarray:
    label_img = text_image(label.upper(), 18 if pad >= 26 else 16, 600, MUTED, width - 56, tracking=1.6)
    value_img = text_image(value, value_size, 560, INK, width - 56, max_lines, leading=1.22)
    height = pad + label_img.shape[0] + (14 if pad >= 26 else 10) + value_img.shape[0] + pad
    card = panel(width, height)
    paste(card, label_img, 28, pad)
    paste(card, value_img, 28, height - pad - value_img.shape[0])
    return np.asarray(card)


def chip(text: str, color=SKY, filled: bool = False) -> np.ndarray:
    label = text_image(text, 24, 560, (8, 13, 28) if filled else color, 900)
    width, height = label.shape[1] + 44, 48
    fill = rgba(color, 0.95) if filled else rgba(color, 0.10)
    pill = panel(width, height, radius=24, fill=fill, border=rgba(color, 0.55 if not filled else 0.0))
    paste(pill, label, 22, (height - label.shape[0]) // 2 + 1)
    return np.asarray(pill)


def glow_disc(size: int, color, strength: float = 1.0) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    r = np.hypot(xx - size / 2, yy - size / 2) / (size / 2)
    alpha = np.clip(1 - r, 0, 1) ** 2.2 * 255 * strength
    out = np.zeros((size, size, 4), np.uint8)
    out[..., :3] = color
    out[..., 3] = alpha.astype(np.uint8)
    return out


# --------------------------------------------------------------- background

@lru_cache(maxsize=1)
def backdrop() -> np.ndarray:
    pad_w, pad_h = W + 260, H + 200
    yy, xx = np.mgrid[0:pad_h, 0:pad_w].astype(np.float32)
    t = yy / pad_h
    base = np.stack([6 + 6 * t, 10 + 8 * t, 24 + 18 * t], axis=-1)
    for cx, cy, radius, color, power in ((0.18, 0.12, 0.55, BLUE, 0.34), (0.88, 0.78, 0.6, TEAL, 0.16),
                                         (0.72, 0.05, 0.45, VIOLET, 0.18), (0.40, 1.05, 0.5, BLUE, 0.14)):
        d = np.hypot((xx / pad_w - cx) * 1.7, yy / pad_h - cy) / radius
        weight = np.clip(1 - d, 0, 1) ** 2 * power
        base += weight[..., None] * (np.array(color, np.float32) - base * 0.4)
    grid = ((xx % 64 < 1.2) | (yy % 64 < 1.2)).astype(np.float32)
    fade = np.clip(1 - np.hypot(xx / pad_w - 0.75, yy / pad_h - 0.4) * 1.6, 0, 1)
    base += grid[..., None] * fade[..., None] * 9
    grain = np.random.default_rng(7).normal(0, 1.4, base.shape[:2])[..., None]
    return np.clip(base + grain, 0, 255).astype(np.uint8)


def background(t: float) -> np.ndarray:
    # Held still: a fixed grain hides gradient banding and stays cheap to encode.
    return backdrop()[100:100 + H, 130:130 + W].copy()


def blend(frame: np.ndarray, img: np.ndarray, x: int, y: int, mult: float = 1.0) -> None:
    if mult <= 0.003:
        return
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x0 >= x1 or y0 >= y1:
        return
    src = img[y0 - y:y1 - y, x0 - x:x1 - x]
    alpha = src[..., 3:4].astype(np.float32) * (mult / 255.0)
    region = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = (region + (src[..., :3].astype(np.float32) - region) * alpha).astype(np.uint8)


def ease(p: float) -> float:
    p = min(max(p, 0.0), 1.0)
    return 1 - (1 - p) ** 3


# ------------------------------------------------------------------- scenes

@dataclass
class Element:
    img: np.ndarray
    x: int
    y: int
    delay: float = 0.0
    rise: int = 26
    pulse: float = 0.0
    frames: list[np.ndarray] | None = None
    frame_span: float = 1.2

    def draw(self, frame: np.ndarray, t: float, fade: float) -> None:
        p = ease((t - self.delay) / 0.7)
        mult = p * fade
        if self.pulse:
            mult *= 1 - self.pulse + self.pulse * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 2.4))
        img = self.img
        if self.frames:
            index = min(len(self.frames) - 1, int(ease((t - self.delay) / self.frame_span) * (len(self.frames) - 1)))
            img = self.frames[max(index, 0)]
        blend(frame, img, self.x, self.y + round(self.rise * (1 - p)), mult)


@dataclass
class Scene:
    sid: str
    title: str
    narration: str
    elements: list[Element] = field(default_factory=list)
    sentences: list[str] = field(default_factory=list)
    clips: list[np.ndarray] = field(default_factory=list)
    starts: list[float] = field(default_factory=list)
    duration: float = 4.0
    captions: list[np.ndarray] = field(default_factory=list)


def headline_block(scene_index: int, total: int, title: str, headline: str, subline: str | None) -> list[Element]:
    eyebrow = text_image(f"{scene_index:02d} / {total:02d}    {title.upper()}", 22, 620, SKY, 760, tracking=2.4)
    head = text_image(headline, 74, 640, INK, 760, max_lines=3, leading=1.08)
    out = [Element(eyebrow, LEFT, 214, 0.05), Element(head, LEFT, 262, 0.15)]
    if subline:
        sub = text_image(subline, 32, 420, SOFT, 760, max_lines=2, leading=1.3)
        out.append(Element(sub, LEFT, 262 + head.shape[0] + 26, 0.3))
    return out


def stack_cards(cards: list[tuple[str, str]], x: int, y: int, width: int, bottom: int,
                delay: float = 0.35, gap: int = 16, value_size: int = 34, pad: int = 30) -> list[Element]:
    out, cursor = [], y
    for i, (label, value) in enumerate(cards):
        card = fact_card(label, value, width, value_size, pad=pad)
        if cursor + card.shape[0] > bottom:
            break
        out.append(Element(card, x, cursor, delay + 0.12 * i))
        cursor += card.shape[0] + gap
    return out


def grid_cards(cards: list[tuple[str, str]], x: int, y: int, width: int, delay: float = 0.4,
               value_size: int = 32) -> list[Element]:
    col_w = (width - 20) // 2
    out, heights = [], [y, y]
    for i, (label, value) in enumerate(cards):
        col = i % 2
        card = fact_card(label, value, col_w, value_size)
        out.append(Element(card, x + col * (col_w + 20), heights[col], delay + 0.1 * i))
        heights[col] += card.shape[0] + 20
    return out


def car_diagram(impact: str | None) -> tuple[np.ndarray, np.ndarray | None]:
    """Top view of a car, front at the top, with the hit area as a separate glow layer."""
    cw, ch = 300, 560
    body = (60, 40, 240, 520)

    def paint_car(draw: ImageDraw.ImageDraw, s: int) -> None:
        def box(rect):
            return tuple(v * s for v in rect)
        for wheel in ((44, 104, 66, 176), (234, 104, 256, 176), (44, 384, 66, 456), (234, 384, 256, 456)):
            draw.rounded_rectangle(box(wheel), 8 * s, fill=(30, 41, 59, 255))
        draw.rounded_rectangle(box(body), 70 * s, fill=(30, 41, 59, 235), outline=rgba(SOFT, 0.55), width=2 * s)
        draw.rounded_rectangle(box((84, 76, 216, 150)), 30 * s, outline=rgba(MUTED, 0.35), width=s)
        draw.polygon([(88 * s, 176 * s), (212 * s, 176 * s), (196 * s, 232 * s), (104 * s, 232 * s)],
                     fill=rgba(SKY, 0.16), outline=rgba(SKY, 0.45))
        draw.rounded_rectangle(box((106, 238, 194, 376)), 18 * s, fill=(15, 23, 42, 200), outline=rgba(MUTED, 0.35), width=s)
        draw.polygon([(104 * s, 384 * s), (196 * s, 384 * s), (206 * s, 430 * s), (94 * s, 430 * s)],
                     fill=rgba(SKY, 0.14), outline=rgba(SKY, 0.4))
        draw.rounded_rectangle(box((40, 196, 60, 214)), 4 * s, fill=(51, 65, 85, 255))
        draw.rounded_rectangle(box((240, 196, 260, 214)), 4 * s, fill=(51, 65, 85, 255))

    car = supersampled(cw, ch, paint_car)
    zones = {
        "Front": [(60, 40, 240, 150)], "Rear": [(60, 420, 240, 520)],
        "Driver side": [(52, 120, 104, 440)], "Passenger side": [(196, 120, 248, 440)],
        "Roof": [(106, 238, 194, 376)], "Glass": [(88, 176, 212, 232), (94, 384, 206, 430)],
        "Multiple areas": [(60, 40, 240, 150), (52, 120, 104, 440), (196, 120, 248, 440)],
    }
    rects = zones.get(impact or "")
    if not rects:
        return np.asarray(car), None

    mask = Image.new("L", (cw, ch), 0)
    md = ImageDraw.Draw(mask)
    for rect in rects:
        md.rounded_rectangle(rect, 26, fill=255)
    clip = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(clip).rounded_rectangle(body, 70, fill=255)
    inside = Image.fromarray(np.minimum(np.asarray(mask), np.asarray(clip)))
    glow_alpha = inside.filter(ImageFilter.GaussianBlur(22))
    edge = inside.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(1))
    core = (np.asarray(inside).astype(np.float32) * 0.34 + np.asarray(glow_alpha).astype(np.float32) * 0.7
            + np.asarray(edge).astype(np.float32) * 1.6)
    layer = np.zeros((ch, cw, 4), np.uint8)
    layer[..., :3] = AMBER
    layer[..., 3] = np.clip(core, 0, 255).astype(np.uint8)
    return np.asarray(car), layer


def stage_track(current: int | None, width: int, highlight_next: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Six stages along a line. Returns the track and a glow image centred on the focus stage."""
    height = 120
    index = C.STAGES.index(current) if current is not None else -1
    focus = index + 1 if highlight_next and index + 1 < len(C.STAGES) else index
    step = (width - 80) / (len(C.STAGES) - 1)

    def paint(draw: ImageDraw.ImageDraw, s: int) -> None:
        y = 30 * s
        draw.line((40 * s, y, (width - 40) * s, y), fill=rgba(MUTED, 0.35), width=3 * s)
        if index > 0:
            draw.line((40 * s, y, (40 + step * index) * s, y), fill=rgba(SKY), width=4 * s)
        for i in range(len(C.STAGES)):
            cx = (40 + step * i) * s
            r = (13 if i == focus else 10) * s
            if i < index or (i == index and not highlight_next):
                draw.ellipse((cx - r, y - r, cx + r, y + r), fill=rgba(SKY))
            elif i == index:
                draw.ellipse((cx - r, y - r, cx + r, y + r), fill=rgba(SKY, 0.6))
            else:
                draw.ellipse((cx - r, y - r, cx + r, y + r), fill=(15, 23, 42, 255),
                             outline=rgba(AMBER if i == focus else MUTED, 0.9 if i == focus else 0.55), width=3 * s)

    track = supersampled(width, height, paint)
    for i, stage in enumerate(C.STAGES):
        label = text_image(C.STAGE[stage], 22, 640 if i == focus else 430,
                           INK if i == focus else MUTED, 200)
        cx = round(40 + step * i)
        paste(track, label, max(0, min(width - label.shape[1], cx - label.shape[1] // 2)), 58)
    glow = glow_disc(120, AMBER if highlight_next else SKY, 0.85)
    gx = round(40 + step * max(focus, 0)) - 60
    return np.asarray(track), (glow, gx) if focus >= 0 else (glow, -999)


def build_scene(spec: dict, record: dict, index: int, total: int) -> Scene:
    sid, title, narration = spec.get("id", ""), spec.get("title", ""), spec.get("narration", "")
    scene = Scene(sid, title, narration)
    facts = [(f["label"], f["value"]) for f in spec.get("facts", []) if f.get("value")]
    stage = C.stage_of(record)
    els: list[Element] = []
    top = 214

    if sid == "claim":
        subline_bits = [b for b in (C.display(record, "autobot_claim_type"),
                                    C.display(record, "autobot_reporting_channel")) if b]
        sub = " claim, reported by ".join(subline_bits[:2]).lower().capitalize() if len(subline_bits) == 2 else (
            subline_bits[0] if subline_bits else None)
        els += headline_block(index, total, title, str(record.get("autobot_name") or C.claim_number(record)), sub)
        chips = [chip(C.STAGE[stage], SKY, filled=True)] if stage is not None else []
        if record.get("autobot_rental_needed") is True:
            chips.append(chip("Needs a rental", AMBER))
        if record.get("autobot_injuries_reported") is True:
            chips.append(chip("Injuries reported", AMBER))
        x = RIGHT_X
        for i, c in enumerate(chips):
            els.append(Element(c, x, top, 0.3 + 0.08 * i))
            x += c.shape[1] + 14
        els += stack_cards(facts, RIGHT_X, top + 76, RIGHT_W, 930, value_size=38)

    elif sid == "loss":
        loss = C.display(record, "autobot_loss_category") or "Loss"
        when = C.format_date(record.get("autobot_date_of_loss")) if record.get("autobot_date_of_loss") else None
        els += headline_block(index, total, title, f"{loss}{' on ' + when if when else ''}",
                              C.display(record, "autobot_loss_location"))
        impact = C.display(record, "autobot_point_of_impact")
        car, hit = car_diagram(impact)
        els.append(Element(car, RIGHT_X, top + 6, 0.3))
        if hit is not None:
            els.append(Element(hit, RIGHT_X, top + 6, 0.8, pulse=0.45))
        caption = text_image("FRONT", 16, 600, MUTED, 120, tracking=2.0)
        els.append(Element(caption, RIGHT_X + 150 - caption.shape[1] // 2, top - 22, 0.35))
        story = str(record.get("autobot_description") or "").strip()
        bottom = 930
        if story:
            quote = text_image(f"\u201c{story}\u201d", 24, 400, SOFT, RIGHT_W - 56, max_lines=3, leading=1.4)
            card = panel(RIGHT_W, quote.shape[0] + 48)
            paste(card, quote, 28, 24)
            bottom = 930 - card.size[1]
            els.append(Element(np.asarray(card), RIGHT_X, bottom, 0.9))
            bottom -= 20
        els += stack_cards(facts, RIGHT_X + 340, top - 10, RIGHT_W - 340, bottom, gap=10, value_size=25, pad=16)

    elif sid == "standing":
        if stage is None:
            head, sub = "No stage yet", None
        elif stage == C.CLOSED:
            outcome = C.display(record, "autobot_resolved_state")
            head, sub = "Closed", f"Outcome: {outcome}" if outcome else None
        else:
            head, sub = C.STAGE[stage], f"Step {C.STAGES.index(stage) + 1} of {len(C.STAGES)}"
        els += headline_block(index, total, title, head, sub)
        track, (glow, gx) = stage_track(stage, RIGHT_W)
        els.append(Element(glow, RIGHT_X + gx, top - 30, 0.6, pulse=0.5))
        els.append(Element(track, RIGHT_X, top, 0.3))
        els += grid_cards([f for f in facts if f[0] != "Stage"], RIGHT_X, top + 150, RIGHT_W)

    elif sid == "money":
        amounts = [(label, value) for label, value in facts]
        main = next((v for l, v in amounts if l == "Amount asked for"), amounts[0][1] if amounts else None)
        els += headline_block(index, total, title, f"${main}" if main else "No amounts yet",
                              "Amount asked for" if main and any(l == "Amount asked for" for l, _ in amounts)
                              else (None if not amounts else amounts[0][0]))
        col_w = (RIGHT_W - 20) // 2
        for i, (label, value) in enumerate(amounts[:4]):
            try:
                target = float(value.replace(",", ""))
            except ValueError:
                target = None
            frames = None
            if target is not None:
                frames = [money_card(label, f"${C.format_money(target * ease(k / 23))}", col_w) for k in range(24)]
            card = frames[-1] if frames else money_card(label, value, col_w)
            els.append(Element(card, RIGHT_X + (i % 2) * (col_w + 20), top + (i // 2) * 230, 0.35 + 0.1 * i,
                               frames=frames))
        if not amounts:
            els += stack_cards([("Money", "No amounts are on file yet.")], RIGHT_X, top, RIGHT_W, 930)

    elif sid == "next":
        upcoming = C.next_stage(stage)
        if stage is None:
            head = "Set a stage"
        elif upcoming is None:
            head = "Claim closed"
        else:
            head = f"Next: {C.STAGE[upcoming]}"
        flags = [f[1] for f in facts]
        els += headline_block(index, total, title, head,
                              f"{len(flags)} {'item needs' if len(flags) == 1 else 'items need'} attention"
                              if flags else "Nothing is flagged for attention")
        track, (glow, gx) = stage_track(stage, RIGHT_W, highlight_next=True)
        els.append(Element(glow, RIGHT_X + gx, top - 30, 0.6, pulse=0.6))
        els.append(Element(track, RIGHT_X, top, 0.3))
        y = top + 160
        for i, flag in enumerate(flags or ["Nothing needs a look right now."]):
            c = chip(flag, AMBER if flags else TEAL)
            els.append(Element(c, RIGHT_X, y, 0.45 + 0.1 * i))
            y += c.shape[0] + 14

    else:
        els += headline_block(index, total, title, title, None)
        els += stack_cards(facts, RIGHT_X, top, RIGHT_W, 930)

    scene.elements = els
    return scene


def money_card(label: str, value: str, width: int) -> np.ndarray:
    label_img = text_image(label.upper(), 18, 600, MUTED, width - 56, tracking=1.6)
    value_img = text_image(value, 56, 600, INK, width - 56, 1)
    card = panel(width, 210)
    paste(card, label_img, 28, 34)
    paste(card, value_img, 28, 34 + label_img.shape[0] + 34)
    return np.asarray(card)


# -------------------------------------------------------------------- voice

def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z$])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def spoken(text: str) -> str:
    def digits(match: re.Match) -> str:
        letters, number = match.group(1), match.group(2)
        word = " ".join(letters) if len(letters) <= 3 else letters.capitalize()
        return f"{word} {' '.join(number) if len(number) >= 4 else number}"
    text = re.sub(r"\b([A-Z]{1,12})-(\d+)\b", digits, text)
    text = re.sub(r"\$?(\d{1,3}(?:,\d{3})*)\.00\b", r"\1 dollars", text)
    text = re.sub(r"\$?(\d{1,3}(?:,\d{3})*)\.(\d{2})\b", r"\1 dollars and \2 cents", text)
    return text.replace(";", ",")


class Voice:
    def __init__(self) -> None:
        from kokoro_onnx import Kokoro
        self.engine = Kokoro(str(MODEL), str(VOICES))

    def say(self, text: str) -> np.ndarray:
        key = hashlib.sha256(f"{VOICE}|{text}".encode()).hexdigest()[:20]
        cached = CACHE / "speech" / f"{key}.wav"
        if cached.exists():
            audio, _ = sf.read(cached, dtype="float32")
            return audio
        audio, rate = self.engine.create(spoken(text), voice=VOICE, speed=1.0, lang="en-us")
        if rate != SR:
            raise RuntimeError(f"Kokoro returned {rate} Hz audio; expected {SR}.")
        audio = np.asarray(audio, np.float32)
        level = np.abs(audio)
        voiced = np.nonzero(level > 0.01)[0]
        if len(voiced):
            audio = audio[max(0, voiced[0] - 600): voiced[-1] + 2400]
        cached.parent.mkdir(parents=True, exist_ok=True)
        sf.write(cached, audio, SR)
        return audio


# ------------------------------------------------------------------- render

def caption_image(text: str) -> np.ndarray:
    text = re.sub(r"(?<![\d$.,])(\d{1,3}(?:,\d{3})*\.\d{2})\b", r"$\1", text)
    return text_image(text, 36, 470, INK, 760, max_lines=4, leading=1.32)


def chrome(number: str) -> list[tuple[np.ndarray, int, int]]:
    def paint(draw: ImageDraw.ImageDraw, s: int) -> None:
        draw.rounded_rectangle((0, 0, 44 * s - 1, 44 * s - 1), 12 * s, fill=rgba(BLUE))
        draw.rounded_rectangle((9 * s, 17 * s, 35 * s, 29 * s), 5 * s, fill=(255, 255, 255, 240))
        draw.rounded_rectangle((14 * s, 11 * s, 30 * s, 20 * s), 4 * s, fill=(255, 255, 255, 240))
        draw.ellipse((12 * s, 26 * s, 19 * s, 33 * s), fill=rgba(BLUE))
        draw.ellipse((25 * s, 26 * s, 32 * s, 33 * s), fill=rgba(BLUE))
    mark = np.asarray(supersampled(44, 44, paint))
    brand = text_image("Autobot Claims", 28, 640, INK, 400)
    tag = text_image("Status update", 28, 400, MUTED, 400)
    claim_chip = chip(number, SKY)
    return [(mark, LEFT, 70), (brand, LEFT + 60, 76), (tag, LEFT + 70 + brand.shape[1], 76),
            (claim_chip, W - LEFT - claim_chip.shape[1], 68)]


def end_card(number: str, revision: int, commit: str, rendered: str) -> list[Element]:
    title = text_image("Autobot Claims", 72, 660, INK, 1200)
    line = text_image(f"{number}  \u00b7  status update v{revision}", 34, 480, SKY, 1200)
    meta = text_image(f"From claims.csv at {commit}  \u00b7  rendered {rendered}  \u00b7  voice: Kokoro {VOICE}",
                      26, 440, SOFT, 1600)
    cy = H // 2 - 90
    return [Element(title, (W - title.shape[1]) // 2, cy, 0.1),
            Element(line, (W - line.shape[1]) // 2, cy + 110, 0.3),
            Element(meta, (W - meta.shape[1]) // 2, cy + 180, 0.5)]


def envelope(audio: np.ndarray, frames: int) -> np.ndarray:
    hop = SR / FPS
    out = np.zeros(frames, np.float32)
    for i in range(frames):
        seg = audio[int(i * hop): int((i + 1) * hop)]
        out[i] = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
    peak = np.percentile(out[out > 0], 95) if np.any(out > 0) else 1.0
    return np.clip(out / max(peak, 1e-4), 0, 1)


def render_claim(script: dict, record: dict, voice: Voice, out_dir: Path, revision: int, commit: str) -> dict:
    number = str(script["claim"])
    specs = [s for s in script["scenes"] if str(s.get("narration", "")).strip()]
    scenes = [build_scene(spec, record, i + 1, len(specs)) for i, spec in enumerate(specs)]
    lead, gap, tail = 0.7, 0.32, 0.9
    for scene in scenes:
        scene.sentences = sentences(scene.narration)
        scene.clips = [voice.say(s) for s in scene.sentences]
        cursor = lead
        for clip in scene.clips:
            scene.starts.append(cursor)
            cursor += len(clip) / SR + gap
        scene.duration = max(4.0, cursor - gap + tail)
        scene.captions = [caption_image(s) for s in scene.sentences]

    rendered = datetime.now(timezone.utc).astimezone(C.LOCAL_TZ)
    rendered_text = f"{rendered:%b} {rendered.day}, {rendered.year}"
    outro = Scene("end", "", "", end_card(number, revision, commit, rendered_text), duration=3.2)
    timeline = scenes + [outro]
    total = sum(s.duration for s in timeline)
    frames = int(round(total * FPS))

    audio = np.zeros(int(total * SR) + SR, np.float32)
    offset = 0.0
    for scene in scenes:
        for start, clip in zip(scene.starts, scene.clips):
            i = int((offset + start) * SR)
            audio[i:i + len(clip)] += clip
        offset += scene.duration
    audio = audio[: int(total * SR)]
    level = envelope(audio, frames)

    name = C.video_name(number)
    out_dir.mkdir(parents=True, exist_ok=True)
    wav = out_dir / f"{name}.wav"
    sf.write(wav, audio, SR)
    mp4 = out_dir / f"{name}.mp4"
    encoder = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(FPS), "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "medium", "-crf", "21",
        "-x264-params", "aq-mode=3", "-pix_fmt", "yuv420p", "-g", "120", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ar", "48000",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", str(mp4)],
        stdin=subprocess.PIPE)

    bar_y, bar_x0, bar_x1 = 1000, LEFT, W - LEFT
    seg_gap = 10
    seg_w = (bar_x1 - bar_x0 - seg_gap * (len(scenes) - 1)) / len(scenes)
    head = chrome(number)
    labels = [text_image(s.title, 18, 520, MUTED, int(seg_w)) for s in scenes]
    labels_on = [text_image(s.title, 18, 640, INK, int(seg_w)) for s in scenes]
    poster_at = scenes[0].duration * 0.9 if scenes else 1.0
    poster = None

    frame_index, scene_start = 0, 0.0
    for scene_no, scene in enumerate(timeline):
        n = int(round((scene_start + scene.duration) * FPS)) - frame_index
        for k in range(n):
            t_global = (frame_index + k) / FPS
            t = t_global - scene_start
            fade = 1.0 - ease((t - (scene.duration - 0.4)) / 0.4) if scene.sid != "end" else 1.0
            frame = background(t_global)
            for element in scene.elements:
                element.draw(frame, t, fade)
            if scene.sid != "end":
                for img, x, y in head:
                    blend(frame, img, x, y, min(1.0, t_global / 0.6))
                current = None
                for i, start in enumerate(scene.starts):
                    if t >= start - 0.15:
                        current = i
                if current is not None:
                    cap = scene.captions[current]
                    p = ease((t - scene.starts[current] + 0.15) / 0.35)
                    blend(frame, cap, LEFT, 712 + round(12 * (1 - p)), p * fade)
                lv = level[min(frame_index + k, frames - 1)]
                for b in range(5):
                    wobble = 0.55 + 0.45 * math.sin(t_global * 9 + b * 1.7)
                    height = 6 + 26 * lv * wobble
                    x = LEFT + b * 12
                    frame[int(690 - height):690, x:x + 6] = SKY
                for i in range(len(scenes)):
                    x0 = round(bar_x0 + i * (seg_w + seg_gap))
                    x1 = round(x0 + seg_w)
                    frame[bar_y:bar_y + 6, x0:x1] = (frame[bar_y:bar_y + 6, x0:x1] * 0.6 + 255 * 0.12).astype(np.uint8)
                    if i < scene_no:
                        fill = x1
                    elif i == scene_no:
                        fill = round(x0 + (x1 - x0) * min(1.0, t / scene.duration))
                    else:
                        fill = x0
                    if fill > x0:
                        frame[bar_y:bar_y + 6, x0:fill] = SKY
                    blend(frame, labels_on[i] if i == scene_no else labels[i], x0, bar_y + 18)
            else:
                blend(frame, head[0][0], (W - 44) // 2, H // 2 - 170, ease(t / 0.6))
            if poster is None and t_global >= poster_at:
                poster = frame.copy()
            encoder.stdin.write(frame.tobytes())
        frame_index += n
        scene_start += scene.duration
    encoder.stdin.close()
    if encoder.wait() != 0:
        raise RuntimeError(f"ffmpeg failed for {number}")
    wav.unlink()
    if poster is not None:
        Image.fromarray(poster).save(out_dir / f"{name}.jpg", quality=88)
    return {"claim": number, "file": f"videos/{name}.mp4", "seconds": round(total, 2),
            "scenes": len(scenes), "voice": f"kokoro {VOICE}"}


# --------------------------------------------------------------------- main

def script_hash(script: dict) -> str:
    canon = json.dumps({"renderer": RENDERER, "voice": VOICE, "script": script["scenes"]}, sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()


def override_from_event(path: str | None) -> dict | None:
    if not path or not Path(path).exists():
        return None
    event = json.loads(Path(path).read_text(encoding="utf-8"))
    issue = event.get("issue")
    if not issue:
        return None
    script = C.json_block(C.issue_sections(issue.get("body")).get("script"))
    if isinstance(script, dict) and isinstance(script.get("scenes"), list):
        return script
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--claims", default="changed",
                        help='Claim numbers, "all" or "changed" (comma list or JSON list)')
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--out", type=Path, default=C.ROOT / ".pipeline" / "out")
    parser.add_argument("--event", default=os.environ.get("GITHUB_EVENT_PATH"))
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", "")[:7] or "local")
    args = parser.parse_args()

    raw = args.claims.strip()
    wanted = json.loads(raw) if raw.startswith("[") else [c.strip() for c in raw.split(",") if c.strip()]
    _, rows = C.read_table()
    records = {row["autobot_claim_number"].strip(): C.typed(row) for row in rows}
    if wanted in (["all"], ["changed"]):
        targets = list(records)
    else:
        lookup = {k.lower(): k for k in records}
        targets = [lookup[w.lower()] for w in wanted if w.lower() in lookup]
        missing = [w for w in wanted if w.lower() not in lookup]
        if missing:
            print(f"Not in claims.csv: {', '.join(missing)}", file=sys.stderr)
    force = args.force or wanted == ["all"]
    override = override_from_event(args.event)

    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is not on PATH.")
    videos_out = args.out / "videos"
    done, skipped, voice = [], [], None
    for number in targets:
        record = records[number]
        name = C.video_name(number)
        meta_path = C.VIDEOS / f"{name}.json"
        previous = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        script = C.build_script(record)
        if override and str(override.get("claim", "")).strip().lower() == number.lower():
            script = {"claim": number, "revision": 1, "scenes": override["scenes"]}
        digest = script_hash(script)
        if not force and previous.get("script_sha256") == digest and (C.VIDEOS / f"{name}.mp4").exists():
            skipped.append(number)
            continue
        revision = int(previous.get("revision", 0)) + 1
        script["revision"] = revision
        voice = voice or Voice()
        print(f"Rendering {number} (v{revision})", flush=True)
        info = render_claim(script, record, voice, videos_out, revision, args.commit)
        meta = {**info, "revision": revision, "renderer": RENDERER, "script_sha256": digest,
                "source_commit": args.commit, "rendered_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "script": script}
        (videos_out / f"{name}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        done.append(info | {"revision": revision})
        print(f"  {info['file']} {info['seconds']}s", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "render.json").write_text(json.dumps({"rendered": done, "unchanged": skipped}, indent=2),
                                          encoding="utf-8")
    print(json.dumps({"rendered": [d["claim"] for d in done], "unchanged": skipped}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
