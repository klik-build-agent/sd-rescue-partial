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

# GUI construct test
import tkinter as tk
root = tk.Tk(); app = sp.App(root); root.update(); print('App built, disks:', len(app.disks)); root.destroy()
print('WINTEST OK')
