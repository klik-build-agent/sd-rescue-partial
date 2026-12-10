"""Read-only NTFS reader: list and copy files out of a volume that has no partition table entry.
Only reads from the device; writes only into the destination folder."""
import os, re, shutil, time

MB = 1 << 20
INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def le(b, o, n, signed=False):
    return int.from_bytes(b[o:o + n], 'little', signed=signed)


class NtfsError(Exception):
    pass


class Volume:
    def __init__(self, rd, ss, start_lba, boot=None):
        self.rd, self.ss, self.base = rd, ss, start_lba * ss
        if boot is None:
            boot = rd.read(self.base, 512 if ss <= 512 else ss)
        if boot[3:11] != b'NTFS    ':
            raise NtfsError('אין NTFS בתחילת המחיצה')
        self.bps = le(boot, 11, 2)
        self.spc = boot[13]
        if self.bps not in (512, 1024, 2048, 4096) or self.spc == 0 or self.spc & (self.spc - 1):
            raise NtfsError('סקטור אתחול NTFS לא תקין')
        self.cluster = self.bps * self.spc
        self.total = le(boot, 40, 8)
        self.mft_lcn = le(boot, 48, 8)
        c = le(boot, 64, 1, True)
        self.rec_size = c * self.cluster if c > 0 else 1 << (-c)
        if self.rec_size not in (1024, 2048, 4096):
            raise NtfsError('גודל רשומת MFT לא תקין')

    def read(self, voff, n):
        return self.rd.read(self.base + voff, n)

    def fix(self, rec):
        if rec[:4] != b'FILE':
            return None
        uo, uc = le(rec, 4, 2), le(rec, 6, 2)
        rec = bytearray(rec)
        usa = bytes(rec[uo:uo + 2 * uc])
        for i in range(1, uc):
            e = i * 512 - 2
            if e + 2 > len(rec):
                break
            if rec[e:e + 2] != usa[:2]:
                return None
            rec[e:e + 2] = usa[2 * i:2 * i + 2]
        return bytes(rec)


def parse_runs(data):
    runs, pos, lcn = [], 0, 0
    while pos < len(data) and data[pos]:
        h = data[pos]
        ls, os_ = h & 15, h >> 4
        pos += 1
        length = int.from_bytes(data[pos:pos + ls], 'little')
        pos += ls
        if os_ == 0:
            runs.append((None, length))
        else:
            lcn += int.from_bytes(data[pos:pos + os_], 'little', signed=True)
            runs.append((lcn, length))
        pos += os_
    return runs


def parse_record(rec):
    """Returns dict or None."""
    flags = le(rec, 22, 2)
    out = {'inuse': bool(flags & 1), 'dir': bool(flags & 2), 'names': [], 'data': None, 'attrlist': False,
           'base': le(rec, 32, 8) & 0xFFFFFFFFFFFF}
    o = le(rec, 20, 2)
    while o + 8 <= len(rec):
        t = le(rec, o, 4)
        if t == 0xFFFFFFFF:
            break
        ln = le(rec, o + 4, 4)
        if ln < 16 or o + ln > len(rec):
            break
        nonres = rec[o + 8]
        nl = rec[o + 9]
        aflags = le(rec, o + 12, 2)
        if t == 0x30 and not nonres:
            co = o + le(rec, o + 20, 2)
            c = rec[co:co + le(rec, o + 16, 4)]
            if len(c) >= 66:
                ns = c[65]
                name = c[66:66 + c[64] * 2].decode('utf-16le', 'replace')
                out['names'].append((ns, le(c, 0, 8) & 0xFFFFFFFFFFFF, name))
        elif t == 0x20:
            out['attrlist'] = True
        elif t == 0x80 and nl == 0:
            if not nonres:
                co = o + le(rec, o + 20, 2)
                out['data'] = {'res': rec[co:co + le(rec, o + 16, 4)], 'flags': aflags}
            else:
                ro = o + le(rec, o + 32, 2)
                out['data'] = {'runs': parse_runs(rec[ro:o + ln]), 'size': le(rec, o + 48, 8),
                               'init': le(rec, o + 56, 8), 'flags': aflags}
        o += ln
    return out


def iter_stream(vol, runs, size, chunk=4 * MB):
    """Yield the bytes of a non-resident stream (sparse runs as zeros)."""
    left = size
    for lcn, count in runs:
        n = count * vol.cluster
        pos = 0
        while pos < n and left > 0:
            take = min(chunk, n - pos, left)
            if lcn is None:
                yield bytes(take)
            else:
                yield vol.read(lcn * vol.cluster + pos, take)
            pos += take
            left -= take
        if left <= 0:
            return
    if left > 0:
        yield bytes(left)


def read_mft(vol, log, stop):
    first = vol.read(vol.mft_lcn * vol.cluster, vol.rec_size)
    rec0 = vol.fix(first)
    if not rec0:
        raise NtfsError('רשומת $MFT לא נקראת (הטבלה הראשית של NTFS פגומה)')
    p = parse_record(rec0)
    d = p['data']
    if not d or 'runs' not in d:
        raise NtfsError('לא נמצא מידע על קובץ ה-MFT')
    records = {}
    idx = 0
    buf = b''
    for part in iter_stream(vol, d['runs'], d['size']):
        if stop():
            raise InterruptedError()
        buf += part
        while len(buf) >= vol.rec_size:
            raw, buf = buf[:vol.rec_size], buf[vol.rec_size:]
            rec = vol.fix(raw)
            if rec:
                try:
                    records[idx] = parse_record(rec)
                except Exception:
                    pass
            idx += 1
    log('נקראו %d רשומות MFT, מתוכן תקינות %d' % (idx, len(records)))
    return records


def build_paths(records):
    cache = {5: ''}

    def best(r):
        names = sorted(r['names'], key=lambda x: 0 if x[0] in (1, 3) else (1 if x[0] == 0 else 2))
        return names[0] if names else None

    def path(i, depth=0):
        if i in cache:
            return cache[i]
        r = records.get(i)
        if not r or depth > 64:
            return None
        b = best(r)
        if not b:
            return None
        parent = path(b[1], depth + 1)
        if parent is None:
            parent = '_אבודים'
        res = (parent + '\\' if parent else '') + INVALID.sub('_', b[2]).strip(' .') or '_'
        cache[i] = res
        return res
    return path


def list_files(vol, log, stop):
    records = read_mft(vol, log, stop)
    pathf = build_paths(records)
    files = []
    for i, r in records.items():
        if i < 24 or not r['inuse'] or r['dir'] or r['base']:
            continue
        p = pathf(i)
        if not p or not r['data']:
            continue
        files.append((i, p, r))
    return files, records


def extract(vol, dest, log, stop, progress, free_check=None, max_bad=200):
    """Copy every in-use file. Returns stats.
    Resume: a manifest (_sd-rescue-resume.jsonl) in dest records every completed file;
    only manifest-listed files with matching size are skipped, never name/size alone.
    Aborts early when read errors from the device exceed max_bad sectors."""
    files, _ = list_files(vol, log, stop)
    total = 0
    for _, _, r in files:
        d = r['data']
        total += len(d['res']) if 'res' in d else d['size']
    log('נמצאו %d קבצים, סך הכל %.2f GB' % (len(files), total / 1e9))
    if free_check and not free_check(total):
        raise NtfsError('אין מספיק מקום בתיקיית היעד: צריך %.1f GB' % (total / 1e9))
    st = {'files': len(files), 'copied': 0, 'bytes': 0, 'skipped': 0, 'failed': 0, 'total': total, 'stopped': False}
    done = 0
    t0 = time.time()
    import json
    os.makedirs(dest, exist_ok=True)
    man_path = os.path.join(dest, '_sd-rescue-resume.jsonl')
    manifest = {}
    if os.path.exists(man_path):
        try:
            with open(man_path, encoding='utf-8') as mf:
                for line in mf:
                    try:
                        e = json.loads(line)
                        manifest[e['p']] = e['n']
                    except Exception:
                        pass
        except Exception:
            pass
    man = open(man_path, 'a', encoding='utf-8')
    bad0 = len(vol.rd.bad)
    def too_many_bad():
        return len(vol.rd.bad) - bad0 >= max_bad
    for n, (i, p, r) in enumerate(files):
        if stop():
            st['stopped'] = True
            break
        d = r['data']
        if d['flags'] & 0xC001:       # compressed / encrypted / sparse-flag
            st['skipped'] += 1
            log('דולג (דחוס או מוצפן): %s' % p)
            continue
        size = len(d['res']) if 'res' in d else d['size']
        target = os.path.join(dest, *p.split('\\'))
        if os.name == 'nt':
            target = '\\\\?\\' + os.path.abspath(target)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if p in manifest and os.path.exists(target) and os.path.getsize(target) == manifest[p] == size:
                st.setdefault('existing', 0)
                st['existing'] += 1
                done += size
                continue
            if os.path.exists(target) and os.path.getsize(target) == size:
                st.setdefault('existing_unverified', 0)
                st['existing_unverified'] += 1
                log('קובץ באותו שם כבר קיים ביעד אבל לא מתועד כהעתקה מוצלחת, מעתיק לשם חדש: %s' % p)
            base, ext = os.path.splitext(target)
            k = 1
            while os.path.exists(target):
                k += 1
                target = '%s (%d)%s' % (base, k, ext)
            with open(target, 'wb') as out:
                if 'res' in d:
                    out.write(d['res'])
                    done += len(d['res'])
                else:
                    for part in iter_stream(vol, d['runs'], d['size']):
                        if stop():
                            st['stopped'] = True
                            break
                        out.write(part)
                        done += len(part)
                        progress(done / max(total, 1), st, time.time() - t0)
            if st['stopped']:
                os.replace(target, target + '.partial')
                break
            st['copied'] += 1
            st['bytes'] += (len(d['res']) if 'res' in d else d['size'])
            man.write(json.dumps({'p': p, 'n': size}, ensure_ascii=False) + '\n')
            man.flush()
            if st['copied'] % 20 == 0:
                os.fsync(man.fileno())
            if too_many_bad():
                log('יותר מדי שגיאות קריאה מההתקן (%d סקטורים). עוצר כדי לא להחמיר את מצב הדיסק. אפשר להמשיך שוב מאותה נקודה.' % max_bad)
                st['stopped'] = True
                st['error_stop'] = True
                break
        except Exception as e:
            st['failed'] += 1
            log('נכשל: %s (%s)' % (p, e))
        if n % 50 == 0:
            progress(done / max(total, 1), st, time.time() - t0)
    progress(done / max(total, 1), st, time.time() - t0)
    try:
        man.close()
    except Exception:
        pass
    st['bad'] = len(vol.rd.bad)
    return st
