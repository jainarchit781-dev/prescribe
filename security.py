"""Security primitives: TOTP 2FA, HMAC QR signing, hash-chained audit log, rate limiter."""

import base64
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from urllib.parse import quote

from reportlab.graphics import renderSVG
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing


# ---------------------------------------------------------------------------
# RFC 6238 TOTP Two-Factor Authentication (pure Python)
# ---------------------------------------------------------------------------
def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _normalize_b32(secret: str) -> bytes:
    s = (secret or "").strip().replace(" ", "").upper()
    pad = (-len(s)) % 8
    return base64.b32decode(s + ("=" * pad), casefold=True)


def totp_code(secret: str, for_time: int | None = None, interval: int = 30, digits: int = 6) -> str:
    ts = int(time.time() if for_time is None else for_time)
    counter = ts // interval
    key = _normalize_b32(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return f"{code_int:0{digits}d}"


def verify_totp(secret: str, candidate: str, window: int = 1, interval: int = 30) -> bool:
    cleaned = "".join(ch for ch in (candidate or "") if ch.isdigit())
    if len(cleaned) != 6 or not secret:
        return False
    now = int(time.time())
    try:
        for step in range(-window, window + 1):
            expected = totp_code(secret, for_time=now + step * interval, interval=interval)
            if hmac.compare_digest(expected, cleaned):
                return True
    except Exception:
        return False
    return False


def totp_uri(secret: str, email: str, issuer: str = "Prescribe") -> str:
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


def generate_recovery_codes(count: int = 6) -> list[str]:
    return [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(count)]


# ---------------------------------------------------------------------------
# QR Code SVG Rendering (via ReportLab QrCodeWidget -> inline SVG data URI)
# ---------------------------------------------------------------------------
def qr_svg_data_uri(payload: str, size: int = 160) -> str:
    widget = qr.QrCodeWidget(payload)
    bounds = widget.getBounds()
    w = bounds[2] - bounds[0]
    h = bounds[3] - bounds[1]
    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(widget)
    svg_str = renderSVG.drawToString(d)
    b64 = base64.b64encode(svg_str.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


# ---------------------------------------------------------------------------
# Cryptographic Prescription Hashing & Signed QR Tokens
# ---------------------------------------------------------------------------
def compute_rx_content_hash(
    *,
    rx_code: str,
    doctor_id: int,
    patient_id: int,
    version: int,
    diagnosis: str,
    notes: str,
    follow_up: str,
    items: list[dict],
) -> str:
    canonical = json.dumps(
        {
            "rx_code": rx_code,
            "doctor_id": int(doctor_id),
            "patient_id": int(patient_id),
            "version": int(version),
            "diagnosis": (diagnosis or "").strip(),
            "notes": (notes or "").strip(),
            "follow_up": follow_up or "",
            "items": [
                {
                    "medicine": (it.get("medicine") or "").strip(),
                    "dosage": (it.get("dosage") or "").strip(),
                    "frequency": (it.get("frequency") or "").strip(),
                    "duration": (it.get("duration") or "").strip(),
                    "timing": (it.get("timing") or "").strip(),
                }
                for it in items
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sign_rx_token(rx_id: int, rx_code: str, version: int, content_hash: str, secret_key: str) -> str:
    """Produce compact HMAC-SHA256 verification token embedded in prescription QR codes."""
    body = f"{rx_id}.{rx_code}.{version}.{content_hash[:16]}"
    sig = hmac.new(secret_key.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{body}.{sig}"


def verify_rx_token(token: str, secret_key: str) -> dict | None:
    """Verify HMAC signature on a scanned QR token; returns parsed parts or None."""
    parts = (token or "").strip().split(".")
    if len(parts) != 5:
        return None
    rx_id_s, rx_code, ver_s, hash16, sig = parts
    if not (rx_id_s.isdigit() and ver_s.isdigit()):
        return None
    body = f"{rx_id_s}.{rx_code}.{ver_s}.{hash16}"
    expected_sig = hmac.new(secret_key.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(expected_sig, sig):
        return None
    return {
        "rx_id": int(rx_id_s),
        "rx_code": rx_code,
        "version": int(ver_s),
        "hash16": hash16,
    }


# ---------------------------------------------------------------------------
# Tamper-Evident Hash-Chained Audit Log
# ---------------------------------------------------------------------------
GENESIS_HASH = "0" * 64
_audit_lock = threading.Lock()


def compute_audit_hash(
    *,
    seq: int,
    prev_hash: str,
    created_at_iso: str,
    actor_id: int | None,
    actor_email: str,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    details: str,
) -> str:
    payload = "|".join([
        str(seq),
        prev_hash,
        created_at_iso,
        str(actor_id or ""),
        actor_email or "",
        actor_role or "",
        action or "",
        target_type or "",
        str(target_id or ""),
        details or "",
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_audit(
    db,
    AuditLog,
    *,
    actor_id: int | None = None,
    actor_email: str = "system",
    actor_role: str = "system",
    action: str,
    target_type: str = "",
    target_id: str = "",
    details: str = "",
    ip_address: str = "",
):
    with _audit_lock:
        last = AuditLog.query.order_by(AuditLog.seq.desc()).first()
        seq = (last.seq + 1) if last else 1
        prev_hash = last.entry_hash if last else GENESIS_HASH
        ts = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        ts_iso = ts.isoformat()
        entry_hash = compute_audit_hash(
            seq=seq,
            prev_hash=prev_hash,
            created_at_iso=ts_iso,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            details=details,
        )
        entry = AuditLog(
            seq=seq,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=ts,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            details=details,
            ip_address=ip_address,
        )
        db.session.add(entry)
        db.session.commit()
        return entry


def verify_audit_chain(entries) -> dict:
    """Verify hash-chain integrity across ordered AuditLog rows."""
    expected_prev = GENESIS_HASH
    expected_seq = 1
    for e in entries:
        if e.seq != expected_seq or e.prev_hash != expected_prev:
            return {
                "valid": False,
                "total": len(entries),
                "broken_seq": e.seq,
                "reason": f"Chain link mismatch at seq #{e.seq}",
            }
        recomputed = compute_audit_hash(
            seq=e.seq,
            prev_hash=e.prev_hash,
            created_at_iso=e.created_at.replace(microsecond=0).isoformat(),
            actor_id=e.actor_id,
            actor_email=e.actor_email,
            actor_role=e.actor_role,
            action=e.action,
            target_type=e.target_type,
            target_id=e.target_id,
            details=e.details,
        )
        if not hmac.compare_digest(recomputed, e.entry_hash):
            return {
                "valid": False,
                "total": len(entries),
                "broken_seq": e.seq,
                "reason": f"Hash mismatch (tampered payload) at seq #{e.seq}",
            }
        expected_prev = e.entry_hash
        expected_seq += 1
    return {"valid": True, "total": len(entries), "broken_seq": None, "reason": None}


# ---------------------------------------------------------------------------
# Sliding-Window Rate Limiter
# ---------------------------------------------------------------------------
class SlidingRateLimiter:
    def __init__(self, max_attempts: int = 5, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_limited(self, key: str) -> tuple[bool, int]:
        now = time.time()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_attempts:
                retry_after = max(1, int(q[0] + self.window_seconds - now))
                return True, retry_after
            return False, 0

    def record_failure(self, key: str) -> None:
        now = time.time()
        with self._lock:
            self._hits[key].append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
