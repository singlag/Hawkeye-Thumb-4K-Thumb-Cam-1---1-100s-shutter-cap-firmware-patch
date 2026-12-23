# Hawkeye Thumb 4K (Thumb Cam 1) — 1/100s shutter cap patch

## Goal & Motivation

At 2.5K50 4:3 with auto ISO and auto shutter, cap the maximum exposure time at 1/100s (180° shutter rule) so ISO rises instead of the shutter slowing down to 1/60–1/50s on stock firmware.

**Why this patch is needed:**
- **Stock Auto Shutter issue (excessive motion blur):** In low-to-medium light, stock firmware lets the shutter drop to 1/60–1/50s before boosting ISO. This creates heavy motion blur that degrades post-stabilization performance in Gyroflow.
- **Fixed Shutter issue (overexposure in bright light):** Locking the shutter manually (e.g., 1/120s) prevents motion blur, but causes severe overexposure/highlight clipping in bright outdoor environments even at base ISO 100.
- **Patched Auto Shutter solution:** Capping auto shutter at 1/100s forces ISO to ramp up in darker scenes to preserve crisp frames for Gyroflow, while keeping full auto-shutter capability in bright conditions (automatically speeding up to e.g. 1/1000s) to prevent blown-out highlights.

Base: FW96670A.bin, build 2024-01-20 (Novatek NT96670, Sony IMX335), SHA-256 `4f2df84d0331342b559dcb196c5d6ea121d5acb0eb40ee92316263e81fa7b8ff`.
No newer Thumb Cam 1 firmware found online (2026-12-21); official site firmware lists are for Thumb 3 — do not flash those.

## Stock AE behaviour found

Video curvegen nodes (plain .data, decompressed main offsets):
`(250µs, ISO100)`, `(10000µs=1/100, ISO400)`, `(20000µs=1/50, ISO3200)`;
`iso_max` 6400 in blob (UI string says auto 100–1600; effective ceiling unconfirmed). `GenCurve` computes `max_expt = max(frame_us, extend_us)`, so shutter can reach frame period or beyond with fps extension.

## Patch (4 words in decompressed main, VA = offset + 0x840000)

- `0x389ea4`: `0x8fc3009c` -> `0x24032710`  (`addiu $v1,$zero,10000`)
- `0x389ea8`: `0x0064102b` -> `0x0083102b`  (`sltu $v0,$a0,$v1`)
- `0x389eac`: `0x0082180a` -> `0x0082180b`  (`movn $v1,$a0,$v0`)
  => `max_expt = min(extend_us, 10000µs)`, hard 1/100 cap
- `0x81902c`: `20000` -> `10000` (dark-end node; ISO 400->3200 at 1/100)

Side effect: 30fps video modes also cap at 1/100. Photo curve untouched. Gyro logging untouched.

## Repack

BCL1/LZMA partition recompressed and zero-padded to stock size; all Novatek positional u16 checksums recomputed (inner BININFO at `main+0x6e`, BCL1 header `+4`, file header `0x24`). See `work/repack.py`, `work/findings-repack.md`, `work/findings-ae.md`, `work/findings-ae2.md`.

## Install / rollback

Copy `FW96670A.bin` (unzipped) to root of a freshly formatted microSD, insert, power on; LED flashes during update, camera reboots. Do not power off during update. Rollback: same procedure with stock `FW96670A.bin`. Keep stock file on a spare card.

Status: built and self-verified, hardware-tested 2026-12-21.
