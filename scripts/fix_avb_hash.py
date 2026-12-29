#!/usr/bin/env python3
"""Synchronize AVB0 AvbHashDescriptor (image_size + sha256 digest) with AvbFooter.

Works on unsigned/test-key boot images repacked by magiskboot where AvbFooter.original_image_size
was updated but AvbHashDescriptor.image_size & digest inside the AVB0 header stayed stale.
"""

import hashlib
import struct
import sys


def fix_and_verify(path: str) -> None:
    with open(path, "r+b") as f:
        f.seek(-64, 2)
        ftr = f.read(64)
        magic, vmaj, vmin, orig_sz, vb_off, vb_sz = struct.unpack(">4sIIQQQ", ftr[:36])
        if magic != b"AVBf":
            print(f"[fix_avb_hash] No AVBf footer in {path}, skipping.")
            return

        f.seek(0)
        payload = f.read(orig_sz)
        f.seek(vb_off)
        vb = bytearray(f.read(vb_sz))
        if vb[:4] != b"AVB0":
            sys.exit(f"ERROR: Expected AVB0 at offset {vb_off}, got {bytes(vb[:4])!r}")

        auth_sz, aux_sz = struct.unpack(">QQ", vb[16:32])
        aux_off = 256 + auth_sz
        if aux_off + 132 > len(vb):
            sys.exit("ERROR: AVB0 auxiliary block truncated")

        tag, nb, old_img_sz, alg_raw, plen, slen, dlen, flags = struct.unpack_from(
            ">QQQ32sIIII", vb, aux_off
        )
        alg = alg_raw.rstrip(b"\x00").decode("ascii", "replace")
        if tag != 2 or alg != "sha256" or dlen != 32:
            sys.exit(f"ERROR: Unsupported AVB descriptor tag={tag} alg={alg} dlen={dlen}")

        salt_off = aux_off + 132 + plen
        digest_off = salt_off + slen
        salt = bytes(vb[salt_off : salt_off + slen])
        new_digest = hashlib.sha256(salt + payload).digest()

        # Patch AvbHashDescriptor.image_size and digest in-place
        struct.pack_into(">Q", vb, aux_off + 16, orig_sz)
        vb[digest_off : digest_off + dlen] = new_digest

        f.seek(vb_off)
        f.write(vb)
        f.flush()

    # Independent read-back verification
    with open(path, "rb") as f:
        f.seek(-64, 2)
        ftr = f.read(64)
        _, _, _, v_orig_sz, v_vb_off, v_vb_sz = struct.unpack(">4sIIQQQ", ftr[:36])
        f.seek(0)
        v_payload = f.read(v_orig_sz)
        f.seek(v_vb_off)
        v_vb = f.read(v_vb_sz)
    v_auth_sz, _ = struct.unpack(">QQ", v_vb[16:32])
    v_aux = 256 + v_auth_sz
    _, _, v_img_sz, _, v_plen, v_slen, v_dlen, _ = struct.unpack_from(">QQQ32sIIII", v_vb, v_aux)
    v_salt = v_vb[v_aux + 132 + v_plen : v_aux + 132 + v_plen + v_slen]
    v_dig = v_vb[v_aux + 132 + v_plen + v_slen : v_aux + 132 + v_plen + v_slen + v_dlen]
    v_calc = hashlib.sha256(v_salt + v_payload[:v_img_sz]).digest()

    if v_img_sz != v_orig_sz or v_dig != v_calc:
        sys.exit(
            f"ERROR: AVB0 verify failed! img_sz={v_img_sz} orig_sz={v_orig_sz} match={v_dig == v_calc}"
        )

    print(
        f"[+] AVB0 SYNCED & VERIFIED: old_img_sz={old_img_sz} -> img_sz={v_img_sz} (== orig_sz), "
        f"sha256_digest=MATCH ({v_dig.hex()[:16]}...)"
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: fix_avb_hash.py <boot.img>")
    fix_and_verify(sys.argv[1])
