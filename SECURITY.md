# Security & Legal Notice / Уведомление о безопасности и правовых условиях

## 1. Legal Disclaimer / Отказ от ответственности
- **Non-DRM Tool:** This plugin is **NOT** a DRM circumvention tool, decryption utility for unauthorized materials, or terms-of-service cracking suite. It utilizes publicly accessible endpoints provided by the `yandex-music-api` library.
- **Sole User Responsibility:** The user assumes full, sole, and unshared legal responsibility for compliance with Yandex Terms of Service and applicable local copyright laws.
- **Account Safety Notice:** Connecting to Yandex Music via unofficial third-party clients may violate service agreements and could lead to captcha restrictions, temporary rate-limiting, or suspension of access (including linked **Yandex ID** services). Where possible, consider using a separate/secondary account.

## 2. Process Security Advantage / Преимущества в безопасности
Standard CLI downloaders (such as `yamdl`) receive authentication tokens as command-line arguments (`--token <value>`), exposing the plaintext token to other users on the host system via `/proc/<pid>/cmdline`.

This plugin runs entirely inside the Daily Discovery process:
- Authentication tokens exist strictly within RAM during API requests (temporary audio staging files `.yn_stage_*` use `outdir` on disk).
- Decryption of `encraw` streams occurs in memory via `cryptography`.
- External proxy credentials (`YAMDL_PROXY`) are supplied securely without shell argument leakage.
