#!/usr/bin/env python3
"""Extract the first valid Windows PE group icon as an ICO file."""
import argparse
import struct
from pathlib import Path

def extract(data):
    def u16(p): return struct.unpack_from("<H", data, p)[0]
    def u32(p): return struct.unpack_from("<I", data, p)[0]
    if data[:2] != b"MZ":
        raise ValueError("Not a Windows executable")
    pe = u32(60)
    if data[pe:pe+4] != b"PE\0\0":
        raise ValueError("Invalid PE signature")
    count, optsize = u16(pe+6), u16(pe+20)
    opt = pe+24
    magic = u16(opt)
    if magic not in (0x10b, 0x20b):
        raise ValueError("Unsupported PE format")
    dd = opt + (96 if magic == 0x10b else 112)
    if dd+24 > opt+optsize:
        raise ValueError("Missing resource directory")
    root_rva, root_size = u32(dd+16), u32(dd+20)
    if not root_rva or not root_size:
        raise ValueError("No resources")
    sections = []
    for i in range(count):
        p = opt+optsize+40*i
        vsize, va, rawsize, raw = struct.unpack_from("<IIII", data, p+8)
        sections.append((va, rawsize, raw))

    def offset(rva, size):
        for va, rawsize, raw in sections:
            delta = rva-va
            if 0 <= delta and delta+size <= rawsize and raw+delta+size <= len(data):
                return raw+delta
        raise ValueError("Unmapped resource")

    root = offset(root_rva, root_size)
    def entries(rel):
        if rel+16 > root_size:
            raise ValueError("Invalid resource directory")
        p = root+rel
        n = u16(p+12)+u16(p+14)
        if rel+16+n*8 > root_size:
            raise ValueError("Invalid resource entries")
        return [struct.unpack_from("<II", data, p+16+i*8) for i in range(n)]

    def resources(kind):
        result = {}
        for name, child in entries(0):
            if name != kind or not child & 0x80000000:
                continue
            for ident, sub in entries(child & 0x7fffffff):
                if not sub & 0x80000000:
                    continue
                for _, leaf in entries(sub & 0x7fffffff):
                    if leaf & 0x80000000 or leaf+16 > root_size:
                        continue
                    rva, size = struct.unpack_from("<II", data, root+leaf)
                    start = offset(rva, size)
                    result.setdefault(ident, data[start:start+size])
        return result

    icons = resources(3)
    for group in resources(14).values():
        if len(group) < 6:
            continue
        reserved, kind, n = struct.unpack_from("<HHH", group)
        if reserved or kind != 1 or not n or len(group) < 6+14*n:
            continue
        records = []
        for i in range(n):
            meta = group[6+14*i:6+14*i+14]
            ident = struct.unpack_from("<H", meta, 12)[0]
            img = icons.get(ident)
            if img:
                records.append((meta[:8], img))
        if not records:
            continue
        pos = 6+16*len(records)
        header = bytearray(struct.pack("<HHH", 0, 1, len(records)))
        for meta, img in records:
            header.extend(meta+struct.pack("<II", len(img), pos))
            pos += len(img)
        return bytes(header)+b"".join(img for _, img in records)
    raise ValueError("No valid icon group found")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        icon = extract(args.executable.read_bytes())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(icon)
        print(f"Extracted {struct.unpack_from('<H', icon, 4)[0]} icon images to {args.output}")
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f"{error}\n")

if __name__ == "__main__":
    main()
