#!/usr/bin/env python3
"""
Self-contained native Yandex Music plugin for Daily Discovery (PLUGIN_API_VERSION = 1).

Targets MarshalX/yandex-music-api >= 3.2.0 (with cryptography for encraw).
Requires ffprobe for mandatory stream verification; ffmpeg is used for lossless remux & tagging.
Downloads and decrypts streams in RAM without passing --token in /proc/<pid>/cmdline.

Companion repository:
  https://github.com/jeiwan10/DailyDiscoveryNavidrome-yamdl-native

Notice:
  This plugin is NOT a DRM circumvention tool. Unofficial third-party clients
  may violate Yandex Music Terms of Service and affect your linked Yandex ID.
  Use at your own responsibility (secondary account recommended).
"""
from __future__ import annotations

import contextlib
import errno
import importlib.metadata
import json
import os
import random
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

PLUGIN_API_VERSION = 1
PLUGIN_VERSION = "1.3.2"

_ALLOWED_HOSTS = {
    "music.yandex.ru",
    "music.yandex.com",
    "music.yandex.by",
    "music.yandex.kz",
}
_LOSSLESS_API_CODECS = {"flac", "flac-mp4", "alac", "alac-mp4", "wav", "ape", "wv", "pcm"}
_LOSSLESS_FFPROBE_CODECS = {
    "flac", "alac", "wavpack", "ape", "tta", "wmalossless", "tak", "shorten", "truehd", "mlp"
}
_LOSSY_FFPROBE_CODECS = {
    "mp3", "aac", "vorbis", "opus", "wmav1", "wmav2", "ac3", "eac3", "speex", "amr_nb", "amr_wb", "mp2"
}
_WIN_BAD_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')
_WIN_RESERVED_RE = re.compile(
    r"^(?:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])$",
    re.IGNORECASE,
)


def _sanitized_media_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    env.setdefault("LANG", "C.UTF-8")
    return env


def _safe_component(val: str, fallback: str = "Unknown", max_len: int = 140) -> str:
    s = _WIN_BAD_CHARS_RE.sub(" ", str(val or ""))
    s = re.sub(r"\s+", " ", s).strip(" ")
    if s.startswith("."):
        s = "_" + s[1:]
    s = s.rstrip(" .")
    if max_len > 0 and len(s) > max_len:
        s = s[:max_len]
    while len(s.encode("utf-8")) > 200:
        s = s[:-1]
    s = s.rstrip(" .")
    if not s or s in (".", ".."):
        return fallback
    head, dot, tail = s.partition(".")
    if _WIN_RESERVED_RE.fullmatch(head):
        s = f"{head}_{dot}{tail}"
    return s


def _redact(text: str, secrets_list: list[str]) -> str:
    out = str(text or "")
    for sec in sorted({s for s in secrets_list if s and len(s) >= 6}, key=len, reverse=True):
        out = out.replace(sec, "<REDACTED>")
    out = re.sub(r"((?:authorization|proxy-authorization)\s*[:=]\s*(?:bearer|token|oauth|basic)\s+)[^\s\"'<>]+", r"\1<REDACTED>", out, flags=re.IGNORECASE)
    out = re.sub(r"(--token(?:=|\s+))[^\s\"'<>]+", r"\1<REDACTED>", out, flags=re.IGNORECASE)
    out = re.sub(r"\by0_[A-Za-z0-9_-]{16,}\b", "<REDACTED>", out)
    out = re.sub(r"((?:https?|socks5h?)://)[^/\s@:]+:[^/\s@]+@", r"\1<REDACTED>@", out, flags=re.IGNORECASE)
    return out


def _log(
    log_fn: Callable[[str, str], None] | None,
    msg: str,
    level: str = "INFO",
    secrets_list: list[str] | None = None,
) -> None:
    if log_fn is None:
        return
    clean = _redact(msg, secrets_list or [])
    with contextlib.suppress(Exception):
        log_fn(clean, level)


def _sleep_interruptible(seconds: float, cancel_event: threading.Event | None) -> bool:
    delay = max(0.0, float(seconds))
    if delay <= 0:
        return bool(cancel_event and cancel_event.is_set())
    if cancel_event is not None:
        return cancel_event.wait(timeout=delay)
    time.sleep(delay)
    return False


def _run_cancellable_cmd(
    cmd: list[str],
    *,
    timeout: int = 30,
    cancel_event: threading.Event | None = None,
    max_output_bytes: int = 16384,
) -> tuple[int, str, bool]:
    """Runs local media helper with sanitized env, pgid kill on cancel/timeout, and bounded output."""
    proc = subprocess.Popen(
        cmd,
        env=_sanitized_media_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    def _drain(pipe, sink: list[bytes]) -> None:
        total = 0
        try:
            while True:
                chunk = pipe.read(4096)
                if not chunk:
                    break
                if total < max_output_bytes:
                    keep = chunk[: max_output_bytes - total]
                    sink.append(keep)
                    total += len(keep)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + max(1, int(timeout))
    cancelled = False
    rc = -1
    try:
        while True:
            polled = proc.poll()
            if polled is not None:
                rc = polled
                break
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGTERM)
                time.sleep(0.4)
                if proc.poll() is None:
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    proc.wait(timeout=3)
                rc = -2
                break
            if time.monotonic() >= deadline:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGTERM)
                time.sleep(0.4)
                if proc.poll() is None:
                    with contextlib.suppress(OSError):
                        os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    proc.wait(timeout=3)
                rc = -1
                break
            time.sleep(0.15)
    finally:
        t_out.join(timeout=2)
        t_err.join(timeout=2)

    stdout_txt = b"".join(out_chunks).decode("utf-8", errors="replace")
    return rc, stdout_txt, cancelled


def _move_unique_atomic(src: Path, dst_dir: Path, stem: str, suffix: str) -> Path:
    dst_dir.mkdir(parents=True, exist_ok=True)
    idx = 0
    while True:
        cand = dst_dir / (f"{stem}{suffix}" if idx == 0 else f"{stem}_{idx}{suffix}")
        idx += 1
        try:
            os.link(src, cand)
            src.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(cand, 0o644)
            return cand.resolve()
        except FileExistsError:
            continue
        except OSError as exc:
            if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.EACCES):
                raise
            tmp = dst_dir / f".yn_tmp_{os.getpid()}_{os.urandom(4).hex()}{suffix}"
            try:
                shutil.copy2(str(src), str(tmp))
                while True:
                    cand_x = dst_dir / (f"{stem}{suffix}" if idx == 0 else f"{stem}_{idx}{suffix}")
                    idx += 1
                    try:
                        os.link(tmp, cand_x)
                        tmp.unlink(missing_ok=True)
                        src.unlink(missing_ok=True)
                        with contextlib.suppress(OSError):
                            os.chmod(cand_x, 0o644)
                        return cand_x.resolve()
                    except FileExistsError:
                        continue
            except Exception:
                tmp.unlink(missing_ok=True)
                raise


def _check_crypto() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def get_capabilities() -> dict[str, Any]:
    """Reports split SDK / probe / tag / overall readiness before any download starts."""
    ym_ver = ""
    sdk_ready = False
    has_crypto = _check_crypto()
    has_ffmpeg = shutil.which("ffmpeg") is not None
    has_ffprobe = shutil.which("ffprobe") is not None
    reason = "ok"
    try:
        import yandex_music
        from yandex_music import Track

        try:
            ym_ver = importlib.metadata.version("yandex-music")
        except Exception:
            ym_ver = str(getattr(yandex_music, "__version__", "unknown"))
        sdk_ready = hasattr(Track, "get_file_info")
        if not sdk_ready:
            reason = f"yandex-music {ym_ver} lacks Track.get_file_info (need >=3.2.0)"
    except ImportError:
        reason = "yandex-music package is not installed"

    if sdk_ready and not has_ffprobe:
        reason = "ffprobe binary is required for mandatory audio stream verification"

    ready = bool(sdk_ready and has_ffprobe)
    return {
        "ready": ready,
        "sdk_ready": sdk_ready,
        "probe_ready": has_ffprobe,
        "tag_ready": has_ffmpeg,
        "crypto_ready": has_crypto,
        "plugin_version": PLUGIN_VERSION,
        "api_version": PLUGIN_API_VERSION,
        "yandex_music_version": ym_ver,
        "lossless": ready,
        "lossless_only": False,
        "crypto": has_crypto,
        "ffmpeg": has_ffmpeg,
        "ffprobe": has_ffprobe,
        "reason": reason,
    }


def _create_client(token: str, proxy: str, timeout: int):
    from yandex_music import Client
    from yandex_music.utils.request import Request as YMRequest

    req_kwargs: dict[str, Any] = {"timeout": max(15, int(timeout))}
    if proxy:
        req_kwargs["proxy_url"] = proxy
    try:
        req = YMRequest(**req_kwargs)
    except TypeError:
        req = YMRequest(proxy_url=proxy) if proxy else YMRequest()
    return Client(token, request=req).init()


def _parse_url_tracks(client: Any, url: str) -> list[Any]:
    sp = urlsplit((url or "").strip())
    if sp.scheme.lower() != "https" or sp.username is not None or sp.password is not None:
        raise ValueError("Unsupported Yandex Music URL")
    try:
        if sp.port not in (None, 443):
            raise ValueError("Unsupported Yandex Music URL port")
    except ValueError as exc:
        raise ValueError("Unsupported Yandex Music URL port") from exc
    if (sp.hostname or "").lower() not in _ALLOWED_HOSTS:
        raise ValueError("Unsupported Yandex Music URL")
    parts = [p for p in sp.path.split("/") if p]

    if len(parts) >= 4 and parts[0] == "album" and parts[2] == "track" and parts[3].isdigit():
        tid = f"{parts[3]}:{parts[1]}" if parts[1].isdigit() else parts[3]
        tracks = client.tracks([tid]) or []
        return [t for t in tracks if t is not None]

    if len(parts) >= 2 and parts[0] == "track" and parts[1].isdigit():
        tracks = client.tracks([parts[1]]) or []
        return [t for t in tracks if t is not None]

    if (len(parts) >= 4 and parts[0] == "users" and parts[2] == "playlists" and parts[3].isdigit()) or (
        len(parts) >= 2 and parts[0] == "playlists" and hasattr(client, "playlist")
    ):
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", parts[1]):
            raise ValueError("Invalid Yandex Music playlist identifier")
        if parts[0] == "playlists":
            pl = client.playlist(parts[1])
        else:
            pl = client.users_playlists(int(parts[3]), parts[1])
        if pl is None:
            raise ValueError("Playlist not found or access denied")
        shorts = getattr(pl, "tracks", None) or []
        ids: list[str] = []
        for ts in shorts:
            t_obj = getattr(ts, "track", None)
            if t_obj is not None and getattr(t_obj, "id", None):
                albs = getattr(t_obj, "albums", None) or []
                aid = getattr(albs[0], "id", None) if albs else None
                ids.append(f"{t_obj.id}:{aid}" if aid else str(t_obj.id))
            else:
                raw_id = getattr(ts, "track_id", None) or getattr(ts, "id", None)
                if raw_id:
                    ids.append(str(raw_id))
        out: list[Any] = []
        for start in range(0, len(ids), 100):
            batch = client.tracks(ids[start : start + 100]) or []
            out.extend([t for t in batch if t is not None])
        return out

    if len(parts) >= 2 and parts[0] == "album" and parts[1].isdigit():
        alb = client.albums_with_tracks(int(parts[1]))
        out = []
        for vol in getattr(alb, "volumes", None) or []:
            for trk in vol or []:
                if trk is not None:
                    out.append(trk)
        return out

    raise ValueError(f"Unsupported Yandex Music path: {sp.path}")


def _extract_meta(track: Any) -> dict[str, Any]:
    artists_objs = getattr(track, "artists", None) or []
    artist_names = [str(a.name).strip() for a in artists_objs if getattr(a, "name", None)]
    track_artist = ", ".join(artist_names) if artist_names else "Unknown Artist"

    albums = getattr(track, "albums", None) or []
    alb0 = albums[0] if albums else None
    album_title = str(getattr(alb0, "title", "") or "").strip() if alb0 else "Unknown Album"
    alb_artists_objs = (getattr(alb0, "artists", None) or []) if alb0 else []
    alb_artist_names = [str(a.name).strip() for a in alb_artists_objs if getattr(a, "name", None)]
    album_artist = ", ".join(alb_artist_names) if alb_artist_names else track_artist

    pos = getattr(alb0, "track_position", None) if alb0 else None
    trk_num = getattr(pos, "index", None) if pos else None
    disc_num = getattr(pos, "volume", None) if pos else None
    year_val = getattr(alb0, "year", None) if alb0 else None
    genre_val = str(getattr(alb0, "genre", "") or "").strip() if alb0 else ""
    title = str(getattr(track, "title", "") or "").strip() or f"track_{getattr(track, 'id', 'unknown')}"
    version = str(getattr(track, "version", "") or "").strip()
    if version and version.lower() not in title.lower():
        title = f"{title} ({version})"

    return {
        "track_artist": track_artist,
        "album_artist": album_artist,
        "album": album_title,
        "title": title,
        "track_num": int(trk_num) if isinstance(trk_num, int) and trk_num > 0 else 0,
        "disc_num": int(disc_num) if isinstance(disc_num, int) and disc_num > 0 else 0,
        "year": str(year_val) if year_val else "",
        "genre": genre_val,
    }


def _probe_audio_codec(path: Path, cancel_event: threading.Event | None = None) -> str:
    """Returns verified lowercase audio codec name, or '' if missing/fake/corrupt/cancelled."""
    if shutil.which("ffprobe") is None:
        return ""
    try:
        rc, stdout_txt, cancelled = _run_cancellable_cmd(
            [
                "ffprobe",
                "-v", "error",
                "-select_streams", "a:0",
                "-show_entries", "stream=codec_name,sample_rate,channels,duration:format=duration",
                "-of", "json",
                str(path),
            ],
            timeout=20,
            cancel_event=cancel_event,
        )
        if cancelled or rc != 0 or not stdout_txt.strip():
            return ""
        info = json.loads(stdout_txt)
        streams = info.get("streams") or []
        if not streams or not isinstance(streams[0], dict):
            return ""
        st0 = streams[0]
        codec = str(st0.get("codec_name") or "").strip().lower()
        if not codec:
            return ""
        try:
            sr = int(st0.get("sample_rate") or 0)
            ch = int(st0.get("channels") or 0)
        except (TypeError, ValueError):
            return ""
        if sr <= 0 or ch <= 0:
            return ""

        # Verify actual audio data decoding (strictly rejects fake text/corrupted files)
        if shutil.which("ffmpeg") is not None:
            rc_dec, _, dec_cancelled = _run_cancellable_cmd(
                [
                    "ffmpeg",
                    "-v", "error",
                    "-xerror",
                    "-i", str(path),
                    "-t", "0.25",
                    "-map", "0:a:0",
                    "-f", "null",
                    "-",
                ],
                timeout=20,
                cancel_event=cancel_event,
            )
            if dec_cancelled or rc_dec != 0:
                return ""
        else:
            rc_pkt, pkt_out, pkt_cancelled = _run_cancellable_cmd(
                [
                    "ffprobe",
                    "-v", "error",
                    "-select_streams", "a:0",
                    "-read_intervals", "%+1",
                    "-show_entries", "packet=size",
                    "-of", "json",
                    str(path),
                ],
                timeout=20,
                cancel_event=cancel_event,
            )
            if pkt_cancelled or rc_pkt != 0 or not pkt_out.strip():
                return ""
            pkts = (json.loads(pkt_out).get("packets") or [])
            if not pkts or sum(int(p.get("size") or 0) for p in pkts if isinstance(p, dict)) <= 0:
                return ""
        return codec
    except Exception:
        return ""


def _is_lossless_ffprobe_codec(codec_name: str) -> bool:
    c = (codec_name or "").strip().lower()
    return c in _LOSSLESS_FFPROBE_CODECS or c.startswith(("pcm_", "dsd_"))


def _is_valid_audio_ffprobe_codec(codec_name: str) -> bool:
    c = (codec_name or "").strip().lower()
    if not c:
        return False
    return _is_lossless_ffprobe_codec(c) or c in _LOSSY_FFPROBE_CODECS


def _raw_ext_for_api_codec(codec: str) -> str:
    c = (codec or "").strip().lower()
    if c == "flac":
        return ".flac"
    if c in ("flac-mp4", "alac-mp4"):
        return ".mp4"
    if c == "alac":
        return ".m4a"
    if c == "wav":
        return ".wav"
    if c == "ape":
        return ".ape"
    if c == "wv":
        return ".wv"
    return ".bin"


def _classify_exception(exc: Exception, secrets_list: list[str]) -> tuple[str, str]:
    msg = _redact(str(exc), secrets_list)[:160]
    low = msg.lower()
    if any(k in low for k in ("401", "403", "unauthorized", "forbidden", "invalid token", "invalid_token", "bad token", "token expired", "token is invalid")):
        return "auth_error", msg
    if any(k in low for k in ("429", "timed out", "timeout", "connection", "ssl", "temporary failure", "502", "503", "504")):
        return "network_error", msg
    return "network_error", msg


def _fetch_lossless_only(
    track: Any,
    stage_dir: Path,
    timeout: int,
    secrets_list: list[str],
    cancel_event: threading.Event | None = None,
) -> tuple[str, str, str]:
    """
    Strictly downloads and ffprobe-verifies a lossless stream via Track.get_file_info().
    Returns (status_code, downloaded_path_or_err, api_codec) where status_code is one of:
      'ok' | 'lossless_unavailable' | 'auth_error' | 'network_error' | 'invalid_media' | 'missing_dependency' | 'cancelled'
    """
    if not hasattr(track, "get_file_info"):
        return "missing_dependency", "yandex-music lacks Track.get_file_info (upgrade to >=3.2.0[crypto])", ""
    if shutil.which("ffprobe") is None:
        return "missing_dependency", "ffprobe binary is required for lossless verification", ""

    has_crypto = _check_crypto()
    attempts: list[tuple[list[str], str]] = []
    if has_crypto:
        attempts.append((["flac", "flac-mp4"], "encraw"))
    attempts.append((["flac", "flac-mp4"], "raw"))
    attempts.append((["flac"], "raw"))
    if has_crypto:
        attempts.append((["flac"], "encraw"))
        attempts.append((["flac-mp4"], "encraw"))

    reasons: list[str] = []
    seen_attempts: set[tuple[tuple[str, ...], str]] = set()
    saw_unavailable = False
    saw_auth = False
    saw_network = False
    saw_invalid = False

    for codecs, transport in attempts:
        if cancel_event is not None and cancel_event.is_set():
            return "cancelled", "cancelled", ""
        akey = (tuple(codecs), transport)
        if akey in seen_attempts:
            continue
        seen_attempts.add(akey)
        tag = f"{'+'.join(codecs)}/{transport}"
        raw_path: Path | None = None
        try:
            fi = track.get_file_info(quality="lossless", codecs=codecs, transport=transport)
            if fi is None or getattr(fi, "download_info", None) is None:
                reasons.append(f"{tag}: empty FileInfo")
                saw_unavailable = True
                continue
            di = fi.download_info
            api_codec = str(getattr(di, "codec", "") or "").strip().lower()
            api_quality = str(getattr(di, "quality", "") or "").strip().lower()
            api_bitrate = getattr(di, "bitrate", None)
            api_transport = str(getattr(di, "transport", "") or transport).strip().lower()

            if api_quality != "lossless" or api_codec not in _LOSSLESS_API_CODECS:
                reasons.append(
                    f"{tag}: non-lossless (quality={api_quality or '?'}, codec={api_codec or '?'}, bitrate={api_bitrate})"
                )
                saw_unavailable = True
                continue

            if api_transport == "encraw" and not (getattr(di, "key", None) or "").strip():
                reasons.append(f"{tag}: empty encraw key")
                saw_invalid = True
                continue

            if api_transport == "encraw" and not has_crypto:
                reasons.append(f"{tag}: cryptography package required for encraw decryption")
                continue

            raw_ext = _raw_ext_for_api_codec(api_codec)
            raw_path = stage_dir / f"raw_{os.urandom(3).hex()}{raw_ext}"
            di.download(str(raw_path), timeout=timeout)

            if cancel_event is not None and cancel_event.is_set():
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
                return "cancelled", "cancelled", ""

            if not raw_path.is_file() or raw_path.stat().st_size <= 4096:
                reasons.append(f"{tag}: downloaded file missing or too small")
                saw_invalid = True
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
                continue

            probed = _probe_audio_codec(raw_path, cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
                return "cancelled", "cancelled", ""
            if not probed:
                reasons.append(f"{tag}: ffprobe could not parse audio stream")
                saw_invalid = True
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
                continue
            if not _is_lossless_ffprobe_codec(probed):
                reasons.append(f"{tag}: ffprobe rejected non-lossless stream (codec={probed})")
                saw_unavailable = True
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
                continue

            return "ok", str(raw_path), api_codec
        except Exception as exc:
            if raw_path is not None:
                with contextlib.suppress(OSError):
                    raw_path.unlink(missing_ok=True)
            kind, msg = _classify_exception(exc, secrets_list)
            if kind == "auth_error":
                saw_auth = True
                reasons.append(f"{tag}: {msg[:120]}")
                break
            saw_network = True
            reasons.append(f"{tag}: {msg[:120]}")
            continue

    summary = "; ".join(dict.fromkeys(reasons)) if reasons else "no lossless stream offered"
    if saw_auth and not saw_unavailable:
        return "auth_error", f"auth_error ({summary})", ""
    if saw_network and not saw_unavailable and not saw_invalid:
        return "network_error", f"network_error ({summary})", ""
    if saw_unavailable:
        return "lossless_unavailable", f"lossless_unavailable ({summary})", ""
    if saw_invalid:
        return "invalid_media", f"invalid_media ({summary})", ""
    return "missing_dependency", f"missing_dependency ({summary})", ""


def _fetch_lossy_best(
    track: Any,
    stage_dir: Path,
    timeout: int,
    secrets_list: list[str],
    cancel_event: threading.Event | None = None,
) -> tuple[str, str, str]:
    """Downloads max available lossy stream and validates real audio codec via ffprobe."""
    if shutil.which("ffprobe") is None:
        return "missing_dependency", "ffprobe binary is required", ""

    has_crypto = _check_crypto()
    lossy_attempts: list[tuple[str, list[str], str]] = []
    if has_crypto:
        lossy_attempts.extend([
            ("hq", ["aac-mp4", "aac", "mp3"], "encraw"),
            ("nq", ["aac-mp4", "aac", "mp3"], "encraw"),
        ])
    lossy_attempts.extend([
        ("hq", ["aac-mp4", "aac", "mp3"], "raw"),
        ("nq", ["mp3", "aac"], "raw"),
    ])

    reasons: list[str] = []
    saw_auth = False
    for q_lvl, c_list, tr_mode in lossy_attempts:
        if cancel_event is not None and cancel_event.is_set():
            return "cancelled", "cancelled", ""
        raw_l: Path | None = None
        try:
            fi_l = track.get_file_info(quality=q_lvl, codecs=c_list, transport=tr_mode)
            di_l = getattr(fi_l, "download_info", None) if fi_l is not None else None
            if di_l is None:
                continue
            c_l = str(getattr(di_l, "codec", "") or "mp3").strip().lower()
            ext_l = ".m4a" if ("mp4" in c_l or "aac" in c_l) else ".mp3"
            raw_l = stage_dir / f"raw_lossy_{os.urandom(3).hex()}{ext_l}"
            di_l.download(str(raw_l), timeout=timeout)
            if not raw_l.is_file() or raw_l.stat().st_size <= 4096:
                with contextlib.suppress(OSError):
                    raw_l.unlink(missing_ok=True)
                continue
            probed = _probe_audio_codec(raw_l, cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                with contextlib.suppress(OSError):
                    raw_l.unlink(missing_ok=True)
                return "cancelled", "cancelled", ""
            if not _is_valid_audio_ffprobe_codec(probed):
                reasons.append(f"{q_lvl}/{tr_mode}: ffprobe rejected invalid audio ({probed or 'unparseable'})")
                with contextlib.suppress(OSError):
                    raw_l.unlink(missing_ok=True)
                continue
            return "ok", str(raw_l), c_l
        except Exception as exc:
            if raw_l is not None:
                with contextlib.suppress(OSError):
                    raw_l.unlink(missing_ok=True)
            kind, msg = _classify_exception(exc, secrets_list)
            if kind == "auth_error":
                saw_auth = True
                reasons.append(f"{q_lvl}/{tr_mode}: {msg[:100]}")
                break
            reasons.append(f"{q_lvl}/{tr_mode}: {msg[:100]}")

    if saw_auth:
        summary = "; ".join(dict.fromkeys(reasons)) if reasons else "authentication rejected"
        return "auth_error", summary, ""
    if cancel_event is not None and cancel_event.is_set():
        return "cancelled", "cancelled", ""

    try:
        raw_m = stage_dir / f"raw_lossy_{os.urandom(3).hex()}.mp3"
        track.download(str(raw_m), codec="mp3", bitrate_in_kbps=320)
        if raw_m.is_file() and raw_m.stat().st_size > 4096:
            probed = _probe_audio_codec(raw_m, cancel_event=cancel_event)
            if _is_valid_audio_ffprobe_codec(probed):
                return "ok", str(raw_m), "mp3"
            with contextlib.suppress(OSError):
                raw_m.unlink(missing_ok=True)
            reasons.append("legacy_mp3: ffprobe rejected invalid audio")
    except Exception as exc:
        kind, msg = _classify_exception(exc, secrets_list)
        if kind == "auth_error":
            saw_auth = True
        reasons.append(f"legacy_mp3: {msg[:100]}")

    summary = "; ".join(dict.fromkeys(reasons)) if reasons else "no lossy stream available"
    return ("auth_error" if saw_auth else "invalid_media"), summary, ""


def _remux_and_tag(
    audio_path: Path,
    api_codec: str,
    cover_path: Path | None,
    meta: dict[str, Any],
    stage_dir: Path,
    cancel_event: threading.Event | None = None,
) -> tuple[Path, bool]:
    """
    Losslessly remuxes stream (-c copy) and embeds tags + cover art.
    Returns (final_path, tagged_ok).
    """
    src_codec = (api_codec or "").lower()
    if src_codec in ("flac", "flac-mp4"):
        target_ext = ".flac"
    elif src_codec in ("alac", "alac-mp4", "aac-mp4", "he-aac-mp4"):
        target_ext = ".m4a"
    elif src_codec == "mp3":
        target_ext = ".mp3"
    else:
        target_ext = audio_path.suffix

    if shutil.which("ffmpeg") is None:
        return audio_path, False

    def _run_ffmpeg(ext: str, with_cover: bool) -> Path | None:
        out_path = stage_dir / f"final_{os.urandom(3).hex()}{ext}"
        cmd: list[str] = ["ffmpeg", "-y", "-v", "error", "-i", str(audio_path)]
        use_cov = bool(with_cover and cover_path and cover_path.is_file() and cover_path.stat().st_size > 0)
        if use_cov:
            cmd.extend(["-i", str(cover_path), "-map", "0:a:0", "-map", "1:v:0", "-c", "copy", "-disposition:v:0", "attached_pic"])
        else:
            cmd.extend(["-map", "0:a:0", "-c", "copy"])

        tag_pairs = [
            ("title", meta["title"]),
            ("artist", meta["track_artist"]),
            ("album", meta["album"]),
            ("album_artist", meta["album_artist"]),
        ]
        if meta["track_num"] > 0:
            tag_pairs.append(("track", str(meta["track_num"])))
        if meta["disc_num"] > 0:
            tag_pairs.append(("disc", str(meta["disc_num"])))
        if meta["year"]:
            tag_pairs.append(("date", meta["year"]))
        if meta["genre"]:
            tag_pairs.append(("genre", meta["genre"]))
        for k, v in tag_pairs:
            if v:
                cmd.extend(["-metadata", f"{k}={v}"])
        cmd.append(str(out_path))
        try:
            rc, _, cancelled = _run_cancellable_cmd(cmd, timeout=60, cancel_event=cancel_event)
            if not cancelled and rc == 0 and out_path.is_file() and out_path.stat().st_size > 4096:
                return out_path
        except Exception:
            pass
        with contextlib.suppress(OSError):
            out_path.unlink(missing_ok=True)
        return None

    res = _run_ffmpeg(target_ext, with_cover=True)
    if res is not None:
        return res, True
    res = _run_ffmpeg(target_ext, with_cover=False)
    if res is not None:
        return res, True
    if src_codec == "flac-mp4":
        res = _run_ffmpeg(".m4a", with_cover=False)
        if res is not None:
            return res, True
    return audio_path, False


def _target_path(outdir: Path, meta: dict[str, Any], target_mode: str, folder_name: str) -> tuple[Path, str]:
    custom_dir = _safe_component(folder_name, "") if (folder_name or "").strip() else ""
    t_artist = _safe_component(meta["track_artist"], "Unknown Artist")
    a_artist = _safe_component(meta["album_artist"], "Unknown Artist")
    album = _safe_component(meta["album"], "Unknown Album")
    title = _safe_component(meta["title"], "track")
    trk_prefix = (f"{meta['disc_num']}-{meta['track_num']:02d} " if meta["disc_num"] > 1 else f"{meta['track_num']:02d} ") if meta["track_num"] > 0 else ""

    if custom_dir:
        return outdir / custom_dir, _safe_component(f"{trk_prefix}{t_artist} - {title}", title)
    if target_mode in ("various", "single"):
        return outdir, _safe_component(f"{t_artist} - {title}", title)
    if target_mode in ("various_albums", "zip", "album"):
        return outdir / _safe_component(f"{a_artist} - {album}", album), _safe_component(f"{trk_prefix}{title}", title)
    return outdir / a_artist / _safe_component(f"{a_artist} - {album}", album), _safe_component(f"{trk_prefix}{title}", title)


def download_url(
    url: str,
    outdir: Path | str,
    token: str,
    fmt: str = "flac",
    proxy: str = "",
    target_mode: str = "various",
    folder_name: str = "",
    track_timeout: int = 120,
    delay_min: float = 2.5,
    delay_max: float = 7.0,
    batch_size: int = 15,
    batch_pause_min: float = 25.0,
    batch_pause_max: float = 55.0,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[float, str, str], None] | None = None,
    log_fn: Callable[[str, str], None] | None = None,
    allow_lossy: bool = False,
    skip_non_lossless: bool = False,
    resume_from_idx: int = 1,
) -> tuple[bool, str, list[str]]:
    """Main entrypoint called by Daily Discovery (PLUGIN_API_VERSION = 1)."""
    secrets_list = [s for s in (token, proxy) if s]
    caps = get_capabilities()
    if not caps.get("ready"):
        return False, str(caps.get("reason") or "plugin_not_ready"), []
    if not caps.get("tag_ready"):
        _log(log_fn, "[yamdl_native] Warning: ffmpeg missing; tracks will be verified via ffprobe but saved without remux/tags", "WARN", secrets_list)

    out_path = Path(outdir)
    out_path.mkdir(parents=True, exist_ok=True)

    try:
        client = _create_client(token, proxy, track_timeout)
        tracks = _parse_url_tracks(client, url)
    except Exception as exc:
        _log(log_fn, f"[yamdl_native] Failed to resolve URL: {exc}", "WARN", secrets_list)
        return False, _redact(str(exc), secrets_list)[:160], []

    if not tracks:
        return False, "No audio files were downloaded", []

    total = len(tracks)
    start_idx = max(1, int(resume_from_idx))
    lossless_count = 0
    lossy_count = 0
    skipped_count = 0
    fail_count = 0
    last_err_reason = ""
    saved_files: list[str] = []
    t_timeout = max(15, int(track_timeout))

    policy_lbl = "allow_lossy" if allow_lossy else ("skip_non_lossless" if skip_non_lossless else "ask_once")
    _log(
        log_fn,
        f"[yamdl_native v{PLUGIN_VERSION}] Download started: {total} track(s), start_idx={start_idx}, policy={policy_lbl}, delay={delay_min:.1f}-{delay_max:.1f}s, batch={batch_size}",
        "INFO",
        secrets_list,
    )

    for idx, track in enumerate(tracks, 1):
        if idx < start_idx:
            continue
        if cancel_event is not None and cancel_event.is_set():
            _log(log_fn, f"[yamdl_native] Cancelled at {idx - 1}/{total} (lossless={lossless_count}, lossy={lossy_count}, failed={fail_count})", "WARN", secrets_list)
            return False, "cancelled", saved_files

        meta = _extract_meta(track)
        if progress_cb is not None:
            pct = 15.0 + ((idx - 1) / max(1, total)) * 65.0
            with contextlib.suppress(Exception):
                progress_cb(pct, "downloading", f"yamdl_native {idx}/{total} (flac={lossless_count}, lossy={lossy_count}, err={fail_count})")

        stage = Path(tempfile.mkdtemp(prefix=".yn_stage_", dir=str(out_path)))
        success = False
        is_lossy_track = False
        is_skipped_track = False
        err_detail = ""
        try:
            for attempt in range(2):
                if cancel_event is not None and cancel_event.is_set():
                    return False, "cancelled", saved_files

                if (fmt or "flac").strip().lower() == "mp3" and allow_lossy:
                    st_code, res_payload, api_codec = _fetch_lossy_best(
                        track, stage, t_timeout, secrets_list, cancel_event=cancel_event
                    )
                    if st_code == "ok":
                        is_lossy_track = True
                else:
                    st_code, res_payload, api_codec = _fetch_lossless_only(
                        track, stage, t_timeout, secrets_list, cancel_event=cancel_event
                    )
                if st_code == "cancelled":
                    return False, "cancelled", saved_files

                if st_code == "lossless_unavailable":
                    if allow_lossy:
                        l_code, l_payload, l_codec = _fetch_lossy_best(
                            track, stage, t_timeout, secrets_list, cancel_event=cancel_event
                        )
                        if l_code == "cancelled":
                            return False, "cancelled", saved_files
                        if l_code == "ok":
                            st_code, res_payload, api_codec = "ok", l_payload, l_codec
                            is_lossy_track = True
                            _log(
                                log_fn,
                                f"[yamdl_native] Track {idx}/{total} downloaded in lossy ({api_codec}): {meta['track_artist']} - {meta['title']}",
                                "INFO",
                                secrets_list,
                            )
                        else:
                            err_detail = f"lossy_fallback_failed ({l_code}): {l_payload}"
                            break
                    elif skip_non_lossless:
                        is_skipped_track = True
                        err_detail = res_payload
                        break
                    else:
                        short_r = f"{meta['track_artist']} - {meta['title']}: {res_payload}"[:180]
                        _log(log_fn, f"[yamdl_native] Track {idx}/{total} has no lossless; requesting user confirmation ({short_r})", "WARN", secrets_list)
                        return False, f"lossless_unavailable_confirm:{idx}:{short_r}", saved_files

                if st_code == "ok":
                    audio_file = Path(res_payload)
                    cover_file: Path | None = None
                    if hasattr(track, "download_cover"):
                        with contextlib.suppress(Exception):
                            c_cand = stage / "cover.jpg"
                            track.download_cover(str(c_cand), size="1000x1000")
                            if c_cand.is_file() and 0 < c_cand.stat().st_size <= 15 * 1024 * 1024:
                                cover_file = c_cand
                        if cancel_event is not None and cancel_event.is_set():
                            return False, "cancelled", saved_files
                    final_stage_audio, tagged_ok = _remux_and_tag(
                        audio_file, api_codec, cover_file, meta, stage, cancel_event=cancel_event
                    )
                    if cancel_event is not None and cancel_event.is_set():
                        return False, "cancelled", saved_files
                    if not tagged_ok and caps.get("tag_ready"):
                        _log(log_fn, f"[yamdl_native] Warning: ffmpeg remux/tagging failed for {meta['title']}; saved verified raw audio", "WARN", secrets_list)
                    dst_dir, base_stem = _target_path(out_path, meta, target_mode, folder_name)
                    dst = _move_unique_atomic(final_stage_audio, dst_dir, base_stem, final_stage_audio.suffix)
                    saved_files.append(str(dst))
                    success = True
                    break

                err_detail = res_payload
                if st_code in ("auth_error", "missing_dependency"):
                    break
                if attempt == 0 and _sleep_interruptible(random.uniform(3.0, 8.0), cancel_event):
                    return False, "cancelled", saved_files
        finally:
            shutil.rmtree(stage, ignore_errors=True)

        if success:
            if is_lossy_track:
                lossy_count += 1
            else:
                lossless_count += 1
        elif is_skipped_track:
            skipped_count += 1
            _log(
                log_fn,
                f"[yamdl_native] Track {idx}/{total} SKIPPED (no lossless; policy=skip): {meta['track_artist']} - {meta['title']}",
                "INFO",
                secrets_list,
            )
        else:
            fail_count += 1
            last_err_reason = err_detail
            _log(
                log_fn,
                f"[yamdl_native] Track {idx}/{total} FAILED ({meta['track_artist']} - {meta['title']}): {err_detail}",
                "WARN",
                secrets_list,
            )

        if idx < total:
            if batch_size > 0 and idx % batch_size == 0:
                pause = random.uniform(batch_pause_min, max(batch_pause_min, batch_pause_max))
                _log(log_fn, f"[yamdl_native] Batch pause {pause:.1f}s after {idx}/{total} tracks", "INFO", secrets_list)
                if _sleep_interruptible(pause, cancel_event):
                    return False, "cancelled", saved_files
            elif max(delay_min, delay_max) > 0:
                if _sleep_interruptible(random.uniform(delay_min, max(delay_min, delay_max)), cancel_event):
                    return False, "cancelled", saved_files

    ok_count = lossless_count + lossy_count
    _log(
        log_fn,
        f"[yamdl_native] Finished: {lossless_count} lossless, {lossy_count} lossy, {skipped_count} skipped, {fail_count} failed (total={total})",
        "INFO",
        secrets_list,
    )
    if ok_count == 0:
        if skipped_count > 0 and fail_count == 0:
            return False, f"lossless_unavailable_all_skipped (0/{total})", saved_files
        reason_short = last_err_reason[:160] if last_err_reason else "no stream downloaded"
        if start_idx > 1:
            return False, f"resumed_no_more_tracks (0/{max(1, total - start_idx + 1)}): {reason_short}", saved_files
        return False, f"lossless_failed (0/{total}): {reason_short}", saved_files
    if fail_count > 0 or skipped_count > 0:
        return True, f"partial:{ok_count}/{total}", saved_files
    return True, "ok", saved_files
