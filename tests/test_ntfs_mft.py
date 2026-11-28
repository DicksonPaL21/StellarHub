"""The raw MFT reader (engine/ntfs.py) against synthetic NTFS volumes built in memory: a fragmented MFT whose own run
list continues in extension records listed by record 0's $ATTRIBUTE_LIST, big fragmented files whose size sits in an
extension record, the update-sequence fixups and every check that sends the scan back to the folder walker.

Nothing here opens a real volume: ntfs._open is replaced by an in-memory image."""
import io
import struct
import unittest
from unittest import mock

from stellarhub.engine import ntfs, storage

SECTOR, SPC = 512, 8
CL = SECTOR * SPC                 # 4 KB clusters
REC = 1024                        # 1 KB file records
SEQ_MFT = 1                       # sequence number of $MFT (record 0)
GB = 1024 ** 3
CLAIMED = 64 * GB // CL           # clusters the boot sector says the volume has (only the first 128 are in memory):
                                  # the big files' sizes must fit in the volume


# ------------------------------------------------------------------ builders
def runlist(runs):
    """Mapping pairs for [(lcn or None, clusters)], the first offset absolute, the next ones relative."""
    out, prev = bytearray(), 0
    for lcn, n in runs:
        ln = (n.bit_length() + 7) // 8 or 1
        if lcn is None:
            out += bytes([ln]) + n.to_bytes(ln, "little")
            continue
        d = lcn - prev
        lo = 1
        while not -(1 << (8 * lo - 1)) <= d < (1 << (8 * lo - 1)):
            lo += 1
        out += bytes([lo << 4 | ln]) + n.to_bytes(ln, "little") + d.to_bytes(lo, "little", signed=True)
        prev = lcn
    return bytes(out + b"\0")


def pad8(b):
    return b + bytes(-len(b) % 8)


def resident(t, value, name=""):
    nm = name.encode("utf-16-le")
    off = len(pad8(bytes(0x18 + len(nm))))
    h = bytearray(off)
    struct.pack_into("<IIBBHHHIHBB", h, 0, t, 0, 0, len(name), 0x18, 0, 0, len(value), off, 0, 0)
    h[0x18:0x18 + len(nm)] = nm
    body = bytearray(pad8(bytes(h) + value))
    struct.pack_into("<I", body, 4, len(body))
    return bytes(body)


def nonresident(t, low, high, runs, alloc=0, real=0, name=""):
    nm = name.encode("utf-16-le")
    roff = len(pad8(bytes(0x40 + len(nm))))
    h = bytearray(roff)
    struct.pack_into("<IIBBHHH", h, 0, t, 0, 1, len(name), 0x40, 0, 0)
    struct.pack_into("<QQHH", h, 0x10, low, high, roff, 0)
    struct.pack_into("<QQQ", h, 0x28, alloc, real, real)
    h[0x40:0x40 + len(nm)] = nm
    body = bytearray(pad8(bytes(h) + runlist(runs)))
    struct.pack_into("<I", body, 4, len(body))
    return bytes(body)


def std_info(mtime=0, attrs=0):
    v = bytearray(0x48)
    struct.pack_into("<QQQQI", v, 0, mtime, mtime, mtime, mtime, attrs)
    return resident(0x10, bytes(v))


def file_name(parent, name, ns=1):
    v = bytearray(0x42)
    struct.pack_into("<Q", v, 0, parent | (1 << 48))
    v[0x40], v[0x41] = len(name), ns
    return resident(0x30, bytes(v) + name.encode("utf-16-le"))


def alist_entry(t, vcn, recno, seq=SEQ_MFT, name_len=0):
    e = bytearray(0x20)
    struct.pack_into("<IHBBQQH", e, 0, t, 0x20, name_len, 0x1A, vcn, recno | (seq << 48), 0)
    return bytes(e)


def record(recno, attrs, flags=1, base=0, seq=1, usn=0x0A0B):
    """One FILE record with its update sequence applied (the last 2 bytes of each 512-byte stride replaced)."""
    b = bytearray(REC)
    b[0:4] = b"FILE"
    struct.pack_into("<HHQHHHH", b, 4, 0x30, REC // 512 + 1, 0, seq, 1, 0x38, flags)
    a = 0x38
    for x in attrs:
        b[a:a + len(x)] = x
        a += len(x)
    struct.pack_into("<I", b, a, 0xFFFFFFFF)
    struct.pack_into("<IIQHHI", b, 0x18, a + 8, REC, base, 0, 0, recno)
    struct.pack_into("<H", b, 0x30, usn)
    for i in range(1, REC // 512 + 1):
        p = i * 512 - 2
        b[0x30 + 2 * i:0x32 + 2 * i] = b[p:p + 2]
        struct.pack_into("<H", b, p, usn)
    return b


class Volume:
    """An NTFS volume in memory: a boot sector, the MFT laid out along `mft_runs`, and records placed by number."""

    def __init__(self, clusters=128, mft_runs=((10, 2), (20, 2), (30, 2), (40, 2))):
        self.img = bytearray(clusters * CL)
        self.mft_runs = list(mft_runs)
        boot = self.img
        boot[3:11] = b"NTFS    "
        struct.pack_into("<H", boot, 0x0B, SECTOR)
        boot[0x0D] = SPC
        struct.pack_into("<Q", boot, 0x28, CLAIMED * SPC - 1)
        struct.pack_into("<q", boot, 0x30, mft_runs[0][0])
        boot[0x40] = 0xF6                 # 2**10-byte records
        self.nrec = sum(n for _, n in mft_runs) * CL // REC

    def where(self, r):
        vcn, o = divmod(r * REC, CL)
        v = 0
        for lcn, n in self.mft_runs:
            if vcn < v + n:
                return (lcn + vcn - v) * CL + o
            v += n
        raise IndexError(r)

    def put(self, r, rec):
        p = self.where(r)
        self.img[p:p + REC] = rec

    def open(self, volume):
        return io.BytesIO(bytes(self.img))


def mft_data(low, high, runs, total_clusters=None):
    alloc = (total_clusters or 0) * CL if low == 0 else 0
    return nonresident(0x80, low, high, runs, alloc, alloc)


def build(alist_resident=True, extra=None):
    """The reference volume: $MFT in 4 pieces of 2 clusters (32 records). Record 0 holds the piece for VCN 0-1;
    record 6 (VCN 1, reachable at once) holds VCN 4-7 and record 17 (VCN 4: reachable only once record 6 is read)
    holds VCN 2-3, so the bootstrap needs two passes. Files: a small one, a big VHDX whose $DATA (all of it) sits in
    two extension records, and a pagefile whose first $DATA piece sits in an extension record numbered BEFORE it."""
    v = Volume()
    entries = (alist_entry(0x10, 0, 0) + alist_entry(0x30, 0, 0) + alist_entry(0x80, 0, 0)
               + alist_entry(0x80, 2, 17) + alist_entry(0x80, 4, 6) + alist_entry(0xB0, 0, 0))
    if alist_resident:
        al = resident(0x20, entries)
    else:                                                 # the list in a cluster of its own (LCN 60)
        v.img[60 * CL:60 * CL + len(entries)] = entries
        al = nonresident(0x20, 0, 0, [(60, 1)], CL, len(entries))
    v.put(0, record(0, [std_info(), al, file_name(5, "$MFT", 3), mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
    v.put(6, record(6, [mft_data(4, 7, [(30, 2), (40, 2)])], base=0 | SEQ_MFT << 48))
    v.put(17, record(17, [mft_data(2, 3, [(20, 2)])], base=0 | SEQ_MFT << 48))
    v.put(5, record(5, [std_info(), file_name(5, ".", 3)], flags=3, seq=5))
    v.put(24, record(24, [std_info(), file_name(5, "small.txt"), resident(0x80, b"x" * 100)]))
    # big.vhdx: base 25 (attribute list + name), extension 26 (first piece: the sizes) and 27 (the rest, and a
    # named stream whose own first piece must not replace the file's size)
    v.put(25, record(25, [std_info(), resident(0x20, alist_entry(0x80, 0, 26, 1) + alist_entry(0x80, 1000, 27, 1)),
                          file_name(5, "big.vhdx")]))
    v.put(26, record(26, [nonresident(0x80, 0, 999, [(70, 1000)], 10 * GB, int(9.5 * GB))], base=25 | 1 << 48))
    v.put(27, record(27, [nonresident(0x80, 1000, 2559, [(None, 1560)]),
                          nonresident(0x80, 0, 0, [(90, 1)], CL, 26, name="Zone.Identifier")], base=25 | 1 << 48))
    # pagefile.sys: its first $DATA piece in record 28, the base record (29) comes after it
    v.put(28, record(28, [nonresident(0x80, 0, 9, [(100, 10)], 16 * GB, 16 * GB)], base=29 | 1 << 48))
    v.put(29, record(29, [std_info(), resident(0x20, alist_entry(0x80, 0, 28, 1)), file_name(5, "pagefile.sys")]))
    if extra:
        extra(v)
    return v


def layout_of(v):
    with mock.patch.object(ntfs, "_open", v.open):
        return ntfs.layout("Z:")


def read_of(v):
    with mock.patch.object(ntfs, "_open", v.open):
        return ntfs.read("Z:", workers=1)


# ------------------------------------------------------------------ tests
class Fixups(unittest.TestCase):
    def test_restores_every_512_byte_stride(self):
        b = record(3, [file_name(5, "a" * 200)])         # the name crosses byte 510
        self.assertEqual(b[510:512], b"\x0b\x0a")
        self.assertTrue(ntfs._fixup(b, 0, REC, SECTOR))
        self.assertEqual(bytes(b[510:512]), "a".encode("utf-16-le"))

    def test_strides_are_512_bytes_on_a_4k_native_disk(self):
        b = record(3, [file_name(5, "a" * 200)])
        self.assertTrue(ntfs._fixup(b, 0, REC, 4096))      # the disk's sector size does not change the stride
        self.assertEqual(bytes(b[510:512]), "a".encode("utf-16-le"))

    def test_a_torn_record_is_refused(self):
        b = record(3, [file_name(5, "a")])
        b[1022] ^= 0xFF                                    # the second stride was written, the first not yet
        self.assertFalse(ntfs._fixup(b, 0, REC, SECTOR))

    def test_a_damaged_update_sequence_header_is_refused(self):
        b = record(3, [])
        struct.pack_into("<H", b, 6, 900)                  # more strides than the record has room for
        self.assertFalse(ntfs._fixup(b, 0, REC, SECTOR))


class RunLists(unittest.TestCase):
    def test_relative_offsets_and_sparse_runs(self):
        a = nonresident(0x80, 0, 29, [(100, 10), (50, 5), (None, 5), (5000, 10)])
        self.assertEqual(ntfs._runs(a, 0, len(a)), [(100, 10), (50, 5), (None, 5), (5000, 10)])

    def test_a_run_list_past_its_record_raises(self):
        a = bytearray(nonresident(0x80, 0, 9, [(100, 10)]))
        a[0x43:] = b"\x11" * (len(a) - 0x43)               # no terminator: it would run on into the next attribute
        with self.assertRaises(ntfs.NotAvailable):
            ntfs._runs(a, 0, len(a))

    def test_merge_orders_pieces_and_checks_them(self):
        pieces = [(0, 1, [(10, 2)]), (2, 3, [(20, 2)]), (4, 7, [(30, 2), (40, 2)])]
        self.assertEqual(ntfs._merge(pieces, CL, 8 * CL, 8 * CL, 128), [(10, 2), (20, 2), (30, 2), (40, 2)])
        for bad, why in [
            ([(0, 1, [(10, 2)]), (4, 7, [(30, 4)])], "gap"),
            ([(0, 1, [(10, 2)]), (1, 7, [(30, 7)])], "overlap of pieces"),
            ([(0, 1, [(10, 2)]), (2, 7, [(11, 6)])], "overlapping runs"),
            ([(0, 1, [(10, 2)]), (2, 7, [(125, 6)])], "outside the volume"),
            ([(0, 1, [(0, 2)]), (2, 7, [(30, 6)])], "the boot sector's cluster"),
            ([(0, 1, [(10, 2)]), (2, 6, [(30, 5)])], "fewer clusters than allocated"),
        ]:
            with self.subTest(why), self.assertRaises(ntfs.NotAvailable):
                ntfs._merge(bad, CL, 8 * CL, 8 * CL, 128)


class FragmentedMft(unittest.TestCase):
    def test_runs_continue_in_extension_records(self):
        lay = layout_of(build())
        self.assertEqual(lay["runs"], [(10, 2), (20, 2), (30, 2), (40, 2)])
        self.assertEqual((lay["n"], lay["pieces"], lay["rec"], lay["cluster"]), (32, 3, REC, CL))

    def test_non_resident_attribute_list(self):
        lay = layout_of(build(alist_resident=False))
        self.assertEqual(lay["runs"], [(10, 2), (20, 2), (30, 2), (40, 2)])

    def test_unfragmented_mft_unchanged(self):
        v = Volume(mft_runs=[(10, 8)])
        v.put(0, record(0, [std_info(), file_name(5, "$MFT", 3), mft_data(0, 7, [(10, 8)], 8)]))
        lay = layout_of(v)
        self.assertEqual((lay["runs"], lay["n"], lay["pieces"]), ([(10, 8)], 32, 1))

    def test_the_whole_volume_is_read(self):
        m = read_of(build())
        self.assertEqual(m["n"], 32)
        self.assertEqual(m["mft_pieces"], 3)
        for r, name in [(24, "small.txt"), (25, "big.vhdx"), (29, "pagefile.sys")]:
            with self.subTest(name):
                self.assertTrue(m["flags"][r] & ntfs.F_USED and m["flags"][r] & ntfs.F_NAMED)
                self.assertEqual(m["parent"][r], ntfs.ROOT)
        self.assertEqual(m["size"][24], 100)
        # the size is not the named stream's 26; on the disk, that stream's own cluster counts too
        self.assertEqual((m["size"][25], m["alloc"][25]), (int(9.5 * GB), 10 * GB + CL))
        self.assertEqual(m["names"][25], "big.vhdx")
        self.assertEqual((m["size"][29], m["alloc"][29]), (16 * GB, 16 * GB))
        self.assertEqual(m["names"][29], "pagefile.sys")
        # the MFT's own extension records are not files of their own, nor are the files' extension records
        for r in (6, 17, 26, 27, 28):
            self.assertFalse(m["flags"][r] & ntfs.F_USED, r)

    def test_extension_record_in_another_range(self):
        """With several worker ranges, a file's size can arrive from an extension record parsed in another range."""
        v = build()
        with mock.patch.object(ntfs, "_open", v.open):
            lay = ntfs.layout("Z:")
            low = ntfs.parse_range(lay, 0, 26)
            high = ntfs.parse_range(lay, 26, 32)
        size_low = struct.unpack_from("<q", low[4], 8 * 25)[0]
        self.assertEqual(size_low, 0)                     # the base record alone has no size...
        self.assertIn(25, low[9])                         # ...so its name is kept for the merge
        self.assertEqual(high[10][25][2:4], [int(9.5 * GB), 10 * GB + CL])
        self.assertFalse(low[2][6] & ntfs.F_USED)          # the MFT's own extension record: not a file of its own

    def assert_refused(self, extra, alist_resident=True):
        with self.assertRaises(ntfs.NotAvailable) as c:
            layout_of(build(alist_resident, extra))
        self.assertNotIsInstance(c.exception, ntfs.NotNtfs)
        return str(c.exception)

    def test_torn_extension_record(self):
        def torn(v):
            p = v.where(6) + 1022
            v.img[p] ^= 0xFF
        self.assert_refused(torn)

    def test_extension_record_without_its_piece(self):
        self.assert_refused(lambda v: v.put(6, record(6, [], base=SEQ_MFT << 48)))

    def test_extension_record_of_another_file(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (40, 2)])], base=25 | 1 << 48)))

    def test_extension_record_that_was_reused(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (40, 2)])], base=SEQ_MFT << 48,
                                                       seq=7)))

    def test_extension_record_not_in_use(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (40, 2)])], flags=0,
                                                       base=SEQ_MFT << 48)))

    def test_piece_whose_runs_dont_cover_its_vcns(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (40, 1)])], base=SEQ_MFT << 48)))

    def test_runs_overlapping_another_run(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (20, 2)])], base=SEQ_MFT << 48)))

    def test_run_outside_the_volume(self):
        self.assert_refused(lambda v: v.put(6, record(6, [mft_data(4, 7, [(30, 2), (CLAIMED - 1, 2)])], base=SEQ_MFT << 48)))

    def test_piece_that_maps_itself_is_unreachable(self):
        """The piece for VCN 4-7 kept in record 20 (VCN 5): only that piece could tell where record 20 is."""
        def loop(v):
            v.put(20, record(20, [mft_data(4, 7, [(30, 2), (40, 2)])], base=SEQ_MFT << 48))
            v.put(6, record(6, [], base=SEQ_MFT << 48))
            v.put(0, record(0, [std_info(), resident(0x20, alist_entry(0x80, 0, 0) + alist_entry(0x80, 2, 17)
                                                     + alist_entry(0x80, 4, 20)),
                                mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
        self.assertIn("doesn't reach", self.assert_refused(loop))

    def test_attribute_list_with_a_gap(self):
        def gap(v):
            v.put(0, record(0, [std_info(), resident(0x20, alist_entry(0x80, 0, 0) + alist_entry(0x80, 4, 6)),
                                mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
        self.assert_refused(gap)

    def test_allocated_size_that_doesnt_match_the_runs(self):
        def size(v):
            v.put(0, record(0, [std_info(), resident(0x20, alist_entry(0x80, 0, 0) + alist_entry(0x80, 2, 17)
                                                     + alist_entry(0x80, 4, 6)),
                                mft_data(0, 1, [(10, 2)], 9)], seq=SEQ_MFT))
        self.assert_refused(size)

    def test_damaged_attribute_list(self):
        def bad(v):
            e = bytearray(alist_entry(0x80, 0, 0) + alist_entry(0x80, 2, 17))
            struct.pack_into("<H", e, 0x24, 0x400)          # the second entry claims to be longer than the list
            v.put(0, record(0, [std_info(), resident(0x20, bytes(e)), mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
        self.assert_refused(bad)

    def test_attribute_list_that_starts_elsewhere(self):
        def bad(v):
            v.put(0, record(0, [std_info(), resident(0x20, alist_entry(0x80, 0, 6) + alist_entry(0x80, 2, 17)),
                                mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
        self.assert_refused(bad)

    def test_not_ntfs_is_its_own_case(self):
        v = build()
        v.img[3:11] = b"EXFAT   "
        with self.assertRaises(ntfs.NotNtfs):
            layout_of(v)


class Fallback(unittest.TestCase):
    """storage: a refused MFT read falls back to the walker and tells the UI why (fast_off in the job's data)."""

    class Job:
        cancelled = False

        def __init__(self):
            self.data = {}

        def progress(self, pct=None, text=None, force=False, **data):
            self.data.update(data)

        def stop(self):
            raise RuntimeError("stopped")

    def run_scan(self, err):
        job = self.Job()
        with mock.patch.object(ntfs, "read", side_effect=err), \
                mock.patch.object(storage, "_disk_of", return_value={"root": "Z:\\", "used": 1, "total": 2, "free": 1}), \
                mock.patch.object(storage.ctypes.windll.shell32, "IsUserAnAdmin", return_value=1), \
                mock.patch.object(storage, "_scan_folders") as walker, \
                mock.patch.object(storage, "_finish"), mock.patch.object(storage, "_save_snapshot"):
            s = storage._scan_locked(job, "Z:\\", 2)
        walker.assert_called_once()
        return s, job

    def test_refused_mft_sets_fast_off(self):
        s, job = self.run_scan(ntfs.NotAvailable("the MFT's data pieces leave a gap or overlap"))
        self.assertEqual(s.method, "folders")
        self.assertTrue(s.fast_off)
        self.assertTrue(job.data.get("fast_off"))

    def test_unexpected_error_sets_fast_off(self):
        s, job = self.run_scan(IndexError("bytearray index out of range"))
        self.assertTrue(s.fast_off)
        self.assertTrue(job.data.get("fast_off"))

    def test_not_ntfs_says_nothing(self):
        s, job = self.run_scan(ntfs.NotNtfs("not an NTFS volume"))
        self.assertFalse(s.fast_off)
        self.assertNotIn("fast_off", job.data)


if __name__ == "__main__":
    unittest.main()
