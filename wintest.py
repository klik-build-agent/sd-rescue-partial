"""Real-Windows test: VHD disk, v4 raw disk reader, engine analyze + carve."""
import os, subprocess, sys, io, random, hashlib, shutil, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, '.')
import sdr_partial as sp
from PIL import Image
import partial_engine as pe
v4 = sp.v4

def sh(cmd):
    r = subprocess.run(['powershell', '-NoProfile', '-Command', cmd], capture_output=True, text=True)
    print(cmd[:80], '->', r.stdout.strip()[:300], r.stderr.strip()[:300]); return r.stdout.strip()

script = 'create vdisk file=C:\\t.vhd maximum=96 type=fixed\nselect vdisk file=C:\\t.vhd\nattach vdisk\ncreate partition primary\nformat fs=ntfs quick label=T\nassign letter=V\n'
open('C:\\dp.txt', 'w').write(script)
print(subprocess.run(['diskpart', '/s', 'C:\\dp.txt'], capture_output=True, text=True).stdout)
num = int(sh("(Get-DiskImage -ImagePath C:\\t.vhd | Get-Disk).Number"))
random.seed(3)
hashes = {}
for i in range(6):
    im = Image.new('RGB', (500, 400)); px = im.load()
    for x in range(500):
        for y in range(400): px[x, y] = (random.randrange(256), random.randrange(256), random.randrange(256))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=92); data = b.getvalue()
    with open('V:\\IMG_%d.jpg' % i, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    hashes[hashlib.sha1(data).hexdigest()] = len(data)
time.sleep(2)
disk = [d for d in v4.list_disks() if d['Number'] == num][0]
print('disk', disk)
ss = int(disk['Sector'])
path = v4.device_path(num)
length = v4.device_length(path)
print('length', length, 'expected ~', 96 * 1048576)
assert length and length > 90 * 1048576
import winprobe
found = [x for x in winprobe.list_disks_robust() if x['Number'] == num]
print('PROBE', found)
assert found and found[0]['Size'] > 90 * 1048576 and 'V' in found[0]['Letters'], 'robust probe wrong'
fh = v4.open_raw_disk(path, ss, False)
rd = pe.Reader(fh, length, ss, timeout=25)
logs = []
f = pe.analyze(rd, ss, length, lambda s: print(s), lambda: False)
print('VERDICT', f['verdict'])
shutil.rmtree('C:\\out', ignore_errors=True)
st = pe.carve(rd, ss, length, 'C:\\out', lambda s: print(s), lambda: False, None, lambda n: True)
print(st, 'bad sectors', len(rd.bad))
got = set()
for n in os.listdir('C:\\out'):
    got.add(hashlib.sha1(open(os.path.join('C:\\out', n), 'rb').read()).hexdigest())
print('recovered identical:', len(got & set(hashes)), 'of', len(hashes))
fh.close()
assert len(got & set(hashes)) >= 5, 'carve recovered too few'
fh.close()

# ---------------- phase 2: the friend's case ----------------
# VHD with a small first partition and a big NTFS data partition; then the
# second MBR entry is erased, so Windows sees only a fraction of the disk.
print('=== phase 2: lost partition ===')
script2 = ('create vdisk file=C:\\t2.vhd maximum=200 type=fixed\n'
           'select vdisk file=C:\\t2.vhd\nattach vdisk\n'
           'create partition primary size=32\nformat fs=ntfs quick label=REC\n'
           'create partition primary\nformat fs=ntfs quick label=DATA\nassign letter=X\n')
open('C:\\dp2.txt', 'w').write(script2)
print(subprocess.run(['diskpart', '/s', 'C:\\dp2.txt'], capture_output=True, text=True).stdout)
num2 = int(sh("(Get-DiskImage -ImagePath C:\\t2.vhd | Get-Disk).Number"))
os.makedirs('X:\\תמונות', exist_ok=True)
os.makedirs('X:\\docs', exist_ok=True)
hashes2 = {}
for i in range(3):
    im = Image.new('RGB', (400, 300)); px = im.load()
    for x in range(400):
        for y in range(300): px[x, y] = (random.randrange(256), random.randrange(256), random.randrange(256))
    b = io.BytesIO(); im.save(b, 'JPEG', quality=90); data = b.getvalue()
    with open('X:\\תמונות\\pic_%d.jpg' % i, 'wb') as fo:
        fo.write(data); fo.flush(); os.fsync(fo.fileno())
    hashes2[hashlib.sha1(data).hexdigest()] = 'תמונות/pic_%d.jpg' % i
note = 'פגישה ביום שלישי'.encode('utf-8')
with open('X:\\docs\\note.txt', 'wb') as fo:
    fo.write(note); fo.flush(); os.fsync(fo.fileno())
p2 = sh("(Get-Partition -DiskNumber %d -PartitionNumber 2 | Select-Object Offset,Size | ConvertTo-Json)" % num2)
print('p2 before erase:', p2)
time.sleep(2)
sh("Dismount-DiskImage -ImagePath C:\\t2.vhd")
# erase the second MBR partition entry directly in the fixed VHD file
with open('C:\\t2.vhd', 'r+b') as vf:
    vf.seek(446 + 16)
    assert vf.read(16)[4] in (7, 0x07), 'expected NTFS entry at slot 2'
    vf.seek(446 + 16)
    vf.write(bytes(16))
sh("Mount-DiskImage -ImagePath C:\\t2.vhd")
time.sleep(3)
num2 = int(sh("(Get-DiskImage -ImagePath C:\\t2.vhd | Get-Disk).Number"))
parts_now = sh("(Get-Partition -DiskNumber %d | Measure-Object).Count" % num2)
print('partitions visible after erase:', parts_now)
assert parts_now == '1', 'erasing the entry did not hide the partition'
disk2 = [d for d in v4.list_disks() if d['Number'] == num2][0]
ss2 = int(disk2['Sector'])
path2 = v4.device_path(num2)
length2 = v4.device_length(path2)
fh2 = v4.open_raw_disk(path2, ss2, False)
rd2 = pe.Reader(fh2, length2, ss2, timeout=25)
f2 = pe.analyze(rd2, ss2, length2, lambda s: print(s), lambda: False)
print('VERDICT2', f2['verdict'])
assert f2['gap'] > length2 // 2, 'gap not detected'
assert f2['verdict'][0] == 'warn' and 'אבודה' in f2['verdict'][1], 'wrong verdict'
lost = [h for h in f2['lost'] if h['fs'] == 'NTFS']
assert lost, 'lost NTFS not found'
cand = max(lost, key=lambda h: h['sectors'] or 0)
print('lost candidate:', cand)
import partial_ntfs as pn
vol = pn.Volume(rd2, ss2, cand['lba'])
shutil.rmtree('C:\\out2', ignore_errors=True)
st2 = pn.extract(vol, 'C:\\out2', lambda s: print(s), lambda: False, lambda *a: None, lambda n: True)
print(st2)
got2 = {}
for root_, _, files_ in os.walk('C:\\out2'):
    for n in files_:
        full = os.path.join(root_, n)
        rel = os.path.relpath(full, 'C:\\out2').replace(os.sep, '/')
        got2[hashlib.sha1(open(full, 'rb').read()).hexdigest()] = rel
match = [h for h in hashes2 if h in got2]
print('ntfs files recovered with paths:', len(match), 'of', len(hashes2))
assert len(match) == len(hashes2), 'ntfs extract missing files'
assert got2.get(hashlib.sha1(note).hexdigest()) == 'docs/note.txt', 'note.txt path wrong'
# restore the partition record (the write step)
sec0 = rd2.read(0, ss2)
new0, slot = pe.mbr_backup_and_entry(sec0, ss2, cand['lba'], cand['sectors'])
print('restoring entry at slot', slot)
with open('C:\\sec0-backup.bin', 'wb') as bf:
    bf.write(sec0)
fhw = v4.open_raw_disk(path2, ss2, True)
fhw.seek(0); fhw.write(new0); fhw.flush()
try:
    os.fsync(fhw.fileno())
except Exception as e:
    print('fsync:', e)
fhw.seek(0); back = fhw.read(len(new0)); fhw.close(); fh2.close()
assert back[:512] == new0[:512], 'write verify failed'
sh("Dismount-DiskImage -ImagePath C:\\t2.vhd")
time.sleep(2)
sh("Mount-DiskImage -ImagePath C:\\t2.vhd")
time.sleep(4)
num2 = int(sh("(Get-DiskImage -ImagePath C:\\t2.vhd | Get-Disk).Number"))
pc = sh("(Get-Partition -DiskNumber %d | Measure-Object).Count" % num2)
print('partitions after restore:', pc)
assert pc == '2', 'restored partition not visible'
letter = sh("(Get-Partition -DiskNumber %d -PartitionNumber 2 | Get-Volume).DriveLetter" % num2)
if not letter:
    sh("Get-Partition -DiskNumber %d -PartitionNumber 2 | Set-Partition -NewDriveLetter X" % num2)
    letter = 'X'
    time.sleep(2)
ok = sh("Test-Path '%s:\\תמונות\\pic_0.jpg'" % letter)
print('files visible after restore:', ok)
assert ok == 'True', 'restored partition does not open'
sh("Dismount-DiskImage -ImagePath C:\\t2.vhd")
print('PHASE2 OK')

# PHASE 3: winprobe diagnostics helpers
sh("Mount-DiskImage -ImagePath C:\\t2.vhd")
time.sleep(4)
num3 = int(sh("(Get-DiskImage -ImagePath C:\\t2.vhd | Get-Disk).Number"))
letter3 = sh("(Get-Partition -DiskNumber %d -PartitionNumber 1 | Get-Volume).DriveLetter" % num3)
print('phase3 disk', num3, 'letter', letter3)
if not letter3:
    sh("Get-Partition -DiskNumber %d -PartitionNumber 1 | Set-Partition -NewDriveLetter Y" % num3)
    time.sleep(2)
    letter3 = 'Y'
    print('phase3 assigned letter Y explicitly')
assert letter3, 'no drive letter after remount'
import winprobe
sigs = winprobe.list_signatures()
print('signatures:', sigs)
assert isinstance(sigs, dict) and num3 in sigs, 'test disk signature missing'
lb = winprobe.letter_boot(letter3)
print('letter_boot:', None if lb is None else (lb[3:11], len(lb)))
assert lb and lb[3:11] == b'NTFS    ', 'letter_boot did not return the NTFS boot sector'
nd = winprobe.nodrives_policy()
print('nodrives_policy:', nd)
assert nd is None or isinstance(nd, int), 'nodrives_policy unexpected type'
sh("Dismount-DiskImage -ImagePath C:\\t2.vhd")
print('PHASE3 OK')


# PHASE 4: reformatted-small scenario on real Windows.
# Big NTFS full of documents, then the table entry is shrunk to 32MB (like the friend's disk).
# The tool must find the original filesystem via the backup boot sector at the end of the disk,
# copy the documents read-only with names and folders, and then restoring the entry length
# (on this test disk only) must make Windows mount the full filesystem again.
script4 = ('create vdisk file=C:\\t3.vhd maximum=600 type=fixed\n'
           'select vdisk file=C:\\t3.vhd\nattach vdisk\n'
           'create partition primary\nformat fs=ntfs quick label=BIG\nassign letter=W\n')
open('C:\\dp4.txt', 'w').write(script4)
print(subprocess.run(['diskpart', '/s', 'C:\\dp4.txt'], capture_output=True, text=True).stdout)
num4 = int(sh("(Get-DiskImage -ImagePath C:\\t3.vhd | Get-Disk).Number"))
docs4 = {}
os.makedirs('W:\\מסמכי עבודה', exist_ok=True)
os.makedirs('W:\\תיקייה', exist_ok=True)
for rel, sz in [('מסמכי עבודה\\חוזה.docx', 21000), ('מסמכי עבודה\\הצעה.pdf', 9000), ('תיקייה\\קובץ.txt', 700)]:
    data = os.urandom(sz)
    with open('W:\\' + rel, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    docs4[hashlib.sha1(data).hexdigest()] = rel.replace('\\', '/')
time.sleep(2)
sh("Dismount-DiskImage -ImagePath C:\\t3.vhd")
with open('C:\\t3.vhd', 'r+b') as vf:
    sec0_4 = vf.read(512)
    slot4 = next(i for i in range(4) if sec0_4[446 + 16*i + 4] == 7)
    orig_sectors4 = int.from_bytes(sec0_4[446 + 16*slot4 + 12: 446 + 16*slot4 + 16], 'little')
    start4 = int.from_bytes(sec0_4[446 + 16*slot4 + 8: 446 + 16*slot4 + 12], 'little')
    vf.seek(0); vf.write(pe.mbr_extend_entry(sec0_4, slot4, 65536)); vf.flush(); os.fsync(vf.fileno())
print('shrunk entry: slot', slot4, 'start', start4, 'orig sectors', orig_sectors4)
sh("Mount-DiskImage -ImagePath C:\\t3.vhd")
time.sleep(4)
num4 = int(sh("(Get-DiskImage -ImagePath C:\\t3.vhd | Get-Disk).Number"))
disk4 = [d for d in v4.list_disks() if d['Number'] == num4][0]
path4 = disk4['Path']; ss4 = disk4['SectorSize']; size4 = disk4['Size']
fh4 = v4.open_raw_disk(path4, ss4, False)
rd4 = pe.Reader(fh4, size4, ss4)
logs4 = []
f4 = pe.analyze(rd4, ss4, size4, logs4.append, lambda: False)
print('phase4 verdict:', f4['verdict'][1])
cands4 = pe.scan_lost(rd4, ss4, size4, f4['parts'], lambda: False, logs4.append, lambda *a: None, full=False)
bak4 = [c for c in cands4 if c.get('from_backup')]
assert bak4, 'no backup-boot candidate on phase4 disk'
c4 = bak4[0]
assert abs(c4['lba'] - start4) < 2048 and abs(c4['sectors'] - orig_sectors4) < 2048, (c4['lba'], start4, c4['sectors'], orig_sectors4)
print('phase4 candidate matches original partition:', c4['lba'], c4['sectors'])
vol4 = pn.Volume(rd4, ss4, c4['lba'], boot=c4['boot'])
shutil.rmtree('C:\\out4', ignore_errors=True)
st4 = pn.extract(vol4, 'C:\\out4', lambda s: print(s), lambda: False, lambda *a: None)
print(st4)
got4 = {}
for root_, _, files_ in os.walk('C:\\out4'):
    for n in files_:
        if n == '_sd-rescue-resume.jsonl':
            continue
        full = os.path.join(root_, n)
        rel = os.path.relpath(full, 'C:\\out4').replace(os.sep, '/')
        got4[hashlib.sha1(open(full, 'rb').read()).hexdigest()] = rel
match4 = [h for h in docs4 if h in got4]
print('phase4 documents recovered:', len(match4), 'of', len(docs4))
assert len(match4) == len(docs4), 'phase4 extract missing documents'
for h, rel in docs4.items():
    assert got4.get(h) == rel, (h, rel, got4.get(h))
st4b = pn.extract(vol4, 'C:\\out4', lambda s: None, lambda: False, lambda *a: None)
assert st4b['copied'] == 0 and st4b.get('existing') == len(docs4), st4b
print('phase4 resume:', st4b)
# restore the entry length on this test disk only, then Windows must mount the full filesystem
fh4.close()
fhw4 = v4.open_raw_disk(path4, ss4, True)
fhw4.seek(0); sec0_now = fhw4.read(512)
fhw4.seek(0); fhw4.write(pe.mbr_extend_entry(sec0_now, slot4, orig_sectors4)); fhw4.flush()
try:
    os.fsync(fhw4.fileno())
except Exception as e:
    print('fsync:', e)
fhw4.close()
sh("Dismount-DiskImage -ImagePath C:\\t3.vhd")
time.sleep(2)
sh("Mount-DiskImage -ImagePath C:\\t3.vhd")
time.sleep(4)
num4b = int(sh("(Get-DiskImage -ImagePath C:\\t3.vhd | Get-Disk).Number"))
letter4 = sh("(Get-Partition -DiskNumber %d -PartitionNumber 1 | Get-Volume).DriveLetter" % num4b)
if not letter4:
    sh("Get-Partition -DiskNumber %d -PartitionNumber 1 | Set-Partition -NewDriveLetter W" % num4b)
    time.sleep(2)
    letter4 = 'W'
    print('phase4 assigned letter W explicitly')
size4b = sh("(Get-Partition -DiskNumber %d -PartitionNumber 1).Size" % num4b)
print('after restore: letter', letter4, 'partition size', size4b)
assert letter4, 'no letter after restore'
ok4 = True
for rel in docs4.values():
    r = sh("Test-Path '%s:\\%s'" % (letter4, rel.replace('/', '\\')))
    print(rel, '->', r)
    ok4 = ok4 and r == 'True'
print('documents visible in Windows after restore:', ok4)
assert ok4, 'restored filesystem not fully visible in Windows'
sh("Dismount-DiskImage -ImagePath C:\\t3.vhd")
print('PHASE4 OK')

# PHASE 5: the actual file-input path - open a raw image FILE (never mounted), detect sector
# size, analyze, and recover the documents from it. This is the clone-first workflow.
shutil.copyfile('C:\\t3.vhd', 'C:\\t4.img')
sz5 = os.path.getsize('C:\\t4.img')
fh5 = open('C:\\t4.img', 'rb', buffering=0)
ss5 = pe.detect_image_ss(fh5, sz5)
print('detected sector size on image file:', ss5)
assert ss5 == 512, ss5
fh5.seek(0)
rd5 = pe.Reader(fh5, sz5, ss5)
logs5 = []
f5 = pe.analyze(rd5, ss5, sz5, logs5.append, lambda: False)
print('phase5 verdict:', f5['verdict'][1])
parts5 = [p for p in f5['parts'] if p.get('boot') and p['boot'][0] == 'NTFS']
assert parts5, 'no NTFS partition found in image file'
vol5 = pn.Volume(rd5, ss5, parts5[0]['start'])
shutil.rmtree('C:\\out5', ignore_errors=True)
st5 = pn.extract(vol5, 'C:\\out5', lambda s: None, lambda: False, lambda *a: None)
print('phase5 extract:', st5)
got5 = {}
for root_, _, files_ in os.walk('C:\\out5'):
    for n in files_:
        if n == '_sd-rescue-resume.jsonl':
            continue
        full = os.path.join(root_, n)
        rel = os.path.relpath(full, 'C:\\out5').replace(os.sep, '/')
        got5[hashlib.sha1(open(full, 'rb').read()).hexdigest()] = rel
match5 = [h for h in docs4 if h in got5]
print('phase5 documents recovered from image file:', len(match5), 'of', len(docs4))
assert len(match5) == len(docs4), 'image-file extract missing documents'
for h, rel in docs4.items():
    assert got5.get(h) == rel, (h, rel, got5.get(h))
fh5.close()
print('PHASE5 OK')

# GUI construct test
import tkinter as tk
root = tk.Tk(); app = sp.App(root); root.update(); print('App built, disks:', len(app.disks)); root.destroy()
print('WINTEST OK')
