# DailyDiscoveryNavidrome-yamdl-native 🎵

A self-contained native **Yandex Music** downloader plugin for [Daily Discovery for Navidrome](https://github.com/jeiwan10/DailyDiscoveryNavidrome) (`PLUGIN_API_VERSION = 1`, `v1.3.1`).

[English](#english) • [Русский](#-русский)

---

## English

### What It Does
This plugin provides a native Yandex Music downloader built directly on top of `yandex-music-api` (`>= 3.2.0`):
1. **Zero `--token` in Process Args:** Credentials and `encraw` stream decryption stay inside Python process memory without passing `--token` via command-line arguments (`/proc/<pid>/cmdline`). Auxiliary media processes (`ffprobe`, `ffmpeg`) run with a sanitized environment without app secrets. *Note: temporary audio staging (`raw`, `final`, `cover`) uses `.yn_stage_*` under `outdir` on disk.*
2. **Mandatory Stream Verification:** `get_capabilities()` requires **`ffprobe`** (`probe_ready=True`). Both lossless and lossy downloads are verified via `ffprobe` before acceptance (corrupt or non-audio files are rejected).
3. **Flexible Lossless Policies & Typed Results:** Supports `allow_lossy=True`, `skip_non_lossless=True`, and single-prompt `ask` mode on **any** track index with `resume_from_idx` (no re-downloading of completed tracks). Uses typed error states (`ok`, `lossless_unavailable`, `auth_error`, `network_error`, `invalid_media`, `missing_dependency`, `cancelled`) and reports separate `lossless` / `lossy` / `skipped` / `failed` counts. Supports `/users/<owner>/playlists/<kind>` and `/playlists/<uuid>` links.
4. **Tagging & Cover Art:** Embeds ID3/Vorbis tags and cover art losslessly via `ffmpeg` stream copy (`-c copy`). If `ffmpeg` is missing, verified raw audio is saved with an explicit warning (`tag_ready=False`).
5. **Paced Downloads & Cancellable Helpers:** Implements randomized jitter pauses, batch pauses, and cancellable `Popen` subprocess execution for `ffprobe`/`ffmpeg` with bounded output.
6. **Encrypted Proxy Support:** Routes traffic through per-user HTTP/SOCKS5 proxies configured in Daily Discovery.

### Compatibility & Requirements
- **Daily Discovery:** `>= 2.0.0`
- **Python:** `>= 3.10`
- **Python packages:** `yandex-music[crypto]>=3.2.0`, `cryptography>=42.0.0`
- **System binaries:** `ffprobe` (**required** for stream verification), `ffmpeg` (recommended for remuxing/tags/cover)

### Installation
Daily Discovery's installer (`install.sh`) automatically fetches, verifies both `yamdl_native.py` and `manifest.json` via `SHA256SUMS`, validates manifest fields (`api_version`, `plugin_version`, `target_project`, `entrypoint`), checks dependencies, and installs this plugin into `/opt/daily_discovery/plugins/yamdl-native/yamdl_native.py`.

---

## 🇷🇺 Русский

### Назначение
Самодостаточный нативный плагин загрузки треков Яндекс.Музыки для Daily Discovery (`PLUGIN_API_VERSION = 1`, `v1.3.1`) на базе `yandex-music-api` (`>= 3.2.0`):
1. **Без `--token` в аргументах CLI:** Токены и расшифровка `encraw`-потоков выполняются в оперативной памяти Python без передачи `--token` в `/proc/<pid>/cmdline`. Вызовы `ffprobe`/`ffmpeg` запускаются с очищенным окружением без секретов `.env`. *Примечание: временные медиафайлы (`raw`, `final`, `cover`) сохраняются в `.yn_stage_*` внутри `outdir` на диске.*
2. **Обязательная проверка аудиопотока:** `get_capabilities()` требует наличия **`ffprobe`** (`probe_ready=True`). И lossless-, и lossy-файлы проверяются через `ffprobe` (повреждённые или не-аудио файлы отклоняются).
3. **Гибкая политика качества и типизированные ошибки:** Поддерживаются `allow_lossy=True`, `skip_non_lossless=True` и однократный запрос подтверждения на **любом** индексе трека с продолжением по `resume_from_idx`. Ошибки классифицируются (`ok`, `lossless_unavailable`, `auth_error`, `network_error`, `invalid_media`, `missing_dependency`, `cancelled`), а итоговый лог раздельно считает `lossless`, `lossy`, `skipped` и `failed`. Поддерживаются ссылки `/users/<owner>/playlists/<kind>` и `/playlists/<uuid>`.
4. **Теги и обложки:** Прописывает метаданные и обложку через `ffmpeg` без перекодирования звука (`-c copy`). Если `ffmpeg` отсутствует, сохраняется проверенный исходный файл с явным предупреждением (`tag_ready=False`).
5. **Размеренное скачивание и отмена:** Рандомизированные паузы между треками/пачками и прерываемый запуск `ffprobe`/`ffmpeg` по `cancel_event` с ограничением размера вывода.
6. **Поддержка прокси:** Работает с персональными HTTP/SOCKS5 прокси, настроенными в веб-панели.

### Установка
Установщик Daily Discovery (`install.sh`) автоматически скачивает, сверяет оба файла (`yamdl_native.py` и `manifest.json`) по `SHA256SUMS`, проверяет поля манифеста (`api_version`, `plugin_version`, `target_project`, `entrypoint`), зависимости и размещает плагин по пути `/opt/daily_discovery/plugins/yamdl-native/yamdl_native.py`.
