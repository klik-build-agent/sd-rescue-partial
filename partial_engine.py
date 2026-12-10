"""Read-only engine for a disk that Windows shows only partially.
Nothing here ever writes to the device. Works on any object with
seek(sector-aligned offset) / read(n) (the raw disk of SD-Rescue, or a plain file in tests)."""
import os, struct, time

MB = 1 << 20
FS_NAMES = {'NTFS': 'NTFS', 'EXFAT': 'exFAT', 'FAT32': 'FAT32', 'FAT16': 'FAT16', 'FAT12': 'FAT12'}
MP4_BOXES = {b'ftyp', b'moov', b'mdat', b'free', b'skip', b'wide', b'uuid', b'pnot', b'junk', b'udta', b'meta', b'moof', b'mfra', b'sidx', b'styp'}


class Stopped(Exception):
    pass


class Hung(BaseException):
    """The device stopped answering. BaseException so no 'except Exception' swallows it."""


class Reader:
    """Aligned, error-tolerant reader. Bad sectors come back as zeros and are counted."""

    def __init__(self, fh, length, ss, timeout=None):
        self.fh, self.length, self.ss, self.timeout = fh, length, ss, timeout
        self.bad = []          # sector numbers that failed
        self.last_error = ''

    def _raw(self, off, n):
        if not self.timeout:
            self.fh.seek(off)
            return self.fh.read(n)
        import threading
        box = []

        def work():
            try:
                self.fh.seek(off)
                box.append(('ok', self.fh.read(n)))
            except Exception as e:
                box.append(('err', e))
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(self.timeout)
        if t.is_alive():
            raise Hung('read at %d did not return in %ds' % (off, self.timeout))
        if box[0][0] == 'err':
            raise box[0][1]
        return box[0][1]

    def read(self, off, n):
        """Read n bytes at any offset; returns bytes (shorter at end of device)."""
        ss = self.ss
        start = off - off % ss
        end = min(self.length - self.length % ss, ((off + n + ss - 1) // ss) * ss)
        if end <= start:
            return b''
        data = self._read_aligned(start, end - start)
        return data[off - start: off - start + n]

    def _read_aligned(self, start, size):
        try:
            data = self._raw(start, size)
            if data is not None and len(data) == size:
                return data
            if data and len(data) < size:
                # short read: treat the rest as unreadable
                return data + self._sectorwise(start + len(data), size - len(data))
        except Exception as e:
            self.last_error = str(e)
        if size <= self.ss:
            self._mark_bad(start)
            return bytes(size)
        if size > 64 * 1024:
            half = (size // self.ss // 2) * self.ss
            return self._read_aligned(start, half) + self._read_aligned(start + half, size - half)
        return self._sectorwise(start, size)

    def _sectorwise(self, start, size):
        out = []
        for o in range(start, start + size, self.ss):
            try:
                d = self._raw(o, self.ss)
                if d is None or len(d) != self.ss:
                    raise OSError('short read')
                out.append(d)
            except Exception as e:
                self.last_error = str(e)
                self._mark_bad(o)
                out.append(bytes(self.ss))
        return b''.join(out)

    def _mark_bad(self, off):
        s = off // self.ss
        if len(self.bad) < 100000:
            self.bad.append(s)


def le(b, o, n):
    return int.from_bytes(b[o:o + n], 'little')


def identify_boot(sec, ss):
    """Return (fsname, volume_sectors or None) if sec looks like a filesystem boot sector, else None."""
    if len(sec) < 512:
        return None
    if sec[510:512] != b'\x55\xaa' and sec[3:11] not in (b'NTFS    ', b'EXFAT   '):
        return None
    oem = sec[3:11]
    if oem == b'NTFS    ':
        if le(sec, 11, 2) not in (512, 1024, 2048, 4096) or sec[13] == 0 or sec[13] & (sec[13] - 1):
            return None
        return ('NTFS', le(sec, 40, 8) + 1)
    if oem == b'EXFAT   ':
        return ('exFAT', le(sec, 72, 8))
    if sec[82:90] == b'FAT32   ':
        total = le(sec, 19, 2) or le(sec, 32, 4)
        return ('FAT32', total)
    if sec[54:59] == b'FAT16' or sec[54:59] == b'FAT12':
        total = le(sec, 19, 2) or le(sec, 32, 4)
        return (FS_NAMES.get(sec[54:59].decode('ascii', 'replace'), 'FAT'), total)
    return None


def parse_partitions(rd, ss, disk_sectors):
    """Returns (style, [ {start, sectors, kind} ], notes)."""
    notes = []
    s0 = rd.read(0, ss)
    s1 = rd.read(ss, ss)
    parts = []
    if s1[:8] == b'EFI PART':
        ent_lba = le(s1, 72, 8)
        n = min(le(s1, 80, 4), 256)
        esz = le(s1, 84, 4) or 128
        raw = rd.read(ent_lba * ss, n * esz)
        for i in range(n):
            e = raw[i * esz:(i + 1) * esz]
            if len(e) < 48 or e[:16] == bytes(16):
                continue
            first, last = le(e, 32, 8), le(e, 40, 8)
            parts.append({'start': first, 'sectors': last - first + 1, 'kind': 'GPT'})
        return 'GPT', parts, notes
    if s0[510:512] != b'\x55\xaa':
        if s0.count(0) == len(s0):
            notes.append('sector0_zero')
        else:
            notes.append('no_mbr_sig')
        return None, parts, notes
    if identify_boot(s0, ss):
        return 'SUPERFLOPPY', [{'start': 0, 'sectors': disk_sectors, 'kind': 'whole'}], notes
    for i in range(4):
        e = s0[446 + 16 * i: 462 + 16 * i]
        t, start, cnt = e[4], le(e, 8, 4), le(e, 12, 4)
        if t == 0 or cnt == 0:
            continue
        if t == 0xEE:
            notes.append('protective_mbr_no_gpt')
            continue
        parts.append({'start': start, 'sectors': cnt, 'kind': 'MBR 0x%02X' % t,
                      'type': t, 'slot': i, 'active': bool(e[0] & 0x80)})
    return 'MBR', parts, notes


def hunt_boot_sectors(rd, ss, limit_bytes, stop, progress=None):
    """Look for filesystem boot sectors anywhere in the first limit_bytes (sector aligned)."""
    found = []
    chunk = 4 * MB
    pos = 0
    while pos < limit_bytes:
        if stop():
            raise Stopped()
        data = rd.read(pos, min(chunk, limit_bytes - pos))
        if not data:
            break
        for sig, off in ((b'NTFS    ', 3), (b'EXFAT   ', 3), (b'FAT32   ', 82)):
            i = data.find(sig)
            while i != -1:
                s = i - off
                if s >= 0 and s % ss == 0 and s + ss <= len(data):
                    ident = identify_boot(data[s:s + ss], ss)
                    if ident:
                        found.append({'lba': (pos + s) // ss, 'fs': ident[0], 'sectors': ident[1]})
                i = data.find(sig, i + 1)
        pos += chunk
        if progress:
            progress(min(pos, limit_bytes) / limit_bytes)
    # dedupe
    seen, out = set(), []
    for f in found:
        if f['lba'] not in seen:
            seen.add(f['lba'])
            out.append(f)
    return out


def sample_surface(rd, ss, length, stop, progress=None, points=48, size=MB):
    """Read small samples spread over the device. Returns dict."""
    res = {'ok': 0, 'bad': 0, 'secs': 0.0, 'bytes': 0, 'last_sector_ok': None}
    usable = length - length % ss
    if usable <= 0:
        return res
    offs = {0, max(usable - size, 0)}
    for i in range(points):
        offs.add(((usable - size) * i // max(points - 1, 1)) // ss * ss if usable > size else 0)
    for k, o in enumerate(sorted(offs)):
        if stop():
            raise Stopped()
        before = len(rd.bad)
        t = time.time()
        d = rd.read(o, min(size, usable - o))
        res['secs'] += time.time() - t
        res['bytes'] += len(d)
        if len(rd.bad) > before:
            res['bad'] += 1
        else:
            res['ok'] += 1
        if progress:
            progress((k + 1) / len(offs))
    before = len(rd.bad)
    rd.read(usable - ss, ss)
    res['last_sector_ok'] = len(rd.bad) == before
    return res


MBR_TYPE_NAMES = {0x07: 'NTFS/exFAT', 0x0B: 'FAT32', 0x0C: 'FAT32', 0x0E: 'FAT16', 0x06: 'FAT16',
                  0x17: 'NTFS מוסתרת', 0x1B: 'FAT32 מוסתרת', 0x1C: 'FAT32 מוסתרת', 0x1E: 'FAT16 מוסתרת',
                  0x27: 'מחיצת שחזור של Windows', 0x12: 'מחיצת שחזור', 0xEE: 'GPT מגן', 0xEF: 'EFI',
                  0x82: 'Linux swap', 0x83: 'Linux', 0x05: 'מורחבת', 0x0F: 'מורחבת'}
HIDDEN_TYPES = {0x17, 0x1B, 0x1C, 0x1E, 0x27, 0x12}


def analyze(rd, ss, length, log, stop, progress=None):
    """Full read-only analysis. Returns dict with findings and a verdict (level, title, detail)."""
    disk_sectors = length // ss
    f = {'length': length, 'ss': ss}
    style, parts, notes = parse_partitions(rd, ss, disk_sectors)
    f['style'], f['parts'], f['notes'] = style, parts, notes
    log('טבלת מחיצות: %s, %d מחיצות, הערות: %s' % (style, len(parts), notes))
    if style == 'MBR':
        s0 = rd.read(0, ss)
        f['disk_signature'] = '%08X' % le(s0, 440, 4)
        log('חתימת הדיסק (Disk Signature): %s' % f['disk_signature'])
    for p in parts:
        sec = rd.read(p['start'] * ss, ss)
        ident = identify_boot(sec, ss)
        p['boot'] = ident
        end = p['start'] + p['sectors']
        p['beyond_disk'] = end > disk_sectors + 8
        p['zero'] = sec.count(0) == len(sec)
        extra_kind = ''
        if 'type' in p:
            tname = MBR_TYPE_NAMES.get(p['type'], 'לא מוכר')
            extra_kind = ', סוג 0x%02X (%s)%s%s' % (p['type'], tname,
                                                    ', פעילה' if p.get('active') else '',
                                                    ', מוסתרת - Windows לא נותן לה אות כונן' if p['type'] in HIDDEN_TYPES else '')
        log('מחיצה @%d (%s): גודל %.2f GB, מערכת קבצים בסקטור הראשון: %s%s%s%s' % (
            p['start'], p['kind'], p['sectors'] * ss / 1e9, ident[0] if ident else 'לא מזוהה', extra_kind,
            ', ריק (אפסים)' if p['zero'] else '', ', חורגת מגודל ההתקן' if p['beyond_disk'] else ''))
        if ident and ident[1] and ident[1] > p['sectors'] + 16 and ident[1] * ss <= length + ss * 16:
            p['fs_larger'] = ident[1]
            log('  שים לב: מערכת הקבצים מצהירה על %.2f GB אבל רשומת המחיצה מוגבלת ל-%.2f GB. המחיצה קטנה מהמערכת.' % (
                ident[1] * ss / 1e9, p['sectors'] * ss / 1e9))
        if ident and ident[1] and ident[1] * ss > length + ss * 16:
            p['fs_bigger_than_disk'] = True
            log('  המערכת קבצים מצהירה על %.2f GB, יותר ממה שההתקן מדווח' % (ident[1] * ss / 1e9))
    covered = sum(p['sectors'] for p in parts if not p.get('beyond_disk')) * ss
    f['covered'] = covered
    f['gap'] = max(length - covered, 0)
    log('הטבלה מכסה %.2f GB מתוך %.2f GB. לא מוקצה: %.2f GB' % (covered / 1e9, length / 1e9, f['gap'] / 1e9))
    if progress:
        progress(0.02)
    f['hunt'] = hunt_boot_sectors(rd, ss, min(length, 256 * MB), stop,
                                  (lambda x: progress(0.02 + 0.28 * x)) if progress else None)
    table_starts = {p['start'] for p in parts}
    f['hidden'] = [h for h in f['hunt'] if h['lba'] not in table_starts and h['lba'] != 0]
    f['lost'] = []
    explained = sum((p.get('fs_larger') or p['sectors']) - p['sectors'] for p in parts) * ss
    f['deep_scan_offered'] = False
    if f['gap'] > max(1 << 30, length // 50) and f['gap'] - explained < max(1 << 30, length // 50):
        log('המקום הלא מוקצה מוסבר במלואו על ידי מחיצה שקטנה ממערכת הקבצים שלה. מדלג על סריקת מחיצה אבודה.')
    elif f['gap'] > max(1 << 30, length // 50) or f['hidden']:
        log('יש מקום לא מוקצה גדול או מערכת קבצים מחוץ לטבלה. סריקה מהירה ליד המחיצות הקיימות ובסוף הדיסק...')
        f['lost'] = scan_lost(rd, ss, length, parts, stop, log,
                              (lambda x: progress(0.3 + 0.5 * x)) if progress else None, full=False)
        f['deep_scan_offered'] = True
        if not f['lost']:
            log('הסריקה המהירה לא מצאה מחיצה אבודה. יש כפתור נפרד לסריקה מלאה של כל הכונן (איטית, קריאה בלבד).')
    for h in f['hunt']:
        log('נמצא סקטור אתחול %s ב-LBA %d (%.2f GB)%s' % (
            h['fs'], h['lba'], (h['sectors'] or 0) * ss / 1e9,
            '' if h['lba'] in table_starts or h['lba'] == 0 else '  <- לא מופיע בטבלת המחיצות'))
    f['surface'] = sample_surface(rd, ss, length, stop,
                                  (lambda x: progress(0.8 + 0.2 * x)) if progress else None)
    sf = f['surface']
    mbps = (sf['bytes'] / MB) / sf['secs'] if sf['secs'] > 0.05 else 0
    log('בדיקת קריאה: %d נקודות תקינות, %d עם שגיאה, מהירות ממוצעת %.1f MB/s, סקטור אחרון %s' % (
        sf['ok'], sf['bad'], mbps, 'נקרא' if sf['last_sector_ok'] else 'לא נקרא'))
    f['verdict'] = verdict(f, ss, length)
    return f


def verdict(f, ss, length):
    sf = f['surface']
    parts = f['parts']
    if sf['bad'] and sf['ok'] <= sf['bad']:
        return ('stop', 'ההתקן עצמו לא נקרא כמו שצריך',
                'חלק גדול מנקודות הבדיקה נכשלו בקריאה. זה נראה כמו כרטיס או כונן פגום פיזית, ותיקון תוכנה לא יעזור. אל תכתוב עליו. אפשר לנסות להציל קבצים (חיפוש קבצים) ולהפסיק אם יש הרבה שגיאות.')
    big_gap = f.get('gap', 0) > max(1 << 30, length // 50)
    larger = [p for p in parts if p.get('fs_larger')]
    if larger:
        p0 = max(larger, key=lambda p: p['fs_larger'])
        return ('warn', 'המחיצה קטנה ממערכת הקבצים: ה-%s מצהירה על %.1f GB אבל הרשומה מגבילה ל-%.1f GB' % (
                    p0['boot'][0], p0['fs_larger'] * ss / 1e9, p0['sectors'] * ss / 1e9),
                'זו כנראה הסיבה שהכונן מופיע חלקית: רשומת המחיצה קוצצה, אבל מערכת הקבצים עצמה שלמה וגדולה יותר. אפשר להעתיק ממנה קבצים בקריאה בלבד כבר עכשיו עם הכפתור העתקת הקבצים. תיקון הרשומה עצמה אפשרי, אבל נשאיר אותו לשלב מאוחר יותר ובאישור נפרד.')
    hidden = [p for p in parts if p.get('type') in HIDDEN_TYPES and p.get('boot')]
    if hidden:
        p0 = hidden[0]
        return ('warn', 'המחיצה מסוג מוסתר (0x%02X) ולכן Windows לא מציג אותה' % p0['type'],
                'מערכת הקבצים תקינה, אבל סוג המחיצה מסומן כמוסתר או כמחיצת שחזור, ו-Windows לא נותן אות כונן לסוג כזה. הקבצים עצמם נגישים: אפשר להעתיק אותם בקריאה בלבד עם כפתור העתקת הקבצים. שינוי הסוג אפשרי אחר כך, באישור נפרד.')
    if parts and not any(p.get('boot') or p.get('zero') for p in parts):
        return ('warn', 'אין מערכת קבצים מזוהה באף מחיצה',
                'המחיצות בטבלה לא מתחילות בסקטור אתחול מוכר. ייתכן שההתחלה נפגעה. אפשר להציל תמונות וסרטונים בסריקה מלאה, וזה לא כותב כלום.')
    if f.get('lost'):
        h = max(f['lost'], key=lambda x: x['sectors'] or 0)
        return ('warn', 'נמצאה מחיצה אבודה: %s בגודל %.1f GB' % (h['fs'], (h['sectors'] or 0) * ss / 1e9),
                'הטבלה מכסה רק %.1f GB מתוך %.1f GB, והשאר לא מוקצה. זו כנראה הסיבה שהכונן מופיע חלקית. הנתונים נראים קיימים. אפשר להעתיק קבצים ממנה בקריאה בלבד (עם שמות ותיקיות), ורק אחר כך, בנפרד ובאישור שלך, לשחזר את רשומת המחיצה.' % (f['covered'] / 1e9, length / 1e9))
    if big_gap:
        return ('warn', 'רק %.1f GB מתוך %.1f GB מוקצים בטבלת המחיצות' % (f['covered'] / 1e9, length / 1e9),
                'רוב הכונן לא מוקצה, ולכן Windows לא מציג אותו כמו שצריך. הסריקה המהירה לא מצאה מחיצה אבודה. אפשר להריץ סריקה מלאה של כל הכונן בכפתור הייעודי (איטי, קריאה בלבד), או להציל תמונות וסרטונים בסריקת קבצים מלאה.')
    good = [p for p in parts if p.get('boot') and not p.get('beyond_disk') and not p.get('fs_bigger_than_disk')]
    if good:
        return ('info', 'טבלת המחיצות ומערכת הקבצים נראות תקינות',
                'אם Windows עדיין מציג אותו חלקית, ייתכן שזה עניין של חיבור או הרשאות ולא של הכונן. נסה כבל או יציאה אחרת. אפשר גם להציל קבצים בלי קשר למצב הכונן.')
    if f['hidden'] and (not parts or all(not p.get('boot') for p in parts)):
        h = f['hidden'][0]
        return ('warn', 'נמצאה מערכת קבצים %s שלא מופיעה בטבלת המחיצות' % h['fs'],
                'סימן שהטבלה נפגעה אבל הנתונים עצמם נראים קיימים. שחזור הטבלה דורש כתיבה לכונן, ולכן לא נעשה כאן. אפשר כבר עכשיו להציל תמונות וסרטונים לתיקייה במחשב, ואחר כך נחליט על תיקון.')
    if any(p.get('fs_bigger_than_disk') or p.get('beyond_disk') for p in parts):
        return ('warn', 'הכונן מדווח על גודל קטן ממה שהוגדר בו',
                'המחיצה או מערכת הקבצים מצהירה על גודל גדול מהגודל ש-Windows רואה. זה קורה בכרטיסים פגומים או מזויפים. עדיף להציל קבצים עכשיו ולא לכתוב עליו.')
    if parts and all(p.get('zero') for p in parts):
        return ('warn', 'המחיצה קיימת אבל ריקה בהתחלה',
                'סקטור האתחול נמחק. בדוק עם "תקן" בחלון הראשי אם יש גיבוי של סקטור האתחול. אפשר גם להציל קבצים כאן.')
    if f['style'] is None:
        return ('warn', 'אין טבלת מחיצות מזוהה',
                'ההתחלה של הכונן ריקה או לא מוכרת, ולא נמצאה מערכת קבצים בתחילתו. אפשר להציל תמונות וסרטונים לתיקייה במחשב.')
    return ('warn', 'מערכת הקבצים לא מזוהה',
            'לא נמצא סקטור אתחול תקין. אפשר להציל תמונות וסרטונים לתיקייה במחשב, ובמקביל ניתן לנסות "אבחן" בחלון הראשי.')


# ---------------- carving (read-only on the device, writes only to the chosen folder) -------------

def jpeg_length(rd, off, maxlen=40 * MB):
    """Walk JPEG segments from off; returns total length or None if it does not parse."""
    pos = off + 2
    buf = rd.read(off, 64 * 1024)
    base = off

    def need(p, n):
        nonlocal buf, base
        if p < base or p + n > base + len(buf):
            base = p
            buf = rd.read(p, max(n, 256 * 1024))
        return buf[p - base:p - base + n]
    while pos - off < maxlen:
        h = need(pos, 4)
        if len(h) < 2 or h[0] != 0xFF:
            return None
        m = h[1]
        if m == 0xD9:
            return pos + 2 - off
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0x01:
            pos += 2
            continue
        if len(h) < 4:
            return None
        seglen = int.from_bytes(h[2:4], 'big')
        if seglen < 2:
            return None
        pos += 2 + seglen
        if m == 0xDA:      # entropy-coded data follows
            while pos - off < maxlen:
                chunk = need(pos, 256 * 1024)
                if not chunk:
                    return None
                i = 0
                while True:
                    i = chunk.find(b'\xff', i)
                    if i == -1 or i + 1 >= len(chunk):
                        break
                    nb = chunk[i + 1]
                    if nb == 0 or 0xD0 <= nb <= 0xD7 or nb == 0xFF:
                        i += 1 if nb == 0xFF else 2
                        continue
                    break
                if i == -1 or i + 1 >= len(chunk):
                    pos += max(len(chunk) - 1, 1)
                    if len(chunk) < 2:
                        return None
                    continue
                pos += i
                break
    return None


def mp4_length(rd, off, length, maxlen=16 * 1024 * MB):
    """off points at the start of the ftyp box. Walk top-level boxes."""
    pos = off
    first = True
    saw_moov = saw_mdat = False
    while pos - off < maxlen and pos + 8 <= length:
        h = rd.read(pos, 16)
        if len(h) < 8:
            break
        size = int.from_bytes(h[:4], 'big')
        typ = h[4:8]
        if typ not in MP4_BOXES:
            break
        if first and typ != b'ftyp':
            return None
        if size == 1:
            if len(h) < 16:
                break
            size = int.from_bytes(h[8:16], 'big')
        elif size == 0:
            break
        if size < 8 or pos + size > length:
            break
        first = False
        saw_moov |= typ == b'moov'
        saw_mdat |= typ == b'mdat'
        pos += size
    total = pos - off
    if total < 1024 or not (saw_moov and saw_mdat):
        return None
    return total


def copy_out(rd, off, n, path, stop):
    with open(path, 'wb') as out:
        done = 0
        while done < n:
            if stop():
                break
            d = rd.read(off + done, min(8 * MB, n - done))
            if not d:
                break
            out.write(d)
            done += len(d)
    return done


def carve(rd, ss, length, dest, log, stop, progress, free_check, min_jpeg=30 * 1024, max_files=200000):
    """Scan the whole device read-only, save JPEG / MP4 / MOV files into dest."""
    os.makedirs(dest, exist_ok=True)
    stats = {'jpg': 0, 'mp4': 0, 'bytes': 0, 'skipped_small': 0, 'stopped': False}
    chunk = 8 * MB
    pos = 0
    resume = 0
    t0 = time.time()
    usable = length - length % ss
    while pos < usable:
        if stop():
            stats['stopped'] = True
            break
        data = rd.read(pos, chunk)
        if not data:
            break
        cands = []
        i = data.find(b'\xff\xd8\xff')
        while i != -1:
            cands.append((pos + i, 'jpg'))
            i = data.find(b'\xff\xd8\xff', i + 1)
        i = data.find(b'ftyp', 4)
        while i != -1:
            cands.append((pos + i - 4, 'mp4'))
            i = data.find(b'ftyp', i + 1)
        for a, kind in sorted(cands):
            if a < resume:
                continue
            if stop():
                stats['stopped'] = True
                break
            if kind == 'jpg':
                n = jpeg_length(rd, a)
                if not n:
                    continue
                if n < min_jpeg:
                    stats['skipped_small'] += 1
                    resume = a + n
                    continue
                ext = 'jpg'
            else:
                n = mp4_length(rd, a, usable)
                if not n:
                    continue
                brand = rd.read(a + 8, 4)
                ext = 'mov' if brand == b'qt  ' else 'mp4'
            if not free_check(n):
                log('נעצר: נגמר המקום בתיקיית היעד')
                stats['stopped'] = True
                stats['nospace'] = True
                break
            stats[('jpg' if kind == 'jpg' else 'mp4')] += 1
            idx = stats['jpg'] + stats['mp4']
            name = '%s_%06d.%s' % ('תמונה' if kind == 'jpg' else 'וידאו', idx, ext)
            wrote = copy_out(rd, a, n, os.path.join(dest, name), stop)
            stats['bytes'] += wrote
            resume = a + n
            log('נשמר %s  (LBA %d, %.1f MB)' % (name, a // ss, n / MB))
            if idx >= max_files:
                stats['stopped'] = True
                break
        if stats['stopped']:
            break
        nxt = pos + chunk - 16
        if resume > nxt:
            nxt = resume
        pos = nxt - nxt % ss
        if progress:
            el = time.time() - t0
            progress(min(pos / usable, 1), stats, el)
    if progress:
        progress(min(pos / usable, 1), stats, time.time() - t0)
    return stats


def find_readable_end(rd, ss, stop, log, max_bytes=4 << 40):
    """When the size is unknown: find roughly where reads stop working (doubling, then bisect)."""
    def ok(off):
        try:
            d = rd._raw(off - off % ss, ss)
            return bool(d) and len(d) == ss
        except Hung:
            raise
        except Exception:
            return False
    if not ok(0):
        return 0
    lo, hi = 0, 1 << 30
    while hi < max_bytes:
        if stop():
            raise Stopped()
        if ok(hi):
            lo, hi = hi, hi * 2
        else:
            break
    else:
        return max_bytes
    while hi - lo > 64 * MB:
        if stop():
            raise Stopped()
        mid = (lo + hi) // 2
        mid -= mid % ss
        if ok(mid):
            lo = mid
        else:
            hi = mid
    log('הגודל לא ידוע להתקן. הקריאה עובדת עד בערך %.2f GB' % (lo / 1e9))
    return lo - lo % ss


def part_end_lba(p):
    return p['start'] + p['sectors']


def scan_lost(rd, ss, length, parts, stop, log, progress=None, full=True):
    """Find filesystems that are not in the partition table.
    1) right after each known partition (every sector, up to 256MB)
    2) NTFS backup boot sector near the end of the device (gives the exact start)
    3) every 1MB boundary over the whole device (one sector read each; only when full=True)
    4) classic 63-sector offsets in the first 2GB."""
    found = {}
    known = [(p['start'], part_end_lba(p)) for p in parts]

    def inside(lba):
        return any(a <= lba < b for a, b in known)

    def add(lba, fs, sectors, how):
        if lba in found or inside(lba):
            return
        found[lba] = {'lba': lba, 'fs': fs, 'sectors': sectors, 'how': how}
        log('נמצאה מחיצה אבודה: %s, התחלה LBA %d (%.2f GB מההתחלה), גודל %.2f GB [%s]' % (
            fs, lba, lba * ss / 1e9, (sectors or 0) * ss / 1e9, how))

    usable = length - length % ss
    total_sectors = usable // ss
    # 1) neighbourhood of known partitions
    for a, b in known:
        if stop():
            raise Stopped()
        start = b * ss
        end = min(usable, start + 256 * MB)
        pos = start
        while pos < end:
            if stop():
                raise Stopped()
            data = rd.read(pos, min(4 * MB, end - pos))
            if not data:
                break
            for sig, off in ((b'NTFS    ', 3), (b'EXFAT   ', 3), (b'FAT32   ', 82)):
                i = data.find(sig)
                while i != -1:
                    sidx = i - off
                    if sidx >= 0 and sidx % ss == 0 and sidx + ss <= len(data):
                        ident = identify_boot(data[sidx:sidx + ss], ss)
                        if ident:
                            add((pos + sidx) // ss, ident[0], ident[1], 'אחרי המחיצה הקיימת')
                    i = data.find(sig, i + 1)
            pos += 4 * MB
    if progress:
        progress(0.05)
    # 2) NTFS backup boot sector near the end
    tail = min(usable, 4 * MB)
    data = rd.read(usable - tail, tail)
    i = data.find(b'NTFS    ')
    while i != -1:
        sidx = i - 3
        if sidx >= 0 and sidx % ss == 0 and sidx + ss <= len(data):
            ident = identify_boot(data[sidx:sidx + ss], ss)
            if ident and ident[0] == 'NTFS':
                lba_b = (usable - tail + sidx) // ss
                start = lba_b - (ident[1] - 1)
                if start >= 0:
                    prim = identify_boot(rd.read(start * ss, ss), ss)
                    if inside(lba_b) and inside(start):
                        i = data.find(b'NTFS    ', i + 1)
                        continue
                    match = next((pp for pp in parts if abs(pp['start'] - start) < 2048), None)
                    if match is not None and ident[1] > match['sectors'] + 16:
                        # the table entry limits less than the filesystem declares: the entry is the
                        # broken thing, so offer the backup's parameters even when the primary boot
                        # is intact and full-size (shrunk-entry case, like the phase-4 test disk)
                        boot_bytes = rd.read(lba_b * ss, ss)
                        found[lba_b] = {'lba': start, 'fs': 'NTFS', 'sectors': ident[1],
                                        'how': 'עותק גיבוי בסוף הדיסק, גדול מהמחיצה הקיימת',
                                        'boot': boot_bytes, 'from_backup': True}
                        log('נמצא בסוף הדיסק עותק גיבוי של סקטור אתחול NTFS שמצהיר על %.1f GB מהתחלה %.2f GB. המחיצה המקורית כיסתה כמעט את כל הדיסק, וההתחלה שלה היא כנראה אותה התחלה של המחיצה הקטנה. אפשר לנסות לקרוא את טבלת הקבצים המקורית לפי הפרמטרים של הגיבוי.' % (
                            ident[1] * ss / 1e9, start * ss / 1e9))
                        i = data.find(b'NTFS    ', i + 1)
                        continue
                    add(start, 'NTFS', ident[1], 'עותק גיבוי בסוף הדיסק' + (' + התחלה תקינה' if prim else ' (ההתחלה פגומה)'))
        i = data.find(b'NTFS    ', i + 1)
    if progress:
        progress(0.08)
    # 3) every 1MB boundary
    if not full:
        if progress:
            progress(1.0)
        return sorted(found.values(), key=lambda x: x['lba'])
    step = max((MB // ss), 1)
    n_steps = total_sectors // step
    t0 = time.time()
    for k in range(1, n_steps):
        if stop():
            raise Stopped()
        lba = k * step
        if inside(lba) or lba in found:
            continue
        sec = rd.read(lba * ss, ss)
        ident = identify_boot(sec, ss)
        if ident:
            add(lba, ident[0], ident[1], 'סריקה לפי גבולות 1MB')
        if progress and k % 2000 == 0:
            progress(0.08 + 0.9 * k / n_steps)
    # 4) legacy 63-sector alignment
    for k in range(0, min(total_sectors, (2 << 30) // ss) // 2048 + 1):
        lba = k * 2048 + 63
        if lba >= total_sectors or inside(lba):
            continue
        if stop():
            raise Stopped()
        ident = identify_boot(rd.read(lba * ss, ss), ss)
        if ident:
            add(lba, ident[0], ident[1], 'היסט 63 סקטורים')
    if progress:
        progress(1.0)
    return sorted(found.values(), key=lambda x: x['lba'])


def detect_image_ss(fh, length):
    """Guess the sector size of a raw disk image: 512, then 4096. A candidate wins when the
    MBR it yields points at a readable filesystem boot sector. Defaults to 512."""
    for ss in (512, 4096):
        try:
            rd = Reader(fh, length, ss)
            s0 = rd.read(0, ss)
            if s0[510:512] != b'\x55\xaa':
                continue
            for i in range(4):
                e = s0[446 + 16 * i:462 + 16 * i]
                if e[4] and le(e, 8, 4) and le(e, 12, 4):
                    ident = identify_boot(rd.read(le(e, 8, 4) * ss, ss), ss)
                    if ident:
                        return ss
        except Exception:
            continue
    return 512


def mbr_extend_entry(sec0, slot, new_sectors):
    """Return new sector 0 with the length of entry slot changed to new_sectors. Only the length field changes."""
    if sec0[510:512] != b'\x55\xaa':
        raise ValueError('סקטור 0 הוא לא MBR תקין')
    e = sec0[446 + 16 * slot: 462 + 16 * slot]
    if e[4] == 0 or le(e, 8, 4) == 0 or le(e, 12, 4) == 0:
        raise ValueError('אין רשומה במקום הזה בטבלה')
    if new_sectors >= 2 ** 32:
        raise ValueError('המחיצה גדולה מדי לטבלת MBR')
    new = bytearray(sec0)
    struct.pack_into('<I', new, 446 + 16 * slot + 12, new_sectors)
    return bytes(new)


def mbr_set_type(sec0, slot, new_type):
    """Return new sector 0 with the type byte of entry slot changed (for example 0x17 hidden -> 0x07 visible)."""
    if sec0[510:512] != b'\x55\xaa':
        raise ValueError('סקטור 0 הוא לא MBR תקין')
    e = sec0[446 + 16 * slot: 462 + 16 * slot]
    if e[4] == 0 or le(e, 8, 4) == 0 or le(e, 12, 4) == 0:
        raise ValueError('אין רשומה במקום הזה בטבלה')
    new = bytearray(sec0)
    new[446 + 16 * slot + 4] = new_type
    return bytes(new)


def mbr_backup_and_entry(sec0, ss, lba, sectors):
    """Return the new sector 0 bytes with a type-07 entry in the first free MBR slot. Raises ValueError."""
    if sec0[510:512] != b'\x55\xaa':
        raise ValueError('סקטור 0 הוא לא MBR תקין')
    if sec0[512 - 66 + 4:512 - 66 + 5] == b'\xee' or any(sec0[446 + 16 * i + 4] == 0xEE for i in range(4)):
        raise ValueError('דיסק GPT: שחזור רשומה לא נתמך כאן')
    if lba >= 2 ** 32 or sectors >= 2 ** 32:
        raise ValueError('המחיצה גדולה מדי לטבלת MBR')
    for i in range(4):
        e = sec0[446 + 16 * i: 462 + 16 * i]
        if e[4] == 0 and le(e, 8, 4) == 0 and le(e, 12, 4) == 0:
            new = bytearray(sec0)
            entry = bytes([0x00, 0xFE, 0xFF, 0xFF, 0x07, 0xFE, 0xFF, 0xFF]) + struct.pack('<II', lba, sectors)
            new[446 + 16 * i: 462 + 16 * i] = entry
            return bytes(new), i
    raise ValueError('אין מקום פנוי בטבלת המחיצות (ארבע רשומות תפוסות)')
