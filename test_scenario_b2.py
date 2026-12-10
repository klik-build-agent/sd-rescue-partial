import os, tempfile
import partial_engine as eng
import partial_ntfs as ntfs

MB = 1024*1024; SEC = 512
SEC_PER_CL = 8; CL = SEC*SEC_PER_CL
RECSZ = 1024

def wsec(f, i, b, sig=False):
    b = bytearray(b)
    if sig:
        b[510:512] = b'\x55\xaa'
    f.seek(i*SEC); f.write(bytes(b))

def boot(hidden, total_field, mft_lcn):
    b = bytearray(SEC); b[3:11] = b'NTFS    '; b[11:13] = (SEC).to_bytes(2,'little')
    b[13] = SEC_PER_CL; b[32:36] = hidden.to_bytes(4,'little')
    b[40:48] = total_field.to_bytes(8,'little'); b[48:56] = mft_lcn.to_bytes(8,'little')
    b[64] = 0xF6; b[510:512] = b'\x55\xaa'
    return bytes(b)

def a_name(name, parent):
    nm = name.encode('utf-16-le')
    content = bytearray(66 + len(nm))
    content[0:8] = (parent).to_bytes(8,'little')
    content[64] = len(name); content[65] = 1
    content[66:66+len(nm)] = nm
    ln = 24 + len(content)
    h = bytearray(24)
    h[0:4] = (0x30).to_bytes(4,'little'); h[4:8] = ln.to_bytes(4,'little')
    h[16:20] = len(content).to_bytes(4,'little'); h[20:22] = (24).to_bytes(2,'little')
    return bytes(h) + bytes(content)

def a_data_nonres(runs, size):
    ln = 64 + len(runs)
    h = bytearray(64)
    h[0:4] = (0x80).to_bytes(4,'little'); h[4:8] = ln.to_bytes(4,'little')
    h[8] = 1
    h[16:24] = (0).to_bytes(8,'little'); h[24:32] = ((size+CL-1)//CL - 1).to_bytes(8,'little')
    h[32:34] = (64).to_bytes(2,'little')
    h[40:48] = (((size+CL-1)//CL)*CL).to_bytes(8,'little'); h[48:56] = size.to_bytes(8,'little')
    h[56:64] = size.to_bytes(8,'little')
    return bytes(h) + runs

def a_data_res(data):
    ln = 24 + len(data)
    h = bytearray(24)
    h[0:4] = (0x80).to_bytes(4,'little'); h[4:8] = ln.to_bytes(4,'little')
    h[16:20] = len(data).to_bytes(4,'little'); h[20:22] = (24).to_bytes(2,'little')
    return bytes(h) + data

def record(attrs, is_dir=False):
    rec = bytearray(RECSZ)
    rec[0:4] = b'FILE'; rec[20:22] = (56).to_bytes(2,'little')
    rec[22:24] = (3 if is_dir else 1).to_bytes(2,'little')
    o = 56
    for a in attrs:
        rec[o:o+len(a)] = a; o += len(a)
    rec[o:o+4] = b'\xff\xff\xff\xff'
    return bytes(rec)

def run1(count, lcn):
    if lcn < 128:
        return bytes([0x11, count, lcn])
    return bytes([0x21, count, lcn & 0xFF, (lcn >> 8) & 0xFF]) if lcn < 32768 else None

size = 1100*MB; disk_sectors = size//SEC
P = 2048
NEW_PART = 65536                        # new small partition/table entry: 32MB
N_ORIG = disk_sectors - P               # original partition sectors
OLD_TOTAL = N_ORIG - 1                  # NTFS TotalSectors field = N-1
OLD_MFT_LCN = 1000
NEW_MFT_LCN = 4

docs = [("מסמכי עבודה", "חוזה-שכירות.docx", 9000), ("מסמכי עבודה", "הצעת מחיר.pdf", 3000),
        ("תיקייה", "קובץ.txt", 500)]

NRECS = 40
mft_clusters = (NRECS*RECSZ)//CL
runs0 = run1(mft_clusters, OLD_MFT_LCN) + b'\x00'

records = {}
records[0] = record([a_name('$MFT', 5), a_data_nonres(runs0, NRECS*RECSZ)])
records[5] = record([a_name('.', 5)], is_dir=True)
records[24] = record([a_name('מסמכי עבודה', 5)], is_dir=True)
records[25] = record([a_name('תיקייה', 5)], is_dir=True)
datalcn = OLD_MFT_LCN + mft_clusters + 2
content_at = []
for i, (d, name, sz) in enumerate(docs):
    parent = 24 if d == 'מסמכי עבודה' else 25
    cnt = (sz + CL - 1)//CL
    records[26+i] = record([a_name(name, parent), a_data_nonres(run1(cnt, datalcn) + b'\x00', sz)])
    content_at.append((datalcn, bytes((65+i))*sz))
    datalcn += cnt + 2

blob = bytearray(NRECS*RECSZ)
for idx, rec in records.items():
    blob[idx*RECSZ:(idx+1)*RECSZ] = rec
blob = bytes(blob)

f = tempfile.NamedTemporaryFile(prefix='scnb2-', suffix='.img', delete=False)
f.truncate(size)
wsec(f, disk_sectors-1, boot(P, OLD_TOTAL, OLD_MFT_LCN))
base = P + OLD_MFT_LCN*SEC_PER_CL
for i in range((len(blob)+SEC-1)//SEC):
    wsec(f, base+i, blob[i*SEC:(i+1)*SEC])
for lcn, data in content_at:
    wsec(f, P + lcn*SEC_PER_CL, data)
wsec(f, P, boot(P, OLD_TOTAL, OLD_MFT_LCN))  # variant: primary boot intact, full size; only the table entry was shrunk
mbr = bytearray(SEC)
mbr[446+16:446+32] = bytes([0,0,0,0,7,0,0,0]) + P.to_bytes(4,'little') + NEW_PART.to_bytes(4,'little')
wsec(f, 0, mbr, sig=True)
f.flush(); os.fsync(f.fileno())
fpath = f.name
print('image:', fpath, os.path.getsize(fpath))

fh = open(fpath, 'rb', buffering=0)
rd = eng.Reader(fh, size, SEC)
logs = []
info = eng.analyze(rd, SEC, size, logs.append, lambda: False)
print('verdict:', info['verdict'][1])
cands = eng.scan_lost(rd, SEC, size, info['parts'], lambda: False, logs.append, lambda *a: None, full=False)
bak = [c for c in cands if c['fs'] == 'NTFS' and c.get('from_backup')]
assert bak, 'backup-boot candidate not found'
c = bak[0]
assert c['lba'] == P, (c['lba'], P)
print('candidate via backup: start', c['lba'], 'sectors', c['sectors'], '(%.2f GB)' % (c['sectors']*SEC/1e9))
dest = tempfile.mkdtemp(prefix='scnb2-out-')
vol = ntfs.Volume(rd, SEC, c['lba'], boot=c['boot'])
st = ntfs.extract(vol, dest, lambda s: None, lambda: False, lambda *a: None)
print('extract:', st)
assert st['files'] == len(docs), st
assert st['skipped'] == 0
for d, name, sz in docs:
    got = os.path.join(dest, d, name)
    assert os.path.isfile(got), 'missing ' + got
    assert os.path.getsize(got) == sz, (got, os.path.getsize(got), sz)
assert os.path.isfile(os.path.join(dest, '_sd-rescue-resume.jsonl'))
st2 = ntfs.extract(vol, dest, lambda s: None, lambda: False, lambda *a: None)
assert st2['copied'] == 0 and st2['existing'] == len(docs), st2
print('resume re-run:', st2)
os.unlink(os.path.join(dest, '_sd-rescue-resume.jsonl'))
st3 = ntfs.extract(vol, dest, lambda s: None, lambda: False, lambda *a: None)
assert st3['copied'] == len(docs) and st3.get('existing_unverified') == len(docs), st3
for d, name, sz in docs:
    stem, ext = os.path.splitext(name)
    assert os.path.isfile(os.path.join(dest, d, '%s (2)%s' % (stem, ext))), 'renamed copy missing'
print('no-manifest re-run re-copied to new names:', st3)
fh.close(); os.unlink(fpath)
print('SCENARIO B OK')
