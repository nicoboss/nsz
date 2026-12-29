import hashlib
from io import BytesIO
from pathlib import Path
import random
import struct
import sys
import tempfile
import unittest

from Crypto.Cipher import AES
from Crypto.Util import Counter
import zstandard as zstd

# nsz.nut.Print parses sys.argv at import time (colliding with flags like unittest's -s)
_saved_argv = sys.argv
sys.argv = [_saved_argv[0]]
try:
    from nsz import (
        BlockCompressor,
        Decompressor,
        IndependentNczDecompressor,
        IndependentNczDecompressorConcise,
        SolidCompressor,
    )
    from nsz.Fs import File, Nca, Pfs0, Type
    from nsz.Fs.BaseFs import EncryptedSection
    from nsz.nut import Print
finally:
    sys.argv = _saved_argv

HEADER_SIZE = 0x4000
KEY = bytes(range(16))
CTR = bytes(range(16, 32))
NCA_HEADER = bytes([i % 251 for i in range(HEADER_SIZE)])


def make_ncz(header, sections, payload_plain, block=False, block_exp=14):
    assert len(header) == HEADER_SIZE
    buf = bytearray(header)
    buf += b"NCZSECTN"
    buf += struct.pack("<Q", len(sections))
    for off, sz, ctype, key, ctr in sections:
        buf += struct.pack("<QQQQ", off, sz, ctype, 0) + key + ctr
    if block:
        block_size = 1 << block_exp
        cctx = zstd.ZstdCompressor(level=3)
        compressed = []
        for i in range(0, len(payload_plain), block_size):
            chunk = payload_plain[i : i + block_size]
            comp = cctx.compress(chunk)
            compressed.append(comp if len(comp) < len(chunk) else chunk)
        buf += b"NCZBLOCK"
        buf += struct.pack("<BBBB", 2, 1, 0, block_exp)
        buf += struct.pack("<IQ", len(compressed), len(payload_plain))
        for comp in compressed:
            buf += struct.pack("<I", len(comp))
        for comp in compressed:
            buf += comp
    else:
        buf += zstd.ZstdCompressor(level=3).compress(payload_plain)
    return bytes(buf)


def encrypt_nca_body(sections, plain_after_header):
    out = bytearray(plain_after_header)
    for off, sz, ctype, key, ctr in sections:
        if ctype not in (3, 4):
            continue
        start = max(off, HEADER_SIZE)
        end = off + sz
        if start >= end:
            continue
        cipher = AES.new(
            key,
            AES.MODE_CTR,
            counter=Counter.new(64, prefix=ctr[:8], initial_value=(start >> 4)),
        )
        s_idx = start - HEADER_SIZE
        e_idx = end - HEADER_SIZE
        out[s_idx:e_idx] = cipher.encrypt(bytes(out[s_idx:e_idx]))
    return bytes(out)


def make_pfs0(entries, str_pad=None, first_off_gap=0):
    str_raw = b"\x00".join(name.encode("utf-8") for name, _ in entries) + b"\x00"
    if str_pad is None:
        header_non_padded = 0x10 + len(entries) * 0x18 + len(str_raw)
        str_sz = len(str_raw) + (0x20 - header_non_padded % 0x20)
    else:
        str_sz = str_pad
    assert str_sz >= len(str_raw)
    str_tbl = str_raw + b"\x00" * (str_sz - len(str_raw))
    hdr = bytearray(b"PFS0" + struct.pack("<III", len(entries), str_sz, 0))
    data_off = first_off_gap
    str_off = 0
    for name, data in entries:
        hdr += struct.pack("<QQII", data_off, len(data), str_off, 0)
        data_off += len(data)
        str_off += len(name.encode("utf-8")) + 1
    hdr += str_tbl
    hdr += b"\x00" * first_off_gap
    return bytes(hdr) + b"".join(data for _, data in entries)


def make_hfs0(entries):
    str_raw = b"\x00".join(name.encode("utf-8") for name, _ in entries) + b"\x00"
    hdr = bytearray(b"HFS0" + struct.pack("<III", len(entries), len(str_raw), 0))
    data_off = 0
    str_off = 0
    for name, data in entries:
        hdr += struct.pack("<QQII", data_off, len(data), str_off, 0)
        hdr += b"\x00" * 8
        hdr += b"\x00" * 0x20
        data_off += len(data)
        str_off += len(name.encode("utf-8")) + 1
    return bytes(hdr + str_raw) + b"".join(data for _, data in entries)


def parse_hfs0(buf, offset):
    magic, count, strsz, _ = struct.unpack_from("<4sIII", buf, offset)
    assert magic == b"HFS0"
    hdr_sz = 0x10 + count * 0x40 + strsz
    strs = buf[offset + 0x10 + count * 0x40 : offset + hdr_sz]
    entries = []
    for i in range(count):
        eoff, esz, noff, _ = struct.unpack_from("<QQII", buf, offset + 0x10 + i * 0x40)
        end = strs.find(b"\x00", noff)
        name = strs[noff:end].decode("utf-8")
        entries.append((name, offset + hdr_sz + eoff, esz, eoff))
    return entries


def make_xci(partitions):
    root = make_hfs0(partitions)
    hdr = bytearray(0xF000)
    hdr[0x100:0x104] = b"HEAD"
    struct.pack_into("<Q", hdr, 0x130, 0xF000)
    struct.pack_into("<Q", hdr, 0x138, 0x200)
    return bytes(hdr) + root


class _FakeSection:
    def __init__(self, offset, size, crypto_type, key, ctr):
        self.offset = offset
        self.size = size
        self.cryptoType = crypto_type
        self.cryptoKey = key
        self.cryptoCounter = ctr

    def getEncryptionSections(self):
        return [
            EncryptedSection(
                self.offset,
                self.size,
                self.cryptoType,
                self.cryptoKey,
                self.cryptoCounter,
            )
        ]


class _FakeNca(Nca.Nca):
    def open(
        self,
        file=None,
        mode="rb",
        cryptoType=-1,
        cryptoKey=-1,
        cryptoCounter=-1,
        meta_only=False,
    ):
        return File.File.open(
            self, file, mode, cryptoType, cryptoKey, cryptoCounter, meta_only
        )


def _ctr_encrypt(offset, data):
    cipher = AES.new(
        KEY,
        AES.MODE_CTR,
        counter=Counter.new(64, prefix=CTR[:8], initial_value=(offset >> 4)),
    )
    return cipher.encrypt(data)


def _make_plaintext_for_sections(sections, seed=None):
    total_size = sections[-1][0] + sections[-1][1]
    body_len = total_size - HEADER_SIZE
    if seed is not None:
        return random.Random(seed).randbytes(body_len) if hasattr(random.Random, "randbytes") else bytes(
            random.Random(seed).getrandbits(8) for _ in range(body_len)
        )
    pattern = b"ABCD0123"
    return (pattern * (body_len // len(pattern) + 1))[:body_len]


class TestNczSectionOffsets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_enable_info = Print.enableInfo
        cls._orig_machine_readable = Print.machineReadableOutput
        cls._orig_progress = Print.progress
        Print.enableInfo = False
        Print.machineReadableOutput = True
        Print.progress = lambda *args, **kwargs: None

    @classmethod
    def tearDownClass(cls):
        Print.enableInfo = cls._orig_enable_info
        Print.machineReadableOutput = cls._orig_machine_readable
        Print.progress = cls._orig_progress

    def _assert_nsp_roundtrip(self, td, label, sections, str_pad=0x40, gap=0, seed=None):
        plain = _make_plaintext_for_sections(sections, seed=seed)
        orig_nca = NCA_HEADER + encrypt_nca_body(sections, plain)
        cert = b"C" * 0x700
        cnmt = b"Z" * 0x4E00
        tik = b"T" * 0x2C0
        expected_nsp = make_pfs0(
            [("00.cert", cert), ("11.nca", orig_nca), ("22.cnmt.nca", cnmt), ("00.tik", tik)],
            str_pad=str_pad,
            first_off_gap=gap,
        )
        nsp_path = td / "orig.nsp"
        nsp_path.write_bytes(expected_nsp)

        for block in (False, True):
            with self.subTest(case=label, block=block):
                ncz = make_ncz(NCA_HEADER, sections, plain, block=block)
                nsz_bytes = make_pfs0(
                    [("00.cert", cert), ("11.ncz", ncz), ("22.cnmt.nca", cnmt), ("00.tik", tik)],
                    str_pad=str_pad,
                    first_off_gap=gap,
                )
                nsz_path = td / "test.nsz"
                nsz_path.write_bytes(nsz_bytes)
                out_dir = td / ("out_blk" if block else "out_sld")
                out_dir.mkdir(exist_ok=True)
                dec_path = out_dir / "test.nsp"
                if dec_path.exists():
                    dec_path.unlink()

                Decompressor.decompress(nsz_path, out_dir, False)
                self.assertEqual(dec_path.read_bytes(), expected_nsp)
                # raiseVerificationException=False because synthetic cnmt is not a real META NCA
                Decompressor.verify(nsz_path, False, False, True, nsp_path)

    def test_nsp_decompress_and_verify_offset_matrix(self):
        cases = [
            ("0xC00_single_plain_dlc", [(0xC00, 0x18000, 1, KEY, CTR)], 0x40, 0, None),
            ("0xC00_single_ctr_dlc", [(0xC00, 0x18000, 3, KEY, CTR)], 0x40, 0, None),
            ("0xC00_header_mod32_16", [(0xC00, 0x18000, 3, KEY, CTR)], 0xA0, 0, None),
            ("0xC00_first_off_gap", [(0xC00, 0x18000, 3, KEY, CTR)], 0x40, 0x7EF0, None),
            (
                "0xC00_multi_sec0_crosses_0x4000",
                [(0xC00, 0x10000, 3, KEY, CTR), (0x10C00, 0x8000, 3, KEY, CTR)],
                0x40,
                0,
                None,
            ),
            (
                "0xC00_multi_sec0_ends_before_0x4000",
                [(0xC00, 0x1000, 3, KEY, CTR), (0x1C00, 0x17000, 3, KEY, CTR)],
                0x40,
                0,
                None,
            ),
            ("0x120_single_plain", [(0x120, 0x18000, 1, KEY, CTR)], 0x40, 0, None),
            ("0x4000_single_ctr", [(0x4000, 0x18000, 3, KEY, CTR)], 0x40, 0, None),
            ("0x4200_fakesection_ctr", [(0x4200, 0x18000, 3, KEY, CTR)], 0x40, 0, None),
            (
                "0x4200_fakesection_multi",
                [(0x4200, 0x8000, 3, KEY, CTR), (0xC200, 0x8000, 1, KEY, CTR)],
                0x40,
                0,
                None,
            ),
            (
                "0xC00_incompressible_last_block",
                [(0xC00, 0x18000, 1, KEY, CTR)],
                0x40,
                0,
                7,
            ),
        ]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            for label, sections, str_pad, gap, seed in cases:
                self._assert_nsp_roundtrip(
                    td, label, sections, str_pad=str_pad, gap=gap, seed=seed
                )

    def test_nsp_fix_padding_preserves_align0x20_semantics(self):
        # 4 entries: 0x10 + 4*0x18 = 0x70; non-padded name table length 0x90 -> total 0x100 (mod 0x20 == 0)
        # align0x20 adds 0x20 bytes -> 0x120 header size
        sections = [(0xC00, 0x18000, 1, KEY, CTR)]
        plain = _make_plaintext_for_sections(sections)
        orig_nca = NCA_HEADER + plain
        ncz = make_ncz(NCA_HEADER, sections, plain, block=True)
        # Build names totaling 0x90 bytes including trailing NULs
        name_a = "a" * 30 + ".cert"  # 35
        name_b = "b" * 30 + ".nca"   # 34
        name_b_z = "b" * 30 + ".ncz" # 34
        name_c = "c" * 30 + ".cnmt.nca"  # 39
        name_d = "d" * 28 + ".tik"   # 32 -> 35+1 + 34+1 + 39+1 + 32+1 = 144 = 0x90
        entries_nsz = [
            (name_a, b"C" * 0x100),
            (name_b_z, ncz),
            (name_c, b"M" * 0x200),
            (name_d, b"T" * 0x100),
        ]
        entries_expected = [
            (name_a, b"C" * 0x100),
            (name_b, orig_nca),
            (name_c, b"M" * 0x200),
            (name_d, b"T" * 0x100),
        ]
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            nsz_path = td / "pad.nsz"
            nsp_path = td / "pad_expected.nsp"
            # Input unpadded (str_pad == 0x90); fixPadding=True pads to 0xB0 (total hdr 0x120)
            nsz_path.write_bytes(make_pfs0(entries_nsz, str_pad=0x90))
            expected_bytes = make_pfs0(entries_expected, str_pad=0xB0)
            nsp_path.write_bytes(expected_bytes)
            out_dir = td / "out"
            out_dir.mkdir()
            Decompressor.decompress(nsz_path, out_dir, True)
            self.assertEqual((out_dir / "pad.nsp").read_bytes(), expected_bytes)
            Decompressor.verify(nsz_path, True, False, True, nsp_path)

    def test_short_ncz_raises_instead_of_corrupting_pfs0(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            short_ncz = make_ncz(
                NCA_HEADER, [(0xC00, 0x18000, 1, KEY, CTR)], b"A" * 0x10000, block=False
            )
            nsz_path = td / "short.nsz"
            nsz_path.write_bytes(
                make_pfs0([("11.ncz", short_ncz), ("22.cnmt.nca", b"M" * 0x1000)], str_pad=0x40)
            )
            out_dir = td / "out"
            out_dir.mkdir()
            with self.assertRaises(Decompressor.VerificationException):
                Decompressor.decompress(nsz_path, out_dir, False)

    def test_short_ncz_raises_instead_of_corrupting_hfs0(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            short_ncz = make_ncz(
                NCA_HEADER, [(0xC00, 0x10000, 1, KEY, CTR)], b"U" * 0xC400, block=True
            )
            xcz_path = td / "short.xcz"
            xcz_path.write_bytes(make_xci([("update", make_hfs0([("fw.ncz", short_ncz)]))]))
            out_dir = td / "out"
            out_dir.mkdir()
            with self.assertRaises(Decompressor.VerificationException):
                Decompressor.decompress(xcz_path, out_dir, False)

    def test_xcz_decompress_multi_partition_offsets(self):
        upd_secs = [(0xC00, 0x10000, 1, KEY, CTR)]
        upd_plain = _make_plaintext_for_sections(upd_secs)
        a_secs = [(0xC00, 0x18000, 3, KEY, CTR)]
        a_plain = _make_plaintext_for_sections(a_secs)
        b_secs = [(0x4200, 0x8000, 3, KEY, CTR)]
        b_plain = _make_plaintext_for_sections(b_secs)
        c_data = b"M" * 0x4E00

        expected = {
            "fw.nca": NCA_HEADER + encrypt_nca_body(upd_secs, upd_plain),
            "a.nca": NCA_HEADER + encrypt_nca_body(a_secs, a_plain),
            "b.nca": NCA_HEADER + encrypt_nca_body(b_secs, b_plain),
            "c.dat": c_data,
        }
        for block in (False, True):
            with self.subTest(block=block):
                with tempfile.TemporaryDirectory() as td:
                    td = Path(td)
                    xcz_path = td / "game.xcz"
                    xcz_path.write_bytes(
                        make_xci(
                            [
                                ("update", make_hfs0([("fw.ncz", make_ncz(NCA_HEADER, upd_secs, upd_plain, block=block))])),
                                ("normal", make_hfs0([])),
                                (
                                    "secure",
                                    make_hfs0(
                                        [
                                            ("a.ncz", make_ncz(NCA_HEADER, a_secs, a_plain, block=block)),
                                            ("b.ncz", make_ncz(NCA_HEADER, b_secs, b_plain, block=block)),
                                            ("c.dat", c_data),
                                        ]
                                    ),
                                ),
                            ]
                        )
                    )
                    out_dir = td / "out"
                    out_dir.mkdir()
                    Decompressor.decompress(xcz_path, out_dir, False)
                    raw = (out_dir / "game.xci").read_bytes()
                    parts = parse_hfs0(raw, 0xF000)
                    self.assertEqual([p[0] for p in parts], ["update", "normal", "secure"])
                    seen = {}
                    for pname, pabs, psz, _ in parts:
                        for fname, fabs, fsz, _ in parse_hfs0(raw, pabs):
                            seen[fname] = raw[fabs : fabs + fsz]
                    self.assertEqual(seen, expected)

    def test_compress_roundtrip_multi_section_ending_before_0x4000(self):
        s0_sz, s1_sz = 0x1000, 0x17000
        nca_bytes = (
            NCA_HEADER[:0xC00]
            + _ctr_encrypt(0xC00, b"X" * s0_sz)
            + _ctr_encrypt(0x1C00, b"Y" * s1_sz)
        )
        self.assertEqual(len(nca_bytes), 0x18C00)
        for mode in ("solid", "block"):
            with self.subTest(mode=mode):
                with tempfile.TemporaryDirectory() as td:
                    td = Path(td)
                    nca_path = td / "11.nca"
                    nca_path.write_bytes(nca_bytes)
                    fake_nca = _FakeNca(str(nca_path), "rb")
                    try:
                        fake_nca._path = "11.nca"
                        fake_nca.sections = [
                            _FakeSection(0xC00, s0_sz, Type.Crypto.CTR, KEY, CTR),
                            _FakeSection(0x1C00, s1_sz, Type.Crypto.CTR, KEY, CTR),
                        ]
                        fake_nca.header = type(
                            "H", (), {"contentType": Type.Content.PUBLICDATA}
                        )()
                        out_nsz = td / "out.nsz"
                        with Pfs0.Pfs0Stream(0x80, 0x40, str(out_nsz)) as writer:
                            if mode == "solid":
                                SolidCompressor.processContainer(
                                    [fake_nca], writer, 3, True, False, 1, {0: [0, 0, 0, ""]}, 0, None
                                )
                            else:
                                # Windows spawn passes sys.argv to workers, and nsz.nut.Print parses sys.argv on import
                                saved_argv = sys.argv
                                sys.argv = [saved_argv[0]]
                                try:
                                    BlockCompressor.blockCompressContainer(
                                        [fake_nca], writer, 3, True, False, 14, 1
                                    )
                                finally:
                                    sys.argv = saved_argv
                    finally:
                        fake_nca.close()

                    out_dir = td / "dec"
                    out_dir.mkdir()
                    Decompressor.decompress(out_nsz, out_dir, False)
                    raw = (out_dir / "out.nsp").read_bytes()
                    magic, count, strsz, _ = struct.unpack_from("<4sIII", raw, 0)
                    self.assertEqual((magic, count, strsz), (b"PFS0", 1, 0x40))
                    e0_off, e0_sz = struct.unpack_from("<QQ", raw, 0x10)
                    self.assertEqual(e0_off, 0x18)
                    self.assertEqual(e0_sz, len(nca_bytes))
                    self.assertEqual(raw[0x80:], nca_bytes)

    def test_independent_decompressors(self):
        cases = [
            ("0xC00_ctr", [(0xC00, 0x18000, 3, KEY, CTR)], None),
            (
                "0xC00_multi_sec0_ends_before_0x4000",
                [(0xC00, 0x1000, 3, KEY, CTR), (0x1C00, 0x17000, 3, KEY, CTR)],
                None,
            ),
            ("0x4200_fakesection_ctr", [(0x4200, 0x18000, 3, KEY, CTR)], None),
            ("0x4000_incompressible_last_block", [(0x4000, 0x12000, 1, KEY, CTR)], 42),
        ]
        for label, sections, seed in cases:
            plain = _make_plaintext_for_sections(sections, seed=seed)
            expected = NCA_HEADER + encrypt_nca_body(sections, plain)
            for block in (False, True):
                ncz = make_ncz(NCA_HEADER, sections, plain, block=block)
                for mod_name, mod in (
                    ("IndependentNczDecompressor", IndependentNczDecompressor),
                    (
                        "IndependentNczDecompressorConcise",
                        IndependentNczDecompressorConcise,
                    ),
                ):
                    with self.subTest(case=label, block=block, module=mod_name):
                        fout = BytesIO()
                        getattr(mod, "__decompressNcz")(BytesIO(ncz), fout)
                        self.assertEqual(fout.getvalue(), expected)


if __name__ == "__main__":
    unittest.main()
