# DailyDiscoveryNavidrome-yamdl-native 🎵

A self-contained native **Yandex Music** downloader plugin for [Daily Discovery for Navidrome](https://github.com/jeiwan10/DailyDiscoveryNavidrome) (`PLUGIN_API_VERSION = 1`).

[English](#english) • [Русский](#-русский)

---

## English

### What It Does
This plugin provides an in-memory Yandex Music downloader built directly on top of `yandex-music-api` (>= 3.2.0):
1. **Zero Credential Exposure:** Downloads and decrypts audio streams directly in Python process memory without passing `--token` via command-line arguments (`/proc/<pid>/cmdline`).
2. **Strict Lossless by Default:** Requests verified lossless audio (`flac` / `flac-mp4` with `encraw` stream decryption).
3. **Flexible Lossless Policies:** Supports `allow_lossy=True` (download max available quality: lossless or lossy), `skip_non_lossless=True` (skip tracks without FLAC in playlists), and interactive fast-stop confirmation (`lossless_unavailable_confirm`). Supports `/users/<owner>/playlists/<kind>` and `/playlists/<uuid>` links.
4. **Tagging & Cover Art:** Embeds ID3/Vorbis tags and cover art losslessly via ffmpeg stream copy (`-c copy`).
5. **Paced Downloads:** Implements randomized jitter pauses and batch pauses to prevent rate-limiting.
6. **Encrypted Proxy Support:** Routes traffic through per-user HTTP/SOCKS5 proxies configured in Daily Discovery.

### Compatibility & Requirements
- **Daily Discovery:** `>= 2.0.0`
- **Python:** `>= 3.10`
- **Python packages:** `yandex-music[crypto]>=3.2.0`, `cryptography>=42.0.0`
- **System binaries:** `ffmpeg`, `ffprobe`

### Installation
Daily Discovery's installer (`install.sh`) automatically fetches, verifies via `SHA256SUMS`, and installs this plugin into `/opt/daily_discovery/plugins/yamdl_native.py`.

---

## 🇷🇺 Русский

### Назначение
Самодостаточный плагин прямой загрузки треков Яндекс.Музыки для Daily Discovery (`PLUGIN_API_VERSION = 1`) на базе `yandex-music-api` (>= 3.2.0):
1. **Безопасность токена:** Загрузка и расшифровка потоков происходят в оперативной памяти Python без передачи `--token` в аргументах командной строки (`/proc/<pid>/cmdline`).
2. **Строгий Lossless по умолчанию:** Запрашивает исключительно подтверждённые lossless-потоки (`flac` / `flac-mp4` с расшифровкой `encraw`).
3. **Гибкая политика Lossless:** Поддерживает флаги `allow_lossy=True` (максимальное доступное качество: lossless или lossy), `skip_non_lossless=True` (пропуск треков без FLAC в плейлистах) и быстрый запрос подтверждения на первом треке (`lossless_unavailable_confirm`). Поддерживаются ссылки `/users/<owner>/playlists/<kind>` и `/playlists/<uuid>`.
4. **Теги и обложки:** Прописывает метаданные и обложку через ffmpeg без перекодирования звука (`-c copy`).
5. **Размеренное скачивание:** Защищает от rate-limit при помощи рандомизированных пауз между треками и пачками.
6. **Поддержка прокси:** Работает с персональными HTTP/SOCKS5 прокси, настроенными в веб-панели.

### Установка
Установщик Daily Discovery (`install.sh`) автоматически скачивает, сверяет контрольные суммы `SHA256SUMS` и размещает плагин по пути `/opt/daily_discovery/plugins/yamdl_native.py`.
