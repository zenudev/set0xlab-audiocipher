#!/usr/bin/env python3
"""
Set0xLAB AudioCipher (AC-15 Field Radio) — Acoustic Data Modem & Encrypted Messenger
งานข้อ 15: โปรแกรม Python + Tkinter (พร้อม Build เป็น Windows .exe)
ผู้จัดทำ: นายณัฐชนนท์ ใจแก้ว (6822011662011) — zenux // Set0xLAB

คุณสมบัติครบชุด (Hybrid: Tactical Field Radio × macOS Frosted Glass):
  1. CRT Oscilloscope Waveform (เส้นคลื่นฟอสเฟอร์เรืองแสง 2 ชั้น + ตารางสเกล + ม้วนเทปหมุน + VU Meter)
  2. 3 โหมดโปรโตคอล (คลิกปุ่มหมุน FREQ DIAL):
       • AUDIBLE FSK  (1.4 / 2.2 kHz — ได้ยินชัด)
       • STEALTH FSK  (15.2 / 16.6 kHz — เสียงสูงเบา)
       • MORSE CODE   (780 Hz CW — แปลงข้อความเป็นรหัสมอร์สจริง)
  3. เข้ารหัสด้วย PBKDF2-HMAC-SHA256 + Stream Cipher + HMAC-SHA256 Tag
  4. Self-Destruct Audio / TTL Expiry (ตั้งวันหมดอายุเสียง 1/5/15/60 นาที)
  5. Audio Stego Mask (ซ่อนสัญญาณเสียงไว้ใต้เสียงซ่าวิทยุ Soft Static)
  6. Real SNR (dB) & Signal Quality (%) + CRC-16/CCITT + Noise Simulator Demo
  7. SQLite Radio Logbook + Export CSV (UTF-8 BOM รองรับภาษาไทยใน Excel)
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import math
import os
import platform
import random
import secrets
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from datetime import datetime
from typing import Callable, Optional

import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import sounddevice as sd  # type: ignore
    HAS_SD = True
except Exception:
    sd = None
    HAS_SD = False

try:
    import numpy as np  # type: ignore
    HAS_NP = True
except Exception:
    np = None
    HAS_NP = False

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.path.join(BASE_DIR, "audiocipher.db")
SAMPLE_RATE = 44100
SYNC_WORD = 0xA55A
PREAMBLE_BITS = [1, 0] * 6

# Packet flag bits
FLAG_ENC = 1
FLAG_STEALTH = 2
FLAG_TTL = 4

MODES = {
    "audible": {
        "label": "AUDIBLE",
        "freq_txt": "1.4 / 2.2 kHz",
        "f0": 1400.0,
        "f1": 2200.0,
        "bit_ms": 28,
        "amp": 0.72,
        "flag_bit": 0,
    },
    "stealth": {
        "label": "STEALTH",
        "freq_txt": "15.2 / 16.6 kHz",
        "f0": 15200.0,
        "f1": 16600.0,
        "bit_ms": 34,
        "amp": 0.62,
        "flag_bit": FLAG_STEALTH,
    },
    "morse": {
        "label": "MORSE CW",
        "freq_txt": "780 Hz CW",
        "f0": 0.0,
        "f1": 780.0,
        "bit_ms": 75,
        "amp": 0.66,
        "flag_bit": 0,
    },
}

MORSE_MAP = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---",
    "3": "...--", "4": "....-", "5": ".....", "6": "-....", "7": "--...",
    "8": "---..", "9": "----.", "{": "-.--.", "}": "-.--.-", "_": "..--.-",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "-": "-....-", "/": "-..-.",
    " ": "/",
}
MORSE_REV = {v: k for k, v in MORSE_MAP.items() if k != " "}


def text_to_morse(text: str) -> str:
    tokens = []
    for ch in text.upper():
        if ch in MORSE_MAP:
            tokens.append(MORSE_MAP[ch])
    return " ".join(tokens)


def modulate_morse(text: str, dot_ms: int = 75, freq: float = 780.0, amp: float = 0.66) -> tuple[bytes, str]:
    morse_str = text_to_morse(text)
    if not morse_str:
        raise ValueError("โหมด Morse รองรับอักษรอังกฤษ A-Z, ตัวเลข 0-9 และสัญลักษณ์พื้นฐาน")
    sr = SAMPLE_RATE
    dot_n = int(sr * dot_ms / 1000.0)
    taper = max(6, int(dot_n * 0.12))
    samples = [0] * int(sr * 0.15)
    phase = 0.0
    two_pi = 2.0 * math.pi
    dphase = two_pi * freq / sr

    def add_tone(n_samples: int):
        nonlocal phase
        for n in range(n_samples):
            env = 1.0
            if n < taper:
                env = 0.5 * (1.0 - math.cos(math.pi * n / taper))
            elif n >= n_samples - taper:
                k = n_samples - 1 - n
                env = 0.5 * (1.0 - math.cos(math.pi * k / taper))
            samples.append(int(max(-1.0, min(1.0, amp * env * math.sin(phase))) * 32767))
            phase += dphase
            if phase >= two_pi:
                phase -= two_pi

    for ch in morse_str:
        if ch == ".":
            add_tone(dot_n)
            samples.extend([0] * dot_n)
        elif ch == "-":
            add_tone(dot_n * 3)
            samples.extend([0] * dot_n)
        elif ch == " ":
            samples.extend([0] * (dot_n * 2))
        elif ch == "/":
            samples.extend([0] * (dot_n * 4))
    samples.extend([0] * int(sr * 0.12))
    return struct.pack(f"<{len(samples)}h", *samples), morse_str


# =====================================================================
# Crypto, Integrity & Self-Destruct TTL
# =====================================================================
def crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = (((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)) & 0xFFFF
    return crc


def _derive_keys(password: str, nonce: bytes) -> tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), b"Set0xLAB-AudioCipher:" + nonce, 40000, dklen=64)
    return dk[:32], dk[32:]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest())
        counter += 1
    return bytes(out[:length])


def encrypt_payload(plaintext: bytes, password: str) -> bytes:
    nonce = secrets.token_bytes(8)
    enc_key, mac_key = _derive_keys(password, nonce)
    ks = _keystream(enc_key, nonce, len(plaintext))
    ct = bytes(a ^ b for a, b in zip(plaintext, ks))
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()[:4]
    return nonce + ct + tag


def decrypt_payload(blob: bytes, password: str) -> bytes:
    if len(blob) < 12:
        raise ValueError("ข้อมูลเข้ารหัสสั้นเกินไป")
    nonce, ct, tag = blob[:8], blob[8:-4], blob[-4:]
    enc_key, mac_key = _derive_keys(password, nonce)
    expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()[:4]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("รหัสผ่านไม่ถูกต้อง หรือข้อมูลถูกดัดแปลง (HMAC mismatch)")
    ks = _keystream(enc_key, nonce, len(ct))
    return bytes(a ^ b for a, b in zip(ct, ks))


# =====================================================================
# FSK Audio Modem Engine (Pure Python math — Goertzel + SNR + Stego Mask)
# =====================================================================
def bytes_to_bits(data: bytes) -> list[int]:
    bits: list[int] = []
    for b in data:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    return bits


def bits_to_bytes(bits: list[int]) -> bytes:
    out = bytearray()
    for i in range(0, len(bits) - 7, 8):
        val = 0
        for j in range(8):
            val = (val << 1) | bits[i + j]
        out.append(val)
    return bytes(out)


def encode_packet(
    text: str,
    mode_name: str = "audible",
    password: str = "",
    ttl_minutes: int = 0,
    stego_mask: bool = False,
) -> tuple[bytes, dict]:
    if mode_name == "morse":
        pcm, morse_str = modulate_morse(text)
        if stego_mask:
            pcm = apply_stego_mask(pcm, level=0.05)
        return pcm, {
            "mode": "morse",
            "encrypted": False,
            "payload_bytes": len(text.encode("utf-8")),
            "crc": "CW-OK",
            "morse": morse_str,
            "ttl_min": 0,
            "stego": stego_mask,
            "bits": len(morse_str),
            "duration_s": round(len(pcm) / 2 / SAMPLE_RATE, 2),
        }

    cfg = MODES[mode_name]
    raw_text = text.encode("utf-8")
    if not raw_text:
        raise ValueError("กรุณาพิมพ์ข้อความก่อนส่ง")
    flags = cfg["flag_bit"]
    ttl_header = b""
    if ttl_minutes > 0:
        flags |= FLAG_TTL
        expires_at = int(time.time()) + ttl_minutes * 60
        ttl_header = struct.pack(">I", expires_at)

    if password:
        flags |= FLAG_ENC
        payload = ttl_header + encrypt_payload(raw_text, password)
    else:
        payload = ttl_header + raw_text

    if len(payload) > 512:
        raise ValueError(f"ข้อความยาวเกินกำหนด ({len(payload)} / 512 ไบต์)")

    body = struct.pack(">BH", flags, len(payload)) + payload
    crc = crc16_ccitt(body)
    frame = body + struct.pack(">H", crc)
    sync_bytes = struct.pack(">H", SYNC_WORD)
    bits = PREAMBLE_BITS + bytes_to_bits(sync_bytes + frame)

    pcm = modulate_fsk(bits, cfg)
    if stego_mask:
        pcm = apply_stego_mask(pcm, level=0.055 if mode_name == "audible" else 0.04)

    meta = {
        "mode": mode_name,
        "encrypted": bool(password),
        "payload_bytes": len(payload),
        "frame_bytes": len(frame),
        "crc": f"0x{crc:04X}",
        "ttl_min": ttl_minutes,
        "stego": stego_mask,
        "bits": len(bits),
        "duration_s": round(0.27 + len(bits) * (cfg["bit_ms"] / 1000.0), 2),
    }
    return pcm, meta


def modulate_fsk(bits: list[int], cfg: dict) -> bytes:
    sr = SAMPLE_RATE
    spb = int(sr * cfg["bit_ms"] / 1000.0)
    f0, f1, amp = cfg["f0"], cfg["f1"], cfg["amp"]
    taper = max(8, int(spb * 0.14))

    samples = [0] * int(sr * 0.15)
    phase = 0.0
    two_pi = 2.0 * math.pi
    for bit in bits:
        freq = f1 if bit else f0
        dphase = two_pi * freq / sr
        for n in range(spb):
            env = 1.0
            if n < taper:
                env = 0.5 * (1.0 - math.cos(math.pi * n / taper))
            elif n >= spb - taper:
                k = spb - 1 - n
                env = 0.5 * (1.0 - math.cos(math.pi * k / taper))
            samples.append(int(max(-1.0, min(1.0, amp * env * math.sin(phase))) * 32767))
            phase += dphase
            if phase >= two_pi:
                phase -= two_pi
    samples.extend([0] * int(sr * 0.12))
    return struct.pack(f"<{len(samples)}h", *samples)


def apply_stego_mask(pcm_bytes: bytes, level: float = 0.055) -> bytes:
    """Layer gentle filtered radio-static bed beneath the signal."""
    vals = struct.unpack(f"<{len(pcm_bytes) // 2}h", pcm_bytes)
    rng = random.Random(int(time.time() * 1000) & 0xFFFF)
    prev = 0.0
    out = []
    for v in vals:
        raw_n = rng.uniform(-1.0, 1.0)
        # 1-pole low-pass filter for warm soft radio static
        prev = prev * 0.72 + raw_n * 0.28
        sig = (v / 32768.0) * 0.62 + prev * level * 2.2
        out.append(int(max(-1.0, min(1.0, sig)) * 32767))
    return struct.pack(f"<{len(out)}h", *out)


def inject_noise(pcm_bytes: bytes, amp: float = 0.06) -> bytes:
    """Add white noise for live SNR / CRC-16 resilience demo."""
    vals = struct.unpack(f"<{len(pcm_bytes) // 2}h", pcm_bytes)
    out = [
        int(max(-1.0, min(1.0, (v / 32768.0) + random.uniform(-amp, amp))) * 32767)
        for v in vals
    ]
    return struct.pack(f"<{len(out)}h", *out)


def save_wav(path: str, pcm_bytes: bytes) -> None:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm_bytes)


def load_wav_samples(path: str) -> tuple[list[float], int]:
    with wave.open(path, "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sw == 2:
        vals = struct.unpack(f"<{len(raw) // 2}h", raw)
        norm = 32768.0
    elif sw == 1:
        vals = tuple(b - 128 for b in raw)
        norm = 128.0
    else:
        raise ValueError(f"รองรับเฉพาะไฟล์ WAV 8/16-bit PCM (ไฟล์นี้ {sw * 8}-bit)")
    if nch > 1:
        vals = vals[0::nch]
    return [v / norm for v in vals], sr


def _goertzel(samples: list[float], start: int, count: int, freq: float, sr: int) -> float:
    k = 0.5 + (count * freq) / sr
    w = (2.0 * math.pi * k) / count
    coeff = 2.0 * math.cos(w)
    q1 = 0.0
    q2 = 0.0
    for i in range(start, start + count):
        q0 = coeff * q1 - q2 + samples[i]
        q2 = q1
        q1 = q0
    return q1 * q1 + q2 * q2 - q1 * q2 * coeff


def _try_decode_mode(samples: list[float], sr: int, mode_name: str, password: str) -> Optional[dict]:
    if mode_name == "morse":
        return None
    cfg = MODES[mode_name]
    spb = int(sr * cfg["bit_ms"] / 1000.0)
    if spb < 16 or len(samples) < spb * 40:
        return None
    f0, f1 = cfg["f0"], cfg["f1"]
    if f1 >= sr * 0.48:
        return None

    step = max(1, spb // 8)
    win = max(16, int(spb * 0.8))
    energies = []
    for pos in range(0, len(samples) - spb, step):
        e0 = _goertzel(samples, pos, win, f0, sr)
        e1 = _goertzel(samples, pos, win, f1, sr)
        energies.append((pos, e0, e1, e0 + e1))
    if not energies:
        return None
    max_e = max(x[3] for x in energies)
    if max_e < 0.015:
        return None

    thresh = max_e * 0.14
    sync_bits = bytes_to_bits(struct.pack(">H", SYNC_WORD))
    first_idx = next((i for i, x in enumerate(energies) if x[3] >= thresh), 0)
    base_pos = energies[first_idx][0]
    offsets = [0] + [o for d in range(step, spb, step) for o in (d, -d)]

    for off in offsets:
        start = base_pos + off
        if start < 0 or start + spb * 40 > len(samples):
            continue
        bits: list[int] = []
        sig_e_sum = 0.0
        noise_e_sum = 0.0
        pos = start
        while pos + spb <= len(samples) and len(bits) < 4600:
            e0 = _goertzel(samples, pos, spb, f0, sr)
            e1 = _goertzel(samples, pos, spb, f1, sr)
            if e1 > e0:
                bits.append(1)
                sig_e_sum += e1
                noise_e_sum += e0
            else:
                bits.append(0)
                sig_e_sum += e0
                noise_e_sum += e1
            pos += spb

        found_at = -1
        for i in range(0, min(len(bits) - 16, 48)):
            if bits[i:i + 16] == sync_bits:
                found_at = i + 16
                break
        if found_at == -1 or found_at + 24 > len(bits):
            continue

        hdr_bytes = bits_to_bytes(bits[found_at:found_at + 24])
        flags, plen = struct.unpack(">BH", hdr_bytes)
        if plen == 0 or plen > 512:
            continue
        total_bits = (3 + plen + 2) * 8
        if found_at + total_bits > len(bits):
            continue

        frame = bits_to_bytes(bits[found_at:found_at + total_bits])
        body, rx_crc = frame[:-2], struct.unpack(">H", frame[-2:])[0]
        calc_crc = crc16_ccitt(body)
        if rx_crc != calc_crc:
            return {
                "ok": False,
                "error": f"ตรวจพบสัญญาณ ({mode_name}) แต่ CRC-16 ไม่ตรง (0x{rx_crc:04X} ≠ 0x{calc_crc:04X})",
                "mode": mode_name,
            }

        snr_db = round(10.0 * math.log10((sig_e_sum + 1e-9) / (noise_e_sum + 1e-6)), 1)
        quality = max(0, min(100, int((snr_db / 28.0) * 100)))

        payload = body[3:]
        has_ttl = bool(flags & FLAG_TTL)
        ttl_note = ""
        if has_ttl:
            if len(payload) < 4:
                return {"ok": False, "error": "TTL header เสียหาย", "mode": mode_name}
            expires_at = struct.unpack(">I", payload[:4])[0]
            payload = payload[4:]
            remaining = expires_at - int(time.time())
            if remaining <= 0:
                return {
                    "ok": False,
                    "expired": True,
                    "error": "SIGNAL EXPIRED — ข้อความเสียงนี้หมดอายุและถูกทำลายแล้ว!",
                    "mode": mode_name,
                    "crc": f"0x{rx_crc:04X}",
                    "snr_db": snr_db,
                    "quality": quality,
                }
            ttl_note = f"เหลือเวลา {remaining // 60}m {remaining % 60}s"

        encrypted = bool(flags & FLAG_ENC)
        if encrypted:
            if not password:
                return {
                    "ok": False,
                    "needs_password": True,
                    "error": "ข้อความเสียงถูกเข้ารหัสไว้ กรุณาใส่รหัสผ่านในช่อง DECRYPT KEY แล้วลองใหม่!",
                    "mode": mode_name,
                    "crc": f"0x{rx_crc:04X}",
                    "snr_db": snr_db,
                    "quality": quality,
                }
            plain_bytes = decrypt_payload(payload, password)
        else:
            plain_bytes = payload

        return {
            "ok": True,
            "text": plain_bytes.decode("utf-8", errors="replace"),
            "mode": mode_name,
            "encrypted": encrypted,
            "payload_bytes": plen,
            "crc": f"0x{rx_crc:04X}",
            "snr_db": snr_db,
            "quality": quality,
            "ttl_note": ttl_note,
        }
    return None


def decode_samples(samples: list[float], sr: int, password: str = "", prefer_mode: Optional[str] = None) -> dict:
    order = [m for m in ("audible", "stealth") if m == prefer_mode] + [m for m in ("audible", "stealth") if m != prefer_mode]
    last_err = None
    for m in order:
        try:
            res = _try_decode_mode(samples, sr, m, password)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "mode": m}
        if res:
            if res.get("ok"):
                return res
            last_err = res
    if last_err:
        return last_err
    return {"ok": False, "error": "ไม่พบสัญญาณข้อมูลเสียง FSK AudioCipher (โหมด Morse CW ฟังได้จากเสียง / ลำโพง)"}


# =====================================================================
# SQLite Radio Logbook + CSV Export
# =====================================================================
def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                direction TEXT,
                mode TEXT,
                encrypted INTEGER,
                bytes_len INTEGER,
                crc TEXT,
                snr TEXT,
                status TEXT,
                preview TEXT,
                created_at TEXT
            )
            """
        )
        # Migrate older schema seamlessly if snr column missing
        cols = [r[1] for r in conn.execute("PRAGMA table_info(logs)").fetchall()]
        if "snr" not in cols:
            conn.execute("ALTER TABLE logs ADD COLUMN snr TEXT DEFAULT '-'")
        conn.commit()


def add_log(direction: str, mode: str, encrypted: bool, bytes_len: int, crc: str, snr: str, status: str, preview: str) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO logs (direction, mode, encrypted, bytes_len, crc, snr, status, preview, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (direction, mode, int(encrypted), bytes_len, crc, snr, status, preview[:80], datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()


def fetch_logs() -> list[tuple]:
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute(
            "SELECT created_at, direction, mode, encrypted, bytes_len, crc, snr, status, preview FROM logs ORDER BY id DESC LIMIT 50"
        ).fetchall()


def export_logs_csv(path: str) -> int:
    rows = fetch_logs()
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Timestamp", "Direction", "Mode", "Encrypted", "Bytes", "CRC", "SNR", "Status", "Preview"])
        for r in rows:
            w.writerow(r)
    return len(rows)


# =====================================================================
# Cross-Platform Audio Playback Helper
# =====================================================================
def play_pcm_async(pcm_bytes: bytes, on_done: Optional[Callable[[], None]] = None) -> None:
    def _worker():
        tmp = None
        try:
            if HAS_SD and HAS_NP:
                arr = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
                sd.play(arr, SAMPLE_RATE)
                sd.wait()
            else:
                fd, tmp = tempfile.mkstemp(suffix=".wav")
                os.close(fd)
                save_wav(tmp, pcm_bytes)
                sysname = platform.system()
                if sysname == "Darwin" and shutil.which("afplay"):
                    subprocess.run(["afplay", tmp], check=False)
                elif sysname == "Windows":
                    import winsound  # type: ignore
                    winsound.PlaySound(tmp, winsound.SND_FILENAME)
                elif shutil.which("aplay"):
                    subprocess.run(["aplay", "-q", tmp], check=False)
                elif shutil.which("ffplay"):
                    subprocess.run(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", tmp], check=False)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except Exception:
                    pass
            if on_done:
                on_done()

    threading.Thread(target=_worker, daemon=True).start()


# =====================================================================
# Tactile Machined-Glass Piano Button
# =====================================================================
class PillButton(tk.Canvas):
    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        bg_color: str = "#2b333b",
        hover_color: str = "#38424d",
        fg_color: str = "#f3f6f9",
        border_color: str = "#52606e",
        width: int = 150,
        height: int = 40,
        radius: int = 11,
        font: tuple = ("Sukhumvit Set", 10, "bold"),
        accent_dot: str = "",
    ):
        super().__init__(parent, width=width, height=height, bg=parent["bg"], highlightthickness=0, bd=0, cursor="hand2")
        self._cmd = command
        self._text = text
        self._bg = bg_color
        self._hover = hover_color
        self._fg = fg_color
        self._border = border_color
        self._bw = width
        self._bh = height
        self._r = radius
        self._font = font
        self._accent_dot = accent_dot
        self._draw(self._bg, False)
        self.bind("<Enter>", lambda e: self._draw(self._hover, False))
        self.bind("<Leave>", lambda e: self._draw(self._bg, False))
        self.bind("<ButtonPress-1>", lambda e: self._draw(self._hover, True))
        self.bind("<ButtonRelease-1>", self._on_click)

    def _on_click(self, _e) -> None:
        self._draw(self._hover, False)
        if self._cmd:
            self._cmd()

    def _draw(self, fill: str, pressed: bool) -> None:
        self.delete("all")
        w, h, r = self._bw, self._bh, self._r
        dy = 1.5 if pressed else 0
        if not pressed:
            self._round_rect(2, 3, w - 2, h - 1, r, fill="#0e1216", outline="")
        self._round_rect(1, 1 + dy, w - 2, h - 3 + dy, r, fill=fill, outline=self._border, width=1.2)
        self.create_line(r + 2, 2.5 + dy, w - r - 2, 2.5 + dy, fill="#ffffff", width=1, stipple="gray50")
        tx = w / 2
        if self._accent_dot:
            self.create_oval(11, h / 2 - 3.5 + dy, 18, h / 2 + 3.5 + dy, fill=self._accent_dot, outline="")
            tx = w / 2 + 5
        self.create_text(tx, h / 2 - 1 + dy, text=self._text, fill=self._fg, font=self._font)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.create_polygon(pts, smooth=True, **kw)

    def set_text(self, text: str) -> None:
        self._text = text
        self._draw(self._bg, False)


# =====================================================================
# Main Tkinter Desktop Application (CRT Oscilloscope Field Radio × Glass)
# =====================================================================
PAL = {
    "outer": "#111519",
    "chassis": "#1e242a",
    "bevel": "#3d4854",
    "glass": "#182028",
    "glass_border": "#465564",
    "lcd": "#071412",
    "lcd_glow": "#104d3e",
    "lcd_border": "#2d4c44",
    "phosphor": "#34f5a8",
    "amber": "#f59e0b",
    "olive": "#556b4e",
    "olive_hi": "#68825f",
    "red": "#ef4444",
    "cyan": "#38bdf8",
    "ivory_meter": "#ede6d6",
    "text": "#eef2f6",
    "muted": "#8c9bab",
    "entry": "#0e151c",
}


class AudioCipherApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("SET0XLAB // AC-15 AudioCipher Field Radio")
        self.geometry("950x695")
        self.minsize(860, 645)
        self.configure(bg=PAL["outer"])

        init_db()
        self._mode_var = tk.StringVar(value="audible")
        self._ttl_var = tk.StringVar(value="0")
        self._stego_var = tk.BooleanVar(value=False)
        self._status_var = tk.StringVar(value="STANDBY  •  คลิกปุ่มหมุน FREQ DIAL เพื่อสลับ Audible / Stealth / Morse CW")
        self._wave_color = PAL["phosphor"]
        self._anim_active = False
        self._reel_angle = 0.0
        self._phase_t = 0.0
        self._vu_level = 0.12
        self._snr_text = "SNR -- dB"
        self._listening = False
        self._rx_buffer: list[float] = []

        self._font_ui = "Sukhumvit Set" if platform.system() == "Darwin" else "Segoe UI"
        self._font_mono = "Menlo" if platform.system() == "Darwin" else "Consolas"

        self._build_ui()
        self._refresh_history()
        self._tick_hardware()

    def _build_ui(self) -> None:
        shell = tk.Frame(
            self, bg=PAL["chassis"],
            highlightbackground=PAL["bevel"], highlightthickness=2,
            padx=18, pady=14,
        )
        shell.pack(fill="both", expand=True, padx=14, pady=12)

        # ---- 1. Header + LEDs + Segmented Glass Tabs ----
        hdr = tk.Frame(shell, bg=PAL["chassis"])
        hdr.pack(fill="x", pady=(0, 10))

        brand_fr = tk.Frame(hdr, bg=PAL["chassis"])
        brand_fr.pack(side="left")
        top_line = tk.Frame(brand_fr, bg=PAL["chassis"])
        top_line.pack(anchor="w")
        tk.Label(top_line, text="SET0XLAB // AC-15", font=(self._font_mono, 14, "bold"), fg=PAL["amber"], bg=PAL["chassis"]).pack(side="left")
        tk.Label(top_line, text="  AUDIOCIPHER", font=(self._font_mono, 14, "bold"), fg=PAL["text"], bg=PAL["chassis"]).pack(side="left")
        tk.Label(brand_fr, text="FSK + MORSE CW  •  PBKDF2 + HMAC  •  TTL EXPIRY  •  STEGO MASK  •  CRC-16", font=(self._font_mono, 7), fg=PAL["muted"], bg=PAL["chassis"]).pack(anchor="w")

        led_fr = tk.Frame(hdr, bg="#14191f", highlightbackground=PAL["bevel"], highlightthickness=1, padx=8, pady=4)
        led_fr.pack(side="left", padx=(18, 0))
        self._leds: dict[str, tk.Label] = {}
        for key, col in (("PWR", PAL["phosphor"]), ("TX", "#334155"), ("RX", "#334155"), ("CRC", "#334155")):
            cell = tk.Frame(led_fr, bg="#14191f")
            cell.pack(side="left", padx=5)
            dot = tk.Label(cell, text="●", font=(self._font_mono, 9), fg=col, bg="#14191f")
            dot.pack()
            tk.Label(cell, text=key, font=(self._font_mono, 6, "bold"), fg=PAL["muted"], bg="#14191f").pack()
            self._leds[key] = dot

        seg = tk.Frame(hdr, bg="#14191f", highlightbackground=PAL["bevel"], highlightthickness=1, padx=3, pady=3)
        seg.pack(side="right")
        self._tab_btns: dict[str, PillButton] = {}
        for key, label in (("tx", "TX ส่ง"), ("rx", "RX รับ"), ("hist", "LOG")):
            b = PillButton(
                seg, label, lambda k=key: self._show_tab(k),
                bg_color="#14191f", hover_color="#242d36",
                fg_color=PAL["muted"], border_color="#14191f",
                width=82, height=30, radius=8, font=(self._font_ui, 9, "bold"),
            )
            b.pack(side="left", padx=2)
            self._tab_btns[key] = b

        # ---- 2. Hardware Deck: Grille | CRT Oscilloscope LCD | VU + 3-Mode Knob ----
        deck = tk.Frame(shell, bg="#171c21", highlightbackground=PAL["bevel"], highlightthickness=1, padx=12, pady=10)
        deck.pack(fill="x", pady=(0, 12))

        self._grille_cv = tk.Canvas(deck, width=104, height=124, bg="#171c21", highlightthickness=0)
        self._grille_cv.pack(side="left", padx=(0, 12))
        self._draw_speaker_grille()

        lcd_wrap = tk.Frame(deck, bg=PAL["lcd"], highlightbackground=PAL["lcd_border"], highlightthickness=2)
        lcd_wrap.pack(side="left", fill="both", expand=True, padx=(0, 12))
        self._lcd_cv = tk.Canvas(lcd_wrap, height=120, bg=PAL["lcd"], highlightthickness=0)
        self._lcd_cv.pack(fill="both", expand=True)

        right_hw = tk.Frame(deck, bg="#171c21")
        right_hw.pack(side="right")
        self._vu_cv = tk.Canvas(right_hw, width=152, height=60, bg=PAL["ivory_meter"], highlightbackground=PAL["bevel"], highlightthickness=2)
        self._vu_cv.pack(pady=(0, 8))

        knob_row = tk.Frame(right_hw, bg="#171c21")
        knob_row.pack(fill="x")
        self._knob_cv = tk.Canvas(knob_row, width=48, height=48, bg="#171c21", highlightthickness=0, cursor="hand2")
        self._knob_cv.pack(side="left", padx=(2, 8))
        self._knob_cv.bind("<Button-1>", lambda e: self._toggle_mode())

        mode_lbl_fr = tk.Frame(knob_row, bg="#171c21", cursor="hand2")
        mode_lbl_fr.pack(side="left")
        mode_lbl_fr.bind("<Button-1>", lambda e: self._toggle_mode())
        tk.Label(mode_lbl_fr, text="FREQ DIAL (คลิก)", font=(self._font_mono, 6, "bold"), fg=PAL["muted"], bg="#171c21").pack(anchor="w")
        self._mode_readout = tk.Label(mode_lbl_fr, text="AUDIBLE", font=(self._font_mono, 10, "bold"), fg=PAL["amber"], bg="#171c21")
        self._mode_readout.pack(anchor="w")
        self._mode_freq = tk.Label(mode_lbl_fr, text="1.4 / 2.2 kHz", font=(self._font_mono, 7), fg=PAL["phosphor"], bg="#171c21")
        self._mode_freq.pack(anchor="w")
        self._draw_knob()

        # ---- 3. Lower Frosted Glass Console ----
        self._body = tk.Frame(shell, bg=PAL["chassis"])
        self._body.pack(fill="both", expand=True)
        self._pages: dict[str, tk.Frame] = {}
        self._build_tx_page()
        self._build_rx_page()
        self._build_hist_page()
        self._show_tab("tx")

        # ---- 4. Bottom Plate ----
        foot = tk.Frame(shell, bg=PAL["chassis"])
        foot.pack(fill="x", pady=(8, 0))
        mic_state = "MIC LIVE READY" if HAS_SD else "WAV LOOPBACK READY"
        tk.Label(foot, text=f"◉ {mic_state}", font=(self._font_mono, 7, "bold"), fg=PAL["phosphor"] if HAS_SD else PAL["muted"], bg=PAL["chassis"]).pack(side="left")
        tk.Label(foot, text="6822011662011 นายณัฐชนนท์ ใจแก้ว  •  zenux // Set0xLAB", font=(self._font_ui, 8), fg=PAL["muted"], bg=PAL["chassis"]).pack(side="right")

    def _draw_speaker_grille(self) -> None:
        cv = self._grille_cv
        cv.delete("all")
        cv.create_rectangle(2, 2, 102, 122, fill="#12161a", outline="#323c46", width=1.5)
        for row in range(8):
            for col in range(6):
                x = 15 + col * 14 + (3 if row % 2 else -1)
                y = 14 + row * 13.5
                cv.create_oval(x - 3.2, y - 3.2, x + 3.2, y + 3.2, fill="#07090b", outline="#283038", width=0.6)
        cv.create_text(52, 114, text="SPEAKER", fill="#4d5a68", font=(self._font_mono, 6, "bold"))

    def _draw_knob(self) -> None:
        cv = self._knob_cv
        cv.delete("all")
        mode = self._mode_var.get()
        cv.create_oval(3, 3, 45, 45, fill="#232a32", outline="#52606e", width=1.8)
        cv.create_oval(9, 9, 39, 39, fill="#15191e", outline="#3d4752", width=1.2)
        ang_map = {"audible": -135, "stealth": -90, "morse": -45}
        col_map = {"audible": PAL["amber"], "stealth": PAL["cyan"], "morse": PAL["phosphor"]}
        rad = math.radians(ang_map[mode])
        col = col_map[mode]
        cv.create_line(24, 24, 24 + math.cos(rad) * 14, 24 + math.sin(rad) * 14, fill=col, width=3, capstyle="round")
        cv.create_oval(21, 21, 27, 27, fill=col, outline="")

    def _toggle_mode(self) -> None:
        order = ["audible", "stealth", "morse"]
        nxt = order[(order.index(self._mode_var.get()) + 1) % len(order)]
        self._mode_var.set(nxt)
        cfg = MODES[nxt]
        col = PAL["amber"] if nxt == "audible" else (PAL["cyan"] if nxt == "stealth" else PAL["phosphor"])
        self._mode_readout.configure(text=cfg["label"], fg=col)
        self._mode_freq.configure(text=cfg["freq_txt"], fg=col)
        self._status_var.set(f"MODE  •  {cfg['label']} ({cfg['freq_txt']})")
        self._wave_color = col
        self._draw_knob()

    def _set_led(self, name: str, color: str) -> None:
        if name in self._leds:
            self._leds[name].configure(fg=color)

    def _show_tab(self, name: str) -> None:
        for k, fr in self._pages.items():
            fr.pack_forget()
            b = self._tab_btns[k]
            if k == name:
                b._bg, b._hover, b._fg, b._border = "#2b3642", "#33404e", PAL["amber"], PAL["amber"]
            else:
                b._bg, b._hover, b._fg, b._border = "#14191f", "#242d36", PAL["muted"], "#14191f"
            b._draw(b._bg, False)
        self._pages[name].pack(fill="both", expand=True)
        if name == "hist":
            self._refresh_history()

    def _build_tx_page(self) -> None:
        p = tk.Frame(self._body, bg=PAL["glass"], highlightbackground=PAL["glass_border"], highlightthickness=1, padx=20, pady=15)
        self._pages["tx"] = p

        hdr_row = tk.Frame(p, bg=PAL["glass"])
        hdr_row.pack(fill="x", pady=(0, 6))
        tk.Label(hdr_row, text="MESSAGE PAYLOAD  •  ข้อความที่จะส่งผ่านคลื่นเสียง", font=(self._font_ui, 10, "bold"), fg=PAL["text"], bg=PAL["glass"]).pack(side="left")
        tk.Label(hdr_row, text="UTF-8 / MORSE CW", font=(self._font_mono, 8), fg=PAL["phosphor"], bg=PAL["glass"]).pack(side="right")

        self._tx_text = tk.Text(
            p, height=5, bg=PAL["entry"], fg=PAL["phosphor"], insertbackground=PAL["amber"],
            font=(self._font_mono, 12), relief="flat", padx=14, pady=10,
            highlightbackground=PAL["lcd_border"], highlightthickness=1,
        )
        self._tx_text.pack(fill="both", expand=True, pady=(0, 10))
        self._tx_text.insert("1.0", "Set0xLAB{ac15_radio_ok}")

        # Controls Row: Cipher Key | TTL Expiry | Stego Mask
        ctrl = tk.Frame(p, bg=PAL["glass"])
        ctrl.pack(fill="x", pady=(0, 12))
        tk.Label(ctrl, text="KEY:", font=(self._font_mono, 8, "bold"), fg=PAL["amber"], bg=PAL["glass"]).pack(side="left")
        self._tx_pw = tk.Entry(
            ctrl, show="•", bg=PAL["entry"], fg=PAL["text"], insertbackground=PAL["amber"],
            font=(self._font_mono, 10), relief="flat", width=18,
            highlightbackground=PAL["glass_border"], highlightthickness=1,
        )
        self._tx_pw.pack(side="left", padx=(6, 16), ipady=3)

        tk.Label(ctrl, text="TTL (หมดอายุ):", font=(self._font_ui, 9), fg=PAL["cyan"], bg=PAL["glass"]).pack(side="left")
        ttl_menu = tk.OptionMenu(ctrl, self._ttl_var, "0", "1", "5", "15", "60")
        ttl_menu.configure(bg="#2a3540", fg=PAL["text"], highlightthickness=0, bd=0, font=(self._font_mono, 9), activebackground="#384757")
        ttl_menu.pack(side="left", padx=(6, 4))
        tk.Label(ctrl, text="นาที (0=ไม่หมด)", font=(self._font_ui, 8), fg=PAL["muted"], bg=PAL["glass"]).pack(side="left", padx=(0, 16))

        tk.Checkbutton(
            ctrl, text="Stego Mask (ซ่อนใต้เสียงซ่า)", variable=self._stego_var,
            bg=PAL["glass"], fg=PAL["phosphor"], selectcolor=PAL["entry"],
            activebackground=PAL["glass"], activeforeground=PAL["phosphor"],
            font=(self._font_ui, 9), cursor="hand2",
        ).pack(side="left")

        btn_row = tk.Frame(p, bg=PAL["glass"])
        btn_row.pack(fill="x")
        PillButton(btn_row, "▶  TX SEND", self._on_tx_play, bg_color=PAL["olive"], hover_color=PAL["olive_hi"], fg_color="#fff", border_color="#9cb591", accent_dot=PAL["phosphor"], width=148, height=42, font=(self._font_mono, 9, "bold")).pack(side="left", padx=(0, 8))
        PillButton(btn_row, "SAVE .WAV", self._on_tx_save, bg_color="#2a3540", hover_color="#384757", fg_color=PAL["text"], border_color="#5d7082", accent_dot=PAL["cyan"], width=132, height=42, font=(self._font_mono, 9, "bold")).pack(side="left", padx=(0, 8))
        PillButton(btn_row, "LOOPBACK", self._on_tx_loopback, bg_color="#3c2f14", hover_color="#52401a", fg_color=PAL["amber"], border_color=PAL["amber"], accent_dot=PAL["amber"], width=132, height=42, font=(self._font_mono, 9, "bold")).pack(side="left", padx=(0, 8))
        PillButton(btn_row, "NOISE TEST", self._on_tx_noise_test, bg_color="#3b1f2c", hover_color="#542c3e", fg_color="#ffd0dc", border_color=PAL["red"], accent_dot=PAL["red"], width=138, height=42, font=(self._font_mono, 9, "bold")).pack(side="left")

        self._tx_info = tk.Label(p, text="ลองกด 'NOISE TEST' เพื่อเติมเสียงซ่า ±6% แล้วพิสูจน์ว่า Goertzel + CRC-16 ยังถอดกลับมาได้เป๊ะ!", font=(self._font_ui, 9), fg=PAL["muted"], bg=PAL["glass"], anchor="w", justify="left", wraplength=840)
        self._tx_info.pack(fill="x", pady=(10, 0))

    def _build_rx_page(self) -> None:
        p = tk.Frame(self._body, bg=PAL["glass"], highlightbackground=PAL["glass_border"], highlightthickness=1, padx=20, pady=15)
        self._pages["rx"] = p

        top = tk.Frame(p, bg=PAL["glass"])
        top.pack(fill="x", pady=(0, 10))
        tk.Label(top, text="DECRYPT KEY (ถ้ามี):", font=(self._font_mono, 8, "bold"), fg=PAL["amber"], bg=PAL["glass"]).pack(side="left")
        self._rx_pw = tk.Entry(
            top, show="•", bg=PAL["entry"], fg=PAL["text"], insertbackground=PAL["amber"],
            font=(self._font_mono, 10), relief="flat", width=24,
            highlightbackground=PAL["glass_border"], highlightthickness=1,
        )
        self._rx_pw.pack(side="left", padx=10, ipady=3)
        self._rx_snr_lbl = tk.Label(top, text="SIGNAL: -- dB  |  QUALITY: --%", font=(self._font_mono, 8, "bold"), fg=PAL["cyan"], bg=PAL["glass"])
        self._rx_snr_lbl.pack(side="right")

        btn_row = tk.Frame(p, bg=PAL["glass"])
        btn_row.pack(fill="x", pady=(0, 10))
        PillButton(btn_row, "⏏  OPEN .WAV", self._on_rx_open_wav, bg_color=PAL["olive"], hover_color=PAL["olive_hi"], fg_color="#fff", border_color="#9cb591", accent_dot=PAL["phosphor"], width=155, height=40, font=(self._font_mono, 9, "bold")).pack(side="left", padx=(0, 8))
        self._mic_btn = PillButton(btn_row, "●  LIVE MIC", self._on_rx_toggle_mic, bg_color="#3f2024", hover_color="#572c32", fg_color="#ffd5da", border_color=PAL["red"], accent_dot=PAL["red"], width=148, height=40, font=(self._font_mono, 9, "bold"))
        self._mic_btn.pack(side="left", padx=(0, 8))
        PillButton(btn_row, "COPY TEXT", self._on_rx_copy, bg_color="#2a3540", hover_color="#384757", fg_color=PAL["text"], border_color="#5d7082", width=124, height=40, font=(self._font_mono, 9, "bold")).pack(side="left")

        tk.Label(p, text="DECODED OUTPUT  •  ผลลัพธ์การถอดรหัส", font=(self._font_ui, 10, "bold"), fg=PAL["text"], bg=PAL["glass"]).pack(anchor="w")
        self._rx_out = tk.Text(
            p, height=6, bg=PAL["lcd"], fg=PAL["phosphor"], insertbackground=PAL["phosphor"],
            font=(self._font_mono, 12), relief="flat", padx=14, pady=12,
            highlightbackground=PAL["lcd_border"], highlightthickness=1,
        )
        self._rx_out.pack(fill="both", expand=True, pady=(6, 8))
        self._rx_badge = tk.Label(p, text="รอรับสัญญาณเสียงจากไฟล์ .WAV, Loopback หรือไมโครโฟน...", font=(self._font_mono, 9), fg=PAL["muted"], bg=PAL["glass"], anchor="w")
        self._rx_badge.pack(fill="x")

    def _build_hist_page(self) -> None:
        p = tk.Frame(self._body, bg=PAL["glass"], highlightbackground=PAL["glass_border"], highlightthickness=1, padx=18, pady=14)
        self._pages["hist"] = p
        top = tk.Frame(p, bg=PAL["glass"])
        top.pack(fill="x", pady=(0, 8))
        tk.Label(top, text="RADIO LOGBOOK  •  ประวัติการส่ง-รับ (SQLite)", font=(self._font_ui, 10, "bold"), fg=PAL["text"], bg=PAL["glass"]).pack(side="left")
        PillButton(top, "EXPORT .CSV", self._on_export_csv, bg_color=PAL["olive"], hover_color=PAL["olive_hi"], fg_color="#fff", border_color="#9cb591", width=126, height=30, radius=9, font=(self._font_mono, 8, "bold")).pack(side="right", padx=(6, 0))
        PillButton(top, "↻ REFRESH", self._refresh_history, bg_color="#2a3540", hover_color="#384757", fg_color=PAL["text"], border_color="#5d7082", width=106, height=30, radius=9, font=(self._font_mono, 8, "bold")).pack(side="right")

        self._hist_box = tk.Text(
            p, bg=PAL["entry"], fg="#cfe4f7", font=(self._font_mono, 9),
            relief="flat", padx=12, pady=10, highlightbackground=PAL["lcd_border"], highlightthickness=1,
        )
        self._hist_box.pack(fill="both", expand=True)

    def _set_state(self, led: str, color: str, msg: str, anim: bool = False) -> None:
        self._status_var.set(msg)
        self._wave_color = color
        self._anim_active = anim
        self._set_led("TX", PAL["amber"] if "TX" in led else "#334155")
        self._set_led("RX", PAL["cyan"] if led in ("RX", "LOOP", "NOISE") else "#334155")
        self._set_led("CRC", PAL["phosphor"] if led == "VERIFIED" else (PAL["red"] if led == "ERR" else "#334155"))

    # ---------- CRT OSCILLOSCOPE + CASSETTE REELS + ANALOG VU ----------
    def _tick_hardware(self) -> None:
        t = time.time()
        self._phase_t += 0.24 if self._anim_active else 0.055
        cv = self._lcd_cv
        cv.delete("all")
        w = max(360, cv.winfo_width())
        h = max(112, cv.winfo_height())

        # Frosted diagonal glass highlight
        cv.create_polygon(0, 0, w * 0.62, 0, w * 0.36, h * 0.44, 0, h * 0.44, fill="#0d221f", outline="")

        # Fine CRT phosphor reticle grid
        mid_y = 48
        gx0, gx1 = 76, w - 76
        for y in (16, 32, mid_y, 64, 80):
            col = "#1f4d42" if y == mid_y else "#102b25"
            cv.create_line(gx0, y, gx1, y, fill=col, width=1)
        step_x = max(24, int((gx1 - gx0) / 10))
        for x in range(gx0, gx1 + 1, step_x):
            cv.create_line(x, 10, x, 86, fill="#102b25", width=1)

        # Twin Mini Spinning Cassette Reels
        if self._anim_active:
            self._reel_angle = (self._reel_angle + 0.22) % (2 * math.pi)
        for rx in (40, w - 40):
            ry, rr = 48, 21
            cv.create_oval(rx - rr, ry - rr, rx + rr, ry + rr, fill="#050d0c", outline="#2f5d52", width=1.6)
            cv.create_oval(rx - 6.5, ry - 6.5, rx + 6.5, ry + 6.5, fill="#112824", outline=self._wave_color, width=1.2)
            for k in range(3):
                ang = self._reel_angle + k * (2 * math.pi / 3)
                cv.create_line(
                    rx + math.cos(ang) * 6.5, ry + math.sin(ang) * 6.5,
                    rx + math.cos(ang) * 15.5, ry + math.sin(ang) * 15.5,
                    fill=self._wave_color, width=1.9,
                )

        # TRUE DUAL-LAYER GLOWING CRT OSCILLOSCOPE TRACE!
        mode = self._mode_var.get()
        pts_main: list[float] = []
        pts_sub: list[float] = []
        amp = 28.0 if self._anim_active else 6.5
        span = max(80, gx1 - gx0)
        for x in range(gx0, gx1 + 1, 3):
            u = (x - gx0) / span
            # Smooth Gaussian-like window tapering to zero at edges
            env = math.sin(math.pi * u) ** 0.75
            if mode == "morse" and self._anim_active:
                gate = 1.0 if math.sin(self._phase_t * 1.9 + u * 12) > -0.1 else 0.08
                y1 = math.sin(u * 38.0 - self._phase_t * 4.5) * amp * env * gate
                y2 = math.sin(u * 19.0 + self._phase_t * 2.0) * (amp * 0.25) * env
            else:
                fm = math.sin(u * 9.0 + self._phase_t * 1.6) * (3.2 if self._anim_active else 0.6)
                y1 = math.sin(u * 26.0 - self._phase_t * 3.1 + fm) * amp * env
                y2 = math.cos(u * 16.0 + self._phase_t * 1.9) * (amp * 0.34) * env
            pts_main.extend([x, mid_y - y1])
            pts_sub.extend([x, mid_y - y2])

        if len(pts_main) >= 4:
            # Soft secondary harmonic trace
            cv.create_line(*pts_sub, fill="#195c4a", width=1.5, smooth=True)
            # Outer phosphor bloom halo
            cv.create_line(*pts_main, fill=PAL["lcd_glow"], width=6.0, smooth=True)
            # Razor-sharp luminous CRT core trace
            cv.create_line(*pts_main, fill=self._wave_color, width=2.0, smooth=True)

        # Top-right SNR readout on LCD
        cv.create_text(gx1 - 4, 14, text=self._snr_text, anchor="e", fill="#73b8a6", font=(self._font_mono, 7, "bold"))
        cv.create_text(gx0 + 4, 14, text="CRT SCOPE • CH1", anchor="w", fill="#508779", font=(self._font_mono, 6, "bold"))

        # Bottom LCD status strip
        cv.create_line(12, h - 25, w - 12, h - 25, fill="#1f3b35", width=1)
        cv.create_text(14, h - 12, text=self._status_var.get(), anchor="w", fill=self._wave_color, font=(self._font_mono, 8, "bold"))

        # Analog VU Needle Meter
        vc = self._vu_cv
        vc.delete("all")
        vc.create_arc(16, 12, 136, 122, start=30, extent=120, style="arc", outline="#2d2620", width=1.6)
        vc.create_arc(16, 12, 136, 122, start=30, extent=32, style="arc", outline=PAL["red"], width=2.8)
        for deg in range(30, 151, 20):
            r = math.radians(deg)
            vc.create_line(76 + math.cos(r) * 45, 67 - math.sin(r) * 45, 76 + math.cos(r) * 52, 67 - math.sin(r) * 52, fill="#2d2620", width=1.2)
        vc.create_text(76, 35, text="VU", fill="#4a4035", font=(self._font_mono, 8, "bold"))
        target_vu = (0.48 + 0.44 * abs(math.sin(t * 6.5))) if self._anim_active else (0.10 + 0.04 * math.sin(t * 2.0))
        self._vu_level += (target_vu - self._vu_level) * 0.25
        nr = math.radians(148 - self._vu_level * 116)
        vc.create_line(76, 60, 76 + math.cos(nr) * 47, 60 - math.sin(nr) * 47, fill="#b91c1c", width=2)
        vc.create_oval(71, 55, 81, 65, fill="#1f2937", outline="#6b7280", width=1)

        self.after(50, self._tick_hardware)

    def _gather_tx(self):
        text = self._tx_text.get("1.0", "end").strip()
        pw = self._tx_pw.get()
        mode = self._mode_var.get()
        ttl = int(self._ttl_var.get() or "0")
        stego = bool(self._stego_var.get())
        return text, pw, mode, ttl, stego

    def _on_tx_play(self) -> None:
        text, pw, mode, ttl, stego = self._gather_tx()
        try:
            pcm, meta = encode_packet(text, mode, pw, ttl_minutes=ttl, stego_mask=stego)
        except Exception as exc:
            messagebox.showerror("AudioCipher", str(exc))
            return
        extra = f" · MORSE: {meta['morse'][:36]}" if mode == "morse" else f" · CRC {meta['crc']}" + (f" · TTL {ttl}m" if ttl else "") + (" · STEGO" if stego else "")
        self._set_state("TX", PAL["amber"], f"TX ACTIVE  •  {mode.upper()}  •  {meta['duration_s']}s{extra}", anim=True)
        self._tx_info.configure(text=f"ส่งสำเร็จ · {mode.upper()} · {meta['payload_bytes']} B · {meta['duration_s']}s{extra}")
        add_log("TX-PLAY", mode, meta["encrypted"], meta["payload_bytes"], meta["crc"], "-", "OK", text)
        play_pcm_async(pcm, lambda: self.after(0, lambda: self._set_state("VERIFIED", PAL["phosphor"], f"TX COMPLETE  •  {meta['duration_s']}s ✓", anim=False)))

    def _on_tx_save(self) -> None:
        text, pw, mode, ttl, stego = self._gather_tx()
        try:
            pcm, meta = encode_packet(text, mode, pw, ttl_minutes=ttl, stego_mask=stego)
        except Exception as exc:
            messagebox.showerror("AudioCipher", str(exc))
            return
        path = filedialog.asksaveasfilename(title="บันทึกไฟล์เสียง AudioCipher (.wav)", defaultextension=".wav", initialfile=f"audiocipher_{mode}.wav", filetypes=[("WAV Audio", "*.wav")])
        if not path:
            return
        save_wav(path, pcm)
        add_log("TX-WAV", mode, meta["encrypted"], meta["payload_bytes"], meta["crc"], "-", "SAVED", os.path.basename(path))
        self._set_state("VERIFIED", PAL["cyan"], f"SAVED  •  {os.path.basename(path)} ({meta['duration_s']}s)", anim=False)
        self._tx_info.configure(text=f"บันทึกไฟล์แล้ว: {path}")

    def _on_tx_loopback(self) -> None:
        text, pw, mode, ttl, stego = self._gather_tx()
        if mode == "morse":
            m = text_to_morse(text)
            self._rx_out.delete("1.0", "end")
            self._rx_out.configure(fg=PAL["phosphor"])
            self._rx_out.insert("1.0", f"{text}\n\nMORSE CW:\n{m}")
            self._rx_badge.configure(text=f"✓ MORSE CW ENCODED (780 Hz) — กด TX SEND เพื่อฟังเสียงรหัสมอร์ส!", fg=PAL["phosphor"])
            self._set_state("VERIFIED", PAL["phosphor"], f"MORSE CW  •  {m[:40]}", anim=False)
            self._show_tab("rx")
            return
        try:
            pcm, _ = encode_packet(text, mode, pw, ttl_minutes=ttl, stego_mask=stego)
        except Exception as exc:
            messagebox.showerror("AudioCipher", str(exc))
            return
        self._set_state("LOOP", PAL["amber"], "LOOPBACK  •  กำลังเข้ารหัส → เสียง FSK → ถอดรหัส...", anim=True)
        samples = [v / 32768.0 for v in struct.unpack(f"<{len(pcm) // 2}h", pcm)]
        res = decode_samples(samples, SAMPLE_RATE, password=pw, prefer_mode=mode)
        self._show_rx_result(res, source="Loopback" + (" + Stego" if stego else ""))
        self._show_tab("rx")

    def _on_tx_noise_test(self) -> None:
        text, pw, mode, ttl, stego = self._gather_tx()
        if mode == "morse":
            messagebox.showinfo("Noise Test", "กรุณาสลับ FREQ DIAL เป็น AUDIBLE หรือ STEALTH เพื่อทดสอบ CRC-16 + SNR ผ่านคลื่นรบกวนครับ")
            return
        try:
            pcm, _ = encode_packet(text, mode, pw, ttl_minutes=ttl, stego_mask=stego)
            noisy = inject_noise(pcm, amp=0.06)
        except Exception as exc:
            messagebox.showerror("AudioCipher", str(exc))
            return
        self._set_state("NOISE", PAL["amber"], "NOISE TEST  •  เติมเสียงซ่า ±6% แล้วถอดรหัสพิสูจน์ CRC-16...", anim=True)
        samples = [v / 32768.0 for v in struct.unpack(f"<{len(noisy) // 2}h", noisy)]
        res = decode_samples(samples, SAMPLE_RATE, password=pw, prefer_mode=mode)
        self._show_rx_result(res, source="Noise ±6% Test")
        self._show_tab("rx")

    def _on_rx_open_wav(self) -> None:
        path = filedialog.askopenfilename(title="เลือกไฟล์เสียง AudioCipher (.wav)", filetypes=[("WAV Audio", "*.wav")])
        if not path:
            return
        self._set_state("RX", PAL["amber"], f"DECODING  •  {os.path.basename(path)}...", anim=True)
        try:
            samples, sr = load_wav_samples(path)
            res = decode_samples(samples, sr, password=self._rx_pw.get(), prefer_mode=self._mode_var.get())
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
        self._show_rx_result(res, source=os.path.basename(path))

    def _on_rx_toggle_mic(self) -> None:
        if not HAS_SD:
            messagebox.showinfo("โหมดไมโครโฟนสด", "เครื่องนี้ยังไม่ได้ติดตั้ง sounddevice\n\nติดตั้งได้ด้วย:\n  pip install sounddevice numpy\n\nระหว่างนี้ใช้ปุ่ม 'OPEN .WAV' / 'LOOPBACK' / 'NOISE TEST' ได้ทันทีครับ!")
            return
        if self._listening:
            self._listening = False
            self._mic_btn.set_text("●  LIVE MIC")
            self._set_state("RX", PAL["amber"], "DECODING  •  กำลังถอดรหัสจากไมโครโฟน...", anim=True)
            buf = list(self._rx_buffer)
            self._rx_buffer.clear()
            res = decode_samples(buf, SAMPLE_RATE, password=self._rx_pw.get(), prefer_mode=self._mode_var.get())
            self._show_rx_result(res, source="Microphone")
        else:
            self._rx_buffer.clear()
            self._listening = True
            self._mic_btn.set_text("■  STOP & DECODE")
            self._set_state("RX", PAL["red"], "LISTENING  •  กำลังฟังสดจากไมโครโฟน...", anim=True)

            def _record():
                def cb(indata, frames, time_info, status):
                    if self._listening:
                        self._rx_buffer.extend(indata[:, 0].tolist())
                with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, callback=cb):
                    while self._listening:
                        time.sleep(0.08)

            threading.Thread(target=_record, daemon=True).start()

    def _show_rx_result(self, res: dict, source: str) -> None:
        self._rx_out.delete("1.0", "end")
        snr = res.get("snr_db")
        qual = res.get("quality")
        snr_str = f"{snr} dB" if snr is not None else "-"
        self._snr_text = f"SNR {snr_str}" if snr is not None else "SNR -- dB"
        if snr is not None and qual is not None:
            self._rx_snr_lbl.configure(text=f"SIGNAL: {snr} dB  |  QUALITY: {qual}%")
        if res.get("ok"):
            self._rx_out.configure(fg=PAL["phosphor"])
            self._rx_out.insert("1.0", res["text"])
            enc_lbl = "ENCRYPTED (HMAC OK)" if res.get("encrypted") else "PLAIN"
            ttl_lbl = f"  ·  TTL: {res['ttl_note']}" if res.get("ttl_note") else ""
            self._rx_badge.configure(text=f"✓ VERIFIED  ·  {source}  ·  {res['mode'].upper()}  ·  {enc_lbl}  ·  CRC {res['crc']}{ttl_lbl}", fg=PAL["phosphor"])
            self._set_state("VERIFIED", PAL["phosphor"], f"RX VERIFIED ✓  •  {res['mode'].upper()}  •  SNR {snr_str}  •  CRC {res['crc']}", anim=False)
            add_log("RX", res["mode"], res.get("encrypted", False), res["payload_bytes"], res["crc"], snr_str, "OK", res["text"])
        else:
            err = res.get("error", "ถอดรหัสไม่สำเร็จ")
            self._rx_out.configure(fg=PAL["red"])
            self._rx_out.insert("1.0", err)
            self._rx_badge.configure(text=f"✕ {err}", fg=PAL["red"])
            self._set_state("ERR", PAL["red"], f"ERR  •  {err}", anim=False)
            add_log("RX", res.get("mode", "-"), False, 0, res.get("crc", "-"), snr_str, "EXP" if res.get("expired") else "FAIL", err)

    def _on_rx_copy(self) -> None:
        txt = self._rx_out.get("1.0", "end").strip()
        if txt:
            self.clipboard_clear()
            self.clipboard_append(txt)
            self._set_state("OK", PAL["cyan"], "COPIED  •  คัดลอกข้อความลงคลิปบอร์ดแล้ว", anim=False)

    def _on_export_csv(self) -> None:
        path = filedialog.asksaveasfilename(title="Export Radio Logbook (CSV)", defaultextension=".csv", initialfile="audiocipher_logbook.csv", filetypes=[("CSV File", "*.csv")])
        if not path:
            return
        n = export_logs_csv(path)
        messagebox.showinfo("Export CSV", f"ส่งออกประวัติเรียบร้อยแล้ว ({n} รายการ)\n{path}")

    def _refresh_history(self) -> None:
        rows = fetch_logs()
        self._hist_box.delete("1.0", "end")
        if not rows:
            self._hist_box.insert("1.0", "(ยังไม่มีประวัติการส่ง-รับ)")
            return
        header = f"{'เวลา':<20} {'ทิศ':<8} {'โหมด':<8} {'รหัส':<5} {'B':>4} {'CRC':<7} {'SNR':<8} {'ผล':<6} ข้อความ\n" + "─" * 96 + "\n"
        self._hist_box.insert("end", header)
        for ts, drc, mode, enc, blen, crc, snr, st, prev in rows:
            self._hist_box.insert("end", f"{ts:<20} {drc:<8} {mode:<8} {'LOCK' if enc else 'OPEN':<5} {blen:>4} {crc:<7} {snr:<8} {st:<6} {prev}\n")


if __name__ == "__main__":
    app = AudioCipherApp()
    app.mainloop()
