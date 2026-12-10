"""Disk discovery that cannot be blocked by one stuck device.
Every probe runs in its own daemon thread with a timeout, using plain Win32 calls
(no PowerShell Get-Disk, which hangs when a damaged card is connected)."""
import ctypes, threading, struct, os
from ctypes import wintypes

BUS = {1: 'SCSI', 2: 'ATAPI', 3: 'ATA', 4: '1394', 5: 'SSA', 6: 'Fibre', 7: 'USB', 8: 'RAID', 9: 'iSCSI', 10: 'SAS',
       11: 'SATA', 12: 'SD', 13: 'MMC', 14: 'Virtual', 15: 'FileBackedVirtual', 16: 'Spaces', 17: 'NVMe'}


def _k32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.DeviceIoControl.restype = wintypes.BOOL
    k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def _ioctl(k, h, code, inbuf, outsize):
    out = ctypes.create_string_buffer(outsize)
    got = wintypes.DWORD(0)
    ib = ctypes.create_string_buffer(inbuf, len(inbuf)) if inbuf else None
    ok = k.DeviceIoControl(h, code, ib, len(inbuf) if inbuf else 0, out, outsize, ctypes.byref(got), None)
    return out.raw[:got.value] if ok else None


def _cstr(buf, off):
    if not off or off >= len(buf):
        return ''
    end = buf.find(b'\0', off)
    return buf[off:end if end != -1 else None].decode('ascii', 'replace').strip()


def _probe_one(number, res):
    k = _k32()
    path = '\\\\.\\PhysicalDrive%d' % number
    h = k.CreateFileW(path, 0x80000000, 3, None, 3, 0, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        err = ctypes.get_last_error()
        if err in (2, 3, 21):          # no such device (21 = not ready)
            res['state'] = 'none' if err != 21 else 'notready'
        else:
            res['state'] = 'noaccess'
            res['err'] = err
        return
    try:
        res['state'] = 'open'
        d = _ioctl(k, h, 0x2D1400, struct.pack('<IIB3x', 0, 0, 0), 1024)
        if d and len(d) >= 32:
            res['bus'] = struct.unpack_from('<I', d, 28)[0]
            res['removable'] = bool(d[10])
            res['vendor'], res['product'] = _cstr(d, struct.unpack_from('<I', d, 12)[0]), _cstr(d, struct.unpack_from('<I', d, 16)[0])
        a = _ioctl(k, h, 0x2D1400, struct.pack('<IIB3x', 6, 0, 0), 64)
        if a and len(a) >= 20:
            res['sector'] = struct.unpack_from('<I', a, 16)[0]
        ln = _ioctl(k, h, 475228, None, 8)
        if ln:
            res['size'] = struct.unpack('<Q', ln)[0]
    finally:
        k.CloseHandle(h)


def _letter_number(letter, res):
    k = _k32()
    h = k.CreateFileW('\\\\.\\%s:' % letter, 0, 3, None, 3, 0, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        return
    try:
        d = _ioctl(k, h, 0x2D1080, None, 12)
        if d and len(d) >= 12:
            res['num'] = struct.unpack_from('<I', d, 4)[0]
            res['devtype'] = struct.unpack_from('<I', d, 0)[0]
    finally:
        k.CloseHandle(h)


def list_disks_robust(max_n=24, timeout=8.0):
    """Returns the same dict shape SD-Rescue uses, plus State and Hung for stuck devices."""
    probes = {}
    threads = []
    for n in range(max_n):
        r = {}
        probes[n] = r
        t = threading.Thread(target=lambda n=n, r=r: _probe_one(n, r), daemon=True)
        t.start()
        threads.append(t)
    letters = {}
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    lthreads = []
    for i in range(26):
        if mask & (1 << i):
            c = chr(65 + i)
            r = {}
            letters[c] = r
            t = threading.Thread(target=lambda c=c, r=r: _letter_number(c, r), daemon=True)
            t.start()
            lthreads.append(t)
    import time
    end = time.time() + timeout
    for t in threads + lthreads:
        t.join(max(end - time.time(), 0.05))
    sysnum = None
    sysdrive = (os.environ.get('SystemDrive') or 'C:')[0].upper()
    if sysdrive in letters:
        sysnum = letters[sysdrive].get('num')
    per_disk_letters = {}
    for c, r in letters.items():
        if 'num' in r:
            per_disk_letters.setdefault(r['num'], []).append(c)
    out = []
    for n, r in probes.items():
        state = r.get('state')
        if state == 'none':
            continue
        hung = state is None            # the probe never came back: the device exists but is stuck
        bus = BUS.get(r.get('bus'), 'לא ידוע')
        name = ' '.join(x for x in (r.get('vendor', ''), r.get('product', '')) if x) or ('התקן %d' % n)
        if hung:
            name = 'התקן %d (לא מגיב)' % n
        out.append({'Number': n, 'Name': name, 'Size': int(r.get('size') or 0), 'Bus': bus,
                    'Sector': int(r.get('sector') or 512), 'IsSystem': n == sysnum, 'IsBoot': n == sysnum,
                    'Letters': ','.join(sorted(per_disk_letters.get(n, []))), 'State': state or 'hung', 'Hung': hung,
                    'Removable': bool(r.get('removable'))})
    return out


def _read_sector0(number, res):
    k = _k32()
    h = k.CreateFileW('\\\\.\\PhysicalDrive%d' % number, 0x80000000, 3, None, 3, 0, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        return
    try:
        buf = ctypes.create_string_buffer(512)
        got = wintypes.DWORD(0)
        ok = k.ReadFile(h, buf, 512, ctypes.byref(got), None) if hasattr(k, 'ReadFile') else 0
        if ok and got.value == 512:
            res['sig'] = '%08X' % struct.unpack_from('<I', buf.raw, 440)[0]
            res['mbr'] = buf.raw[510:512] == b'\x55\xaa'
    finally:
        k.CloseHandle(h)


def list_signatures(max_n=24, timeout=8.0):
    """Disk signatures (MBR offset 440) for every present disk; hung reads are skipped."""
    probes, threads = {}, []
    for n in range(max_n):
        r = {}
        probes[n] = r
        t = threading.Thread(target=lambda n=n, r=r: _read_sector0(n, r), daemon=True)
        t.start()
        threads.append(t)
    import time
    end = time.time() + timeout
    for t in threads:
        t.join(max(end - time.time(), 0.05))
    return {n: r['sig'] for n, r in probes.items() if r.get('sig') and r.get('mbr')}


def letter_boot(letter, timeout=6.0):
    """Read the first 512 bytes of a mounted volume letter, with a timeout. Returns bytes or None."""
    box = []

    def w():
        try:
            h = os.open('\\\\.\\%s:' % letter, os.O_RDONLY | os.O_BINARY)
            try:
                box.append(os.read(h, 512))
            finally:
                os.close(h)
        except Exception:
            box.append(None)
    t = threading.Thread(target=w, daemon=True)
    t.start()
    t.join(timeout)
    return box[0] if box else None


def nodrives_policy():
    """Letters hidden from Explorer by the NoDrives / NoViewOnDrive policy. Returns a set of letters."""
    out = set()
    try:
        import winreg
        for val in ('NoDrives', 'NoViewOnDrive'):
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                     r'Software\\Microsoft\\Windows\\CurrentVersion\\Policies\\Explorer')
                mask, _ = winreg.QueryValueEx(key, val)
                winreg.CloseKey(key)
                for i in range(26):
                    if mask & (1 << i):
                        out.add(chr(65 + i))
            except OSError:
                pass
    except Exception:
        pass
    return out
