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
# GUI construct test
import tkinter as tk
root = tk.Tk(); app = sp.App(root); root.update(); print('App built, disks:', len(app.disks)); root.destroy()
print('WINTEST OK')
