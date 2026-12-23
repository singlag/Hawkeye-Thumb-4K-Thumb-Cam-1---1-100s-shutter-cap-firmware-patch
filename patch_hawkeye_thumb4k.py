#!/usr/bin/env python3
"""Patch Hawkeye Thumb 4K (Thumb Cam 1) stock firmware FW96670A.bin
(build 2024-01-20, Novatek NT96670 / Sony IMX335) so auto-ISO video
caps exposure at 1/100s (180-degree shutter at 50fps) and raises ISO
instead of slowing the shutter to 1/60-1/50s.

Usage:
    python3 patch_hawkeye_thumb4k.py FW96670A.bin
    python3 patch_hawkeye_thumb4k.py FW96670A.bin --cap-us 8333   # 1/120s
    python3 patch_hawkeye_thumb4k.py FW96670A.bin -o out/FW96670A.bin

The input is verified to be exactly the known stock firmware before
anything is patched: file size and SHA-256, build date string,
partition table, all Novatek checksums, decompressed main size and
inner checksum, the stock instruction words at every patch site, and
the stock AE node table. Any mismatch (wrong version, corrupted, or
already patched) aborts without writing output.

Output defaults to ./patched/FW96670A.bin (the camera expects the
exact filename FW96670A.bin on the card root). Flashing modified
firmware carries brick risk; keep the stock file for rollback.
Verified on hardware 2026-12-22 (1/100s cap, 170Hz LCD ghost test).
"""
import argparse
import hashlib
import lzma
import struct
import sys
from pathlib import Path

STOCK_SIZE = 3_134_644
STOCK_SHA256 = "4f2df84d0331342b559dcb196c5d6ea121d5acb0eb40ee92316263e81fa7b8ff"
BUILD_DATE = b"20240120"          # at file offset 0xd8
# partition table at 0x80, 12-byte entries (offset, size, id)
PARTITIONS = [(0x0000b0, 0x000af0, 1),    # modelext
              (0x000ba0, 0x259e80, 2),    # main (BCL1/LZMA)
              (0x25aa20, 0x042c7c, 3),    # U-Boot
              (0x29d69c, 0x05fe18, 6)]    # eCos/network (BCL1/LZMA)
MAIN_OFF, MAIN_SIZE = PARTITIONS[1][0], PARTITIONS[1][1]
MAIN_DECL = 0x82a3ec               # declared uncompressed main size

# Patch sites in decompressed main (VA = offset + 0x840000).
# GenCurve: max_expt = max(frame_us, extend_us) -> min(extend_us, cap)
GENCURVE = [(0x389ea4, 0x8fc3009c),   # lw $v1,... -> addiu $v1,$zero,cap
            (0x389ea8, 0x0064102b),   # sltu $v0,$v1,$a0 -> sltu $v0,$a0,$v1
            (0x389eac, 0x0082180a)]   # movz $v1,$a0,$v0 -> movn $v1,$a0,$v0
NODE_DARK = 0x81902c               # darkest video AE node expt: 20000 -> cap
# Stock AE node table (expt_us, iso) at 0x81900c, stride 0x10
STOCK_NODES = [(250, 100), (10000, 400), (20000, 3200)]
NODE_NUM_OFF, ISO_MAX_OFF = 0x8190cc, 0x8190d0


def fail(msg):
    sys.exit(f"error: {msg}\nNothing written.")


def nvt(data, skip=None):
    """Novatek positional u16 checksum. A valid blob has nvt(blob) == 0;
    with skip=<offset of checksum word> it returns the value to store."""
    if len(data) % 2:
        data += b"\0"
    cs = 0
    for pos, (w,) in enumerate(struct.iter_unpack("<H", data)):
        cs += pos if (skip is not None and pos * 2 == skip) else pos + w
    return ((~cs & 0xffff) + 1) & 0xffff


def word(data, off):
    return struct.unpack_from("<I", data, off)[0]


def verify_stock(fw):
    if len(fw) != STOCK_SIZE:
        fail(f"file size {len(fw)} != stock {STOCK_SIZE} "
             "(wrong firmware or truncated file)")
    sha = hashlib.sha256(fw).hexdigest()
    if sha != STOCK_SHA256:
        fail(f"SHA-256 {sha} does not match known stock build "
             f"2024-01-20 ({STOCK_SHA256}).\n"
             "Refusing to patch an unverified version "
             "(already-patched files are also rejected).")
    if fw[0xd8:0xd8 + len(BUILD_DATE)] != BUILD_DATE:
        fail("build date string 20240120 not found at 0xd8")
    for i, (off, size, pid) in enumerate(PARTITIONS):
        entry = struct.unpack_from("<III", fw, 0x80 + 12 * i)
        if entry != (off, size, pid):
            fail(f"partition table entry {i} is {entry}, expected {(off, size, pid)}")
    if nvt(fw) != 0:
        fail("whole-file Novatek checksum does not verify")
    for off, size, pid in PARTITIONS:
        if nvt(fw[off:off + size]) != 0:
            fail(f"partition id{pid} checksum does not verify")
    part = fw[MAIN_OFF:MAIN_OFF + MAIN_SIZE]
    if part[:4] != b"BCL1" or part[6:8] != b"\x00\x0b":
        fail("main partition is not BCL1/LZMA")
    decl, comp = struct.unpack_from(">II", part, 8)
    if (decl, comp) != (MAIN_DECL, MAIN_SIZE - 16):
        fail(f"BCL1 header sizes ({decl}, {comp}) != stock "
             f"({MAIN_DECL}, {MAIN_SIZE - 16})")
    return part


def decompress_main(part):
    dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
    try:
        main = dec.decompress(part[16:], MAIN_DECL)
    except lzma.LZMAError as e:
        fail(f"main partition does not decompress: {e}")
    if len(main) != MAIN_DECL:
        fail(f"decompressed main is {len(main)} bytes, expected {MAIN_DECL}")
    if main[0x6c:0x6e] != b"\x55\xaa" or nvt(main) != 0:
        fail("decompressed main inner BININFO checksum does not verify")
    for marker in (b"FIREFLY", b"IMX335"):
        if marker not in main:
            fail(f"model/sensor marker {marker.decode()} not found in main")
    for off, stock_word in GENCURVE:
        if word(main, off) != stock_word:
            fail(f"patch site {off:#x} holds {word(main, off):#010x}, "
                 f"expected stock {stock_word:#010x}")
    for i, (expt, iso) in enumerate(STOCK_NODES):
        got = struct.unpack_from("<II", main, 0x81900c + 0x10 * i)
        if got != (expt, iso):
            fail(f"AE node {i} is {got}, expected stock {(expt, iso)}")
    if word(main, NODE_NUM_OFF) != 3 or word(main, ISO_MAX_OFF) != 6400:
        fail("AE node_num/iso_max do not match stock (3 / 6400)")
    return bytearray(main)


def patch_main(main, cap_us):
    struct.pack_into("<I", main, GENCURVE[0][0], 0x24030000 | cap_us)
    struct.pack_into("<I", main, GENCURVE[1][0], 0x0083102b)
    struct.pack_into("<I", main, GENCURVE[2][0], 0x0082180b)
    struct.pack_into("<I", main, NODE_DARK, cap_us)
    # inner BININFO checksum
    struct.pack_into("<H", main, 0x6e, nvt(bytes(main), skip=0x6e))
    assert nvt(bytes(main)) == 0
    return main


def repack(fw, main):
    """Recompress main into its stock-sized BCL1 partition (zero-padded,
    no LZMA end marker, mimicking stock) and recompute checksums.
    Every partition offset/size and the total file size stay stock."""
    filt = [{"id": lzma.FILTER_LZMA1, "preset": 6, "dict_size": 0x100000,
             "lc": 3, "lp": 0, "pb": 2, "mf": lzma.MF_BT4}]
    raw = lzma.compress(bytes(main) + b"\0" * 4096,
                        format=lzma.FORMAT_RAW, filters=filt)
    hdr = bytes([0x5d]) + struct.pack("<I", 0x100000) \
        + struct.pack("<I", MAIN_DECL) * 2

    def ok(stream):
        dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        try:
            return dec.decompress(stream, MAIN_DECL) == bytes(main)
        except lzma.LZMAError:
            return False

    lo, hi = 0, len(raw)          # smallest prefix decoding to full main
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(hdr + raw[:mid]):
            hi = mid
        else:
            lo = mid + 1
    stream = hdr + raw[:lo]
    if len(stream) > MAIN_SIZE - 16:
        fail("recompressed main exceeds stock partition size")
    stream += b"\0" * (MAIN_SIZE - 16 - len(stream))
    part = bytearray(b"BCL1" + b"\0\0" + bytes([0, 11])
                     + struct.pack(">I", MAIN_DECL)
                     + struct.pack(">I", MAIN_SIZE - 16) + stream)
    struct.pack_into("<H", part, 4, nvt(bytes(part), skip=4))
    assert nvt(bytes(part)) == 0 and ok(bytes(part[16:]))
    new = bytearray(fw)
    new[MAIN_OFF:MAIN_OFF + MAIN_SIZE] = part
    struct.pack_into("<I", new, 0x24, nvt(bytes(new), skip=0x24))
    assert nvt(bytes(new)) == 0 and len(new) == len(fw)
    return bytes(new)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("firmware", help="stock FW96670A.bin (build 2024-01-20)")
    ap.add_argument("--cap-us", type=int, default=10000,
                    help="exposure cap in microseconds (default 10000 = 1/100s; "
                         "8333 = 1/120s)")
    ap.add_argument("-o", "--output", default="patched/FW96670A.bin",
                    help="output path (default patched/FW96670A.bin)")
    args = ap.parse_args()

    if not 1000 <= args.cap_us <= 20000:
        fail("--cap-us must be between 1000 and 20000")
    src = Path(args.firmware)
    if not src.is_file():
        fail(f"{src} not found")
    out = Path(args.output)
    if out.resolve() == src.resolve():
        fail("output would overwrite the stock input; choose another path")

    fw = src.read_bytes()
    print(f"input: {src} ({len(fw)} bytes)")
    part = verify_stock(fw)
    print("stock verification passed: size, SHA-256, build 2024-01-20, "
          "partition table, checksums")
    main = decompress_main(part)
    print("main verified: decompresses to stock size, inner checksum, "
          "patch sites and AE nodes are stock")

    patched = repack(fw, patch_main(main, args.cap_us))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(patched)
    print(f"patched: exposure cap {args.cap_us}us "
          f"(~1/{round(1_000_000 / args.cap_us)}s), "
          f"AE nodes (250us,ISO100) ({args.cap_us}us,ISO400) "
          f"({args.cap_us}us,ISO3200), iso_max unchanged 6400")
    print(f"wrote {out} ({len(patched)} bytes) "
          f"sha256={hashlib.sha256(patched).hexdigest()}")
    print("\nInstall: copy FW96670A.bin to the root of a freshly formatted "
          "microSD, insert, power on; LED flashes during update, camera "
          "reboots. Do not power off during update.")
    print("Rollback: same procedure with the stock FW96670A.bin. "
          "Keep the stock file on a spare card.")


if __name__ == "__main__":
    main()
