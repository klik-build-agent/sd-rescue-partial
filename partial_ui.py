import os, queue, threading, datetime, shutil, traceback
import tkinter as tk
from tkinter import filedialog, ttk, messagebox
import partial_engine as pe
import partial_ntfs as pn
import winprobe


def open_partial_window(app, v4):
    """Window for a drive Windows shows only partially. Read-only on the device."""
    he = v4.he
    d = app.disk or {}
    win = tk.Toplevel(app.root)
    win.title(he('כונן שמופיע חלקית — בדיקה, העתקת קבצים ושחזור'))
    win.configure(bg=v4.BG)
    w = min(app.px(860), app.root.winfo_screenwidth() - app.px(40))
    h = min(app.px(640), app.root.winfo_screenheight() - app.px(90))
    win.geometry('%dx%d+%d+%d' % (w, h, app.px(60), app.px(40)))
    q = queue.Queue()
    state = {'busy': False, 'stop': False, 'dest': None, 'disks': [], 'disk': None, 'result': None, 'cands': []}

    head = tk.Frame(win, bg=v4.NAVY)
    head.pack(fill='x')
    tk.Label(head, text=he('כונן שמופיע חלקית'), font=app.f_title, bg=v4.NAVY, fg='white').pack(side='right', padx=20, pady=(12, 0))
    tk.Label(head, text=he('בוחר התקן בלי PowerShell, כך שגם כונן תקוע או בלי גודל מופיע ברשימה'), font=app.f_body, bg=v4.NAVY, fg='#cddcf0', anchor='e').pack(fill='x', padx=20, pady=(2, 12))
    pick = tk.Frame(win, bg=v4.BG)
    pick.pack(fill='x', padx=20, pady=(10, 0))
    combo = ttk.Combobox(pick, state='readonly', width=60, font=app.f_body)
    combo.pack(side='right')
    tk.Label(pick, text=he('התקן:'), font=app.f_bold, bg=v4.BG, fg=v4.TEXT).pack(side='right', padx=6)
    manual = tk.Entry(pick, width=5, font=app.f_body)
    manual.pack(side='left')
    tk.Label(pick, text=he('או מספר דיסק ידני:'), font=app.f_small, bg=v4.BG, fg=v4.MUTED).pack(side='left', padx=6)
    b_img = app.button(pick, 'פתח קובץ אימג\u05f3...', lambda: open_image())
    b_img.pack(side='left', padx=(10, 0))

    info = tk.Label(win, bg=v4.BG, fg=v4.TEXT, font=app.f_body, justify='right', anchor='e',
                    text=he('שלב 1: בדיקה. קוראת את טבלת המחיצות, בודקת כמה מהכונן מוקצה, ומחפשת מחיצה שאבדה לכל אורך הכונן.\nשלב 2: העתקת קבצים מהמחיצה שנמצאה, עם שמות ותיקיות, לתיקייה במחשב.\nשלב 3: הצלת תמונות וסרטונים בסריקה מלאה (גם כשאין מבנה קבצים).\nשלבים 1-3 קריאה בלבד. שלב 4, שחזור רשומת המחיצה, הוא הכתיבה היחידה לכונן והוא מתבצע רק בלחיצה נפרדת ואחרי אישור מפורש.'))
    info.pack(fill='x', padx=20, pady=(12, 4))

    bar = tk.Frame(win, bg=v4.BG)
    bar.pack(fill='x', padx=20, pady=6)
    b_check = app.button(bar, 'בדוק את הכונן', lambda: start_check(), 'primary')
    b_rescue = app.button(bar, 'הצל תמונות וסרטונים למחשב', lambda: start_rescue())
    b_stop = app.button(bar, 'עצור', lambda: stop())
    b_check.pack(side='right')
    b_rescue.pack(side='right', padx=(10, 0))
    b_stop.pack(side='left')

    row2 = tk.Frame(win, bg=v4.BG)
    row2.pack(fill='x', padx=20, pady=(0, 4))
    pcombo = ttk.Combobox(row2, state='readonly', width=52, font=app.f_body)
    pcombo.pack(side='right')
    tk.Label(row2, text=he('מחיצה:'), font=app.f_bold, bg=v4.BG, fg=v4.TEXT).pack(side='right', padx=6)
    b_copy = app.button(row2, 'העתק קבצים מהמחיצה (עם שמות ותיקיות)', lambda: start_copy())
    b_restore = app.button(row2, 'שחזר רשומת מחיצה (כותב!)', lambda: start_restore())
    b_deep = app.button(row2, 'סריקה מלאה למחיצה אבודה (איטי)', lambda: start_deepscan())
    b_copy.pack(side='right', padx=(10, 0))
    b_deep.pack(side='right', padx=(10, 0))
    b_restore.pack(side='left')

    banner = tk.Frame(win, highlightthickness=1)
    banner.pack(fill='x', padx=20, pady=10)
    v_title = tk.Label(banner, font=app.f_big, anchor='e')
    v_title.pack(fill='x', padx=16, pady=(12, 2))
    v_detail = tk.Label(banner, font=app.f_body, anchor='e', justify='right', wraplength=w - app.px(110))
    v_detail.pack(fill='x', padx=16, pady=(0, 12))
    prog = ttk.Progressbar(win, mode='determinate', maximum=1)
    prog.pack(fill='x', padx=20)
    logf = tk.Frame(win, bg=v4.BG)
    logf.pack(fill='both', expand=True, padx=20, pady=(8, 16))
    log_text = tk.Text(logf, height=10, font=('Consolas', 9), wrap='none', bg='#0f1720', fg='#d7e1ea', relief='flat')
    sc = ttk.Scrollbar(logf, command=log_text.yview)
    log_text.configure(yscrollcommand=sc.set)
    sc.pack(side='right', fill='y')
    log_text.pack(side='left', fill='both', expand=True)

    def verdict(level, title, detail=''):
        bg, border, fg, icon = v4.LEVELS[level]
        for wdg in (banner, v_title, v_detail):
            wdg.config(bg=bg)
        banner.config(highlightbackground=border, highlightcolor=border)
        v_title.config(text=he('%s  %s' % (icon, title)), fg=fg)
        v_detail.config(text=he(detail), fg=v4.TEXT)

    def log(line):
        q.put(('log', line))

    def pump():
        try:
            while True:
                kind, p = q.get_nowait()
                if kind == 'log':
                    log_text.insert('end', p + '\n')
                    log_text.see('end')
                    app.log(p)
                elif kind == 'prog':
                    prog['value'] = p[0]
                    if p[1]:
                        v_detail.config(text=he(p[1]))
                elif kind == 'call':
                    p()
        except queue.Empty:
            pass
        try:
            win.after(100, pump)
        except tk.TclError:
            pass

    def sync():
        busy = state['busy']
        app.enable(b_check, not busy)
        app.enable(b_rescue, not busy)
        app.enable(b_stop, busy)
        app.enable(b_copy, not busy and bool(state['cands']))
        app.enable(b_restore, not busy and any(c['src'] == 'lost' and not c.get('from_backup') for c in state['cands']))
        app.enable(b_deep, not busy and bool(state.get('result') and state['result'].get('deep_scan_offered')))

    def stop():
        state['stop'] = True
        verdict('info', 'מפסיק...', 'הפעולה נעצרת. לא נכתב כלום לכונן.')

    def run(work, done):
        state['busy'], state['stop'] = True, False
        prog['value'] = 0
        sync()

        def target():
            try:
                res = work()
                q.put(('call', lambda: finish(done, res, None)))
            except pe.Stopped:
                q.put(('call', lambda: finish(None, None, 'stopped')))
            except pe.Hung as e:
                log('HUNG: %s' % e)
                q.put(('call', lambda: finish(None, None, 'ההתקן הפסיק להגיב באמצע הקריאה. נתק, חבר שוב והתחל מחדש. מה שכבר נשמר נשאר בתיקייה.')))
            except Exception as e:
                tb = traceback.format_exc()
                log(tb)
                q.put(('call', lambda: finish(None, None, str(e))))
        threading.Thread(target=target, daemon=True).start()

    def finish(done, res, err):
        state['busy'] = False
        sync()
        if err == 'stopped':
            verdict('info', 'הפעולה נעצרה', 'לא נכתב כלום לכונן.')
        elif err:
            verdict('stop', 'שגיאה', err + '\nהפרטים בחלון למטה. אפשר לשלוח לי צילום מסך.')
        else:
            done(res)

    def label(x):
        if x.get('image'):
            size = ('%.1f GB' % (x['Size'] / 1e9)) if x.get('Size') else 'גודל לא ידוע'
            return 'אימג\u05f3: %s  |  %s' % (x['Name'], size)
        size = ('%.1f GB' % (x['Size'] / 1e9)) if x.get('Size') else 'גודל לא ידוע'
        extra = ' [תקוע]' if x.get('Hung') else ''
        if x.get('IsSystem'):
            extra += ' [דיסק המערכת]'
        return '#%d  %s  |  %s  |  %s  |  כונן %s%s' % (x['Number'], x['Name'], size, x['Bus'], x.get('Letters') or '-', extra)

    def refresh_list():
        verdict('info', 'מחפש התקנים...', 'עד כמה שניות, גם אם התקן אחד תקוע.')

        def work():
            return winprobe.list_disks_robust()

        def done(disks):
            state['disks'] = disks
            combo['values'] = [he(label(x)) for x in disks]
            pre = None
            for i, x in enumerate(disks):
                if d and x['Number'] == d.get('Number'):
                    pre = i
            if pre is None:
                cand = [i for i, x in enumerate(disks) if not x['IsSystem'] and (x['Bus'] in ('USB', 'SD', 'MMC') or x.get('Hung'))]
                pre = cand[0] if cand else None
            if pre is not None:
                combo.current(pre)
            for x in disks:
                log('התקן #%d: %s, %s bytes, חיבור %s, מצב %s, כונן %s' % (x['Number'], x['Name'], x['Size'], x['Bus'], x['State'], x.get('Letters') or '-'))
            verdict('info', 'נמצאו %d התקנים' % len(disks), 'בחר את הכונן הבעייתי. אם הוא לא ברשימה, כתוב את המספר שלו בשדה "מספר דיסק ידני".')
        run(work, done)

    def chosen():
        t = manual.get().strip()
        if t:
            try:
                n = int(t)
            except ValueError:
                raise ValueError('מספר דיסק ידני חייב להיות מספר')
            for x in state['disks']:
                if x['Number'] == n:
                    return x
            return {'Number': n, 'Name': 'התקן %d (ידני)' % n, 'Size': 0, 'Bus': '?', 'Sector': 512, 'IsSystem': False, 'Letters': '', 'State': 'manual'}
        i = combo.current()
        if i < 0:
            raise ValueError('בחר התקן מהרשימה')
        return state['disks'][i]

    def open_image():
        p = filedialog.askopenfilename(parent=win, title=he('בחר קובץ אימג\u05f3 של דיסק'),
                                       filetypes=[(he('קבצי אימג\u05f3'), '*.img *.dd *.bin *.001'), (he('כל הקבצים'), '*.*')])
        if not p:
            return
        try:
            sz = os.path.getsize(p)
        except OSError as e:
            verdict('warn', 'לא הצלחתי לפתוח את הקובץ', str(e))
            return
        entry = {'image': p, 'Number': -1, 'Name': os.path.basename(p), 'Size': sz, 'Bus': 'image',
                 'Sector': 512, 'IsSystem': False, 'Letters': '', 'State': 'image'}
        state['disks'] = [x for x in state['disks'] if not x.get('image')] + [entry]
        combo['values'] = [he(label(x)) for x in state['disks']]
        combo.current(len(state['disks']) - 1)
        log('נבחר קובץ אימג\u05f3: %s (%.2f GB). הבדיקה, הסריקות וההעתקה יעבדו על הקובץ בלבד, לא על דיסק פיזי.' % (p, sz / 1e9))

    def pick_disk():
        x = chosen()
        if x.get('image'):
            return x
        if x.get('IsSystem'):
            raise ValueError('זה דיסק המערכת של המחשב. הכלי לא נוגע בו.')
        if x['Number'] == 0 and x.get('Bus') not in ('USB', 'SD', 'MMC'):
            raise ValueError('דיסק 0 הוא כמעט תמיד דיסק המחשב עצמו. אם אתה בטוח שזה הכונן, בדוק במספר שבחרת.')
        return x

    def with_timeout(fn, sec, what):
        box = []

        def w():
            try:
                box.append(('ok', fn()))
            except BaseException as e:
                box.append(('err', e))
        t = threading.Thread(target=w, daemon=True)
        t.start()
        t.join(sec)
        if t.is_alive():
            raise RuntimeError('%s לא הגיב תוך %d שניות. ההתקן תקוע. נסה לנתק ולחבר שוב, או כבל/יציאה אחרת.' % (what, sec))
        if box[0][0] == 'err':
            raise box[0][1]
        return box[0][1]

    def open_reader(disk):
        if disk.get('image'):
            fh = open(disk['image'], 'rb', buffering=0)
            length = disk.get('Size') or os.path.getsize(disk['image'])
            ss = pe.detect_image_ss(fh, length)
            fh.seek(0)
            rd = pe.Reader(fh, length, ss)
            log('גודל סקטור שזוהה באימג\u05f3: %d' % ss)
            return fh, length, rd, ss
        ss = int(disk.get('Sector') or 512)
        path = v4.device_path(disk['Number'])
        fh = with_timeout(lambda: v4.open_raw_disk(path, ss, False), 20, 'פתיחת ההתקן')
        length = disk.get('Size') or 0
        if not length:
            length = with_timeout(lambda: v4.device_length(path), 10, 'קריאת הגודל') or 0
        rd = pe.Reader(fh, length, ss, timeout=25)
        if not length:
            length = pe.find_readable_end(rd, ss, lambda: state['stop'], log)
            rd.length = length
        return fh, length, rd, ss

    def start_check():
        try:
            disk = pick_disk()
        except ValueError as e:
            verdict('warn', str(e), '')
            return
        verdict('info', 'בודק... (קריאה בלבד)', 'זה יכול לקחת עד כמה דקות.')

        def work():
            fh, length, rd, ss = open_reader(disk)
            diag = {}
            try:
                src = disk['image'] if disk.get('image') else v4.device_path(disk['Number'])
                log('מקור: %s, גודל שנקרא %d בתים (%.2f GB), גודל סקטור %d' % (src, length, length / 1e9, ss))
                f = pe.analyze(rd, ss, length, log, lambda: state['stop'],
                               lambda x: q.put(('prog', (x, ''))))
            finally:
                fh.close()
            # Windows-side diagnosis (read-only): signatures, letters, Explorer policy
            if disk.get('image'):
                diag = {}
                return f, diag
            try:
                mysig = f.get('disk_signature')
                if mysig:
                    sigs = winprobe.list_signatures()
                    others = [n for n, sg in sigs.items() if sg == mysig and n != disk['Number']]
                    if others:
                        diag['collision'] = others
                        log('חתימת הדיסק (%s) זהה לדיסק מספר %s. Windows משאיר דיסק עם חתימה כפולה במצב Offline, ואז הוא לא מופיע בסייר.' % (mysig, others))
            except Exception as e:
                log('בדיקת חתימות: %s' % e)
            letters = [x for x in (disk.get('Letters') or '').split(',') if x]
            diag['letters'] = letters
            for lt in letters:
                try:
                    b = winprobe.letter_boot(lt)
                    ident = pe.identify_boot(b, ss) if b else None
                    if ident:
                        log('האות %s מוצמדת ומציגה %s בגודל %.1f GB' % (lt, ident[0], (ident[1] or 0) * ss / 1e9))
                    else:
                        diag.setdefault('dead_letters', []).append(lt)
                        log('האות %s רשומה אצל Windows אבל לא ניתן לקרוא ממנה. הכרך לא מוצמד בפועל.' % lt)
                except Exception as e:
                    log('בדיקת האות %s: %s' % (lt, e))
            try:
                hiddenl = winprobe.nodrives_policy()
                hit = [lt for lt in letters if lt in hiddenl]
                if hit:
                    diag['nodrives'] = hit
                    log('מדיניות Explorer ב-registry (NoDrives/NoViewOnDrive) מסתירה את האותיות: %s' % ', '.join(hit))
            except Exception:
                pass
            if not letters and any(pt.get('boot') and not pt.get('zero') for pt in f['parts']):
                diag['noletter'] = True
                log('לאף מחיצה בדיסק אין אות כונן, למרות שיש מערכת קבצים תקינה. אפשר לשייך אות בניהול דיסקים של Windows בלי לכתוב לדיסק.')
            return f, diag

        def done(f_diag):
            f, diag = f_diag
            prog['value'] = 1
            larger = [pt for pt in f.get('parts', []) if pt.get('fs_larger')]
            hid = [pt for pt in f.get('parts', []) if pt.get('type') in pe.HIDDEN_TYPES and pt.get('boot')]
            specific = f.get('lost') or larger or hid
            if not specific:
                if diag.get('collision'):
                    verdict('warn', 'חתימת דיסק כפולה: Windows משאיר את הדיסק Offline',
                            'לדיסק הזה ולדיסק %s יש אותה חתימה, ולכן Windows מוריד את אחד מהם והוא לא מופיע בסייר. התיקון: ניהול דיסקים (diskmgmt.msc), קליק ימני על הדיסק, Online. Windows יכתוב חתימה חדשה בעצמו.' % diag['collision'])
                elif diag.get('nodrives'):
                    verdict('warn', 'הסייר מסתיר את אות הכונן',
                            'מדיניות NoDrives ב-registry מסתירה את האותיות %s מהסייר, אבל הכונן עצמו מוצמד ועובד. אפשר לגשת אליו ישירות בכתובת האות בשורת הכתובת, או להסיר את המדיניות.' % ', '.join(diag['nodrives']))
                elif diag.get('noletter'):
                    verdict('warn', 'אין אות כונן',
                            'המחיצה תקינה אבל Windows לא שייך לה אות. התיקון: ניהול דיסקים (diskmgmt.msc), קליק ימני על המחיצה, "שינוי אות כונן ונתיב". זה לא כותב למחיצה עצמה.')
                else:
                    verdict(*f['verdict'])
            else:
                verdict(*f['verdict'])
            state['result'] = f
            fill_candidates(f)
            sync()
        run(work, done)

    def start_rescue():
        dest = filedialog.askdirectory(parent=win, title=he('בחר תיקייה במחשב לשמירת הקבצים שיוצלו'))
        if not dest:
            return
        dest = os.path.join(dest, 'הצלה %s' % datetime.datetime.now().strftime('%Y-%m-%d %H-%M'))
        try:
            disk = pick_disk()
        except ValueError as e:
            verdict('warn', str(e), '')
            return
        letters = [x.upper() for x in (disk.get('Letters') or '').split(',') if x]
        if os.path.splitdrive(os.path.abspath(dest))[0].rstrip(':').upper() in letters:
            verdict('stop', 'לא שומרים על אותו כונן', 'בחר תיקייה בדיסק אחר במחשב, לא על הכונן שמצילים ממנו.')
            return
        parent = os.path.dirname(dest)
        verdict('info', 'סורק את הכונן ומציל קבצים...', 'קריאה בלבד מהכונן. נשמר ב: ' + dest)

        def free_check(n):
            return shutil.disk_usage(parent).free > n + 300 * 1024 * 1024

        def prog_cb(frac, st, el):
            txt = 'נסרק %d%%  |  נמצאו %d תמונות, %d סרטונים  |  %.1f GB נשמרו' % (frac * 100, st['jpg'], st['mp4'], st['bytes'] / 1e9)
            q.put(('prog', (frac, txt)))

        def work():
            fh, length, rd, ss = open_reader(disk)
            try:
                log('מתחיל הצלה מ-%s אל %s' % (v4.device_path(disk['Number']), dest))
                st = pe.carve(rd, ss, length, dest, log, lambda: state['stop'], prog_cb, free_check)
                st['bad'] = len(rd.bad)
                return st
            finally:
                fh.close()

        def done(st):
            n = st['jpg'] + st['mp4']
            extra = ''
            if st.get('bad'):
                extra = '\nנמצאו %d סקטורים שלא נקראו, חלק מהקבצים עלולים להיות פגומים.' % st['bad']
            if st.get('nospace'):
                extra += '\nנעצר כי נגמר המקום בתיקייה.'
            if st['stopped'] and not st.get('nospace'):
                extra += '\nנעצר באמצע, הוצלו רק הקבצים שנמצאו עד כאן.'
            lvl = 'ok' if n and not st['stopped'] else 'warn'
            verdict(lvl, 'הוצלו %d קבצים (%d תמונות, %d סרטונים)' % (n, st['jpg'], st['mp4']),
                    'נשמרו ב: %s%s\nקבצים מקוטעים (שנכתבו בחלקים בכונן) לא ניתן להציל בשיטה הזאת.' % (dest, extra))
            if n:
                try:
                    os.startfile(dest)
                except Exception:
                    pass
        run(work, done)

    def fill_candidates(f):
        state['cands'] = []
        for prt in f.get('parts', []):
            b = prt.get('boot')
            if b and b[0] == 'NTFS' and not prt.get('zero'):
                state['cands'].append({'src': 'table', 'lba': prt['start'], 'sectors': prt['sectors'],
                                       'label': 'בטבלה: NTFS, גודל %.1f GB (מתחיל %.2f GB)' % (prt['sectors'] * f['ss'] / 1e9, prt['start'] * f['ss'] / 1e9)})
        for hst in f.get('lost', []):
            if hst['fs'] == 'NTFS':
                c = {'src': 'lost', 'lba': hst['lba'], 'sectors': hst['sectors'],
                     'from_backup': bool(hst.get('from_backup')), 'boot': hst.get('boot'),
                     'label': 'אבודה: NTFS, גודל %.1f GB (מתחיל %.2f GB) [%s]' % ((hst['sectors'] or 0) * f['ss'] / 1e9, hst['lba'] * f['ss'] / 1e9, hst['how'])}
                if hst.get('from_backup'):
                    c['label'] = 'המחיצה המקורית לפי הגיבוי בסוף הדיסק: NTFS, גודל %.1f GB' % ((hst['sectors'] or 0) * f['ss'] / 1e9)
                state['cands'].append(c)
        pcombo['values'] = [he(c['label']) for c in state['cands']]
        lost_idx = [i for i, c in enumerate(state['cands']) if c['src'] == 'lost']
        if state['cands']:
            pcombo.current(lost_idx[0] if lost_idx else 0)
            log('אפשר להעתיק קבצים ממחיצת NTFS שנמצאה: בוחרים אותה ברשימת "מחיצה" ולוחצים "העתק קבצים".')

    def start_deepscan():
        try:
            disk = pick_disk()
        except ValueError as e:
            verdict('warn', str(e), '')
            return
        f = state.get('result')
        if not f:
            verdict('warn', 'קודם מריצים "בדוק את הכונן"', '')
            return
        verdict('info', 'סורק את כל הכונן לחיפוש מחיצה אבודה...', 'סריקה לפי גבולות 1MB לכל אורך הכונן. איטי, אפשר לעצור בכל רגע. קריאה בלבד.')

        def work():
            fh, length, rd, ss = open_reader(disk)
            try:
                return pe.scan_lost(rd, ss, length, f['parts'], lambda: state['stop'], log,
                                    lambda x: q.put(('prog', (x, ''))), full=True), ss
            finally:
                fh.close()

        def done(res):
            lost, ss = res
            prog['value'] = 1
            f['lost'] = lost
            f['deep_scan_offered'] = False
            fill_candidates(f)
            sync()
            if lost:
                h = max(lost, key=lambda x: x['sectors'] or 0)
                verdict('warn', 'נמצאה מחיצה אבודה: %s בגודל %.1f GB' % (h['fs'], (h['sectors'] or 0) * ss / 1e9),
                        'היא מופיעה עכשיו ברשימת "מחיצה". בוחרים אותה ולוחצים "העתק קבצים מהמחיצה" כדי להעתיק בקריאה בלבד עם שמות ותיקיות.')
            else:
                verdict('warn', 'הסריקה המלאה לא מצאה מחיצה אבודה',
                        'לא נמצאה מערכת קבצים מחוץ לטבלה בשום גבול 1MB, ליד המחיצות הקיימות, או בעותק הגיבוי בסוף הדיסק. ייתכן שהמחיצה נמחקה לחלוטין או נדרסה. הנתיב שנותר הוא סריקת קבצים מלאה ("הצל תמונות וסרטונים"), וזה לא כותב כלום.')
        run(work, done)

    def pick_cand():
        i = pcombo.current()
        if i < 0 or i >= len(state['cands']):
            raise ValueError('קודם מריצים "בדוק את הכונן", ואז בוחרים מחיצה מהרשימה')
        return state['cands'][i]

    def start_copy():
        try:
            disk = pick_disk()
            cand = pick_cand()
        except ValueError as e:
            verdict('warn', str(e), '')
            return
        dest = filedialog.askdirectory(parent=win, title=he('בחר תיקייה במחשב לשמירת הקבצים'))
        if not dest:
            return
        letters = [x.upper() for x in (disk.get('Letters') or '').split(',') if x]
        if os.path.splitdrive(os.path.abspath(dest))[0].rstrip(':').upper() in letters:
            verdict('stop', 'לא שומרים על אותו כונן', 'בחר תיקייה בדיסק אחר במחשב, לא על הכונן שמצילים ממנו.')
            return
        dest = os.path.join(dest, 'קבצים מהמחיצה %s' % datetime.datetime.now().strftime('%Y-%m-%d %H-%M'))
        parent = os.path.dirname(dest)
        verdict('info', 'מעתיק קבצים מהמחיצה...', 'קריאה בלבד מהכונן. נשמר ב: ' + dest)

        def free_check(n):
            return shutil.disk_usage(parent).free > n + 300 * 1024 * 1024

        def prog_cb(frac, st, el):
            q.put(('prog', (frac, 'הועתקו %d/%d קבצים  |  %.1f GB מתוך %.1f' % (
                st['copied'], st['files'], st['bytes'] / 1e9, st['total'] / 1e9))))

        def work():
            fh, length, rd, ss = open_reader(disk)
            try:
                log('פותח מחיצת NTFS ב-LBA %d%s (קריאה בלבד)' % (cand['lba'], ' לפי הפרמטרים של עותק הגיבוי' if cand.get('boot') else ''))
                vol = pn.Volume(rd, ss, cand['lba'], boot=cand.get('boot'))
                st = pn.extract(vol, dest, log, lambda: state['stop'], prog_cb, free_check)
                st['bad'] = len(rd.bad)
                return st
            finally:
                fh.close()

        def done(st):
            extra = ''
            if st.get('bad'):
                extra += '\nנמצאו %d סקטורים שלא נקראו, חלק מהקבצים עלולים להיות פגומים.' % st['bad']
            if st.get('skipped'):
                extra += '\n%d קבצים דולגו כי הם דחוסים או מוצפנים.' % st['skipped']
            if st.get('existing'):
                extra += '\n%d קבצים כבר היו בתיקייה מהריצה הקודמת ודולגו.' % st['existing']
            if st.get('failed'):
                extra += '\n%d קבצים נכשלו (הפרטים בחלון למטה).' % st['failed']
            if st.get('stopped'):
                extra += '\nנעצר באמצע, הועתקו רק הקבצים שהספקנו.'
            lvl = 'ok' if st['copied'] and not st.get('stopped') else 'warn'
            verdict(lvl, 'הועתקו %d קבצים מתוך %d (%.1f GB)' % (st['copied'], st['files'], st['bytes'] / 1e9),
                    'נשמרו עם שמות ותיקיות ב: %s%s' % (dest, extra))
            if st['copied']:
                try:
                    os.startfile(dest)
                except Exception:
                    pass
        run(work, done)

    def start_restore():
        try:
            disk = pick_disk()
            cand = pick_cand()
        except ValueError as e:
            verdict('warn', str(e), '')
            return
        if cand['src'] != 'lost' or cand.get('from_backup'):
            verdict('warn', 'שחזור רשומה לא מתאים כאן', 'המחיצה הזאת מופיעה בטבלה. קודם מעתיקים את הקבצים בקריאה בלבד.')
            return
        if not cand.get('sectors'):
            verdict('warn', 'גודל המחיצה לא ידוע', 'לא ניתן לשחזר רשומה בלי גודל מדויק.')
            return
        try:
            fh, length, rd, ss = open_reader(disk)
            try:
                sec0 = rd.read(0, ss)
            finally:
                fh.close()
            new0, slot = pe.mbr_backup_and_entry(sec0, ss, cand['lba'], cand['sectors'])
        except pe.Hung:
            verdict('stop', 'ההתקן הפסיק להגיב', 'נתק, חבר שוב ונסה שוב.')
            return
        except Exception as e:
            verdict('stop', 'שחזור לא אפשרי כאן', str(e))
            return
        desk = v4.desktop_dir() if hasattr(v4, 'desktop_dir') else os.path.join(os.path.expanduser('~'), 'Desktop')
        try:
            os.makedirs(desk, exist_ok=True)
        except Exception:
            desk = os.path.expanduser('~')
        bak = os.path.join(desk, 'גיבוי סקטור 0 דיסק %d %s.bin' % (disk['Number'], datetime.datetime.now().strftime('%Y-%m-%d %H-%M-%S')))
        try:
            with open(bak, 'wb') as o:
                o.write(sec0)
        except Exception as e:
            verdict('stop', 'לא הצלחתי לשמור גיבוי', 'לא כותבים בלי גיבוי. %s' % e)
            return
        workcopy = None
        if disk.get('image'):
            verdict('info', 'מכין עותק עבודה של האימג\u05f3...', 'השחזור כותב רק לעותק עבודה נפרד. האימג\u05f3 המקורי נשמר ללא שינוי.')
            workcopy = filedialog.asksaveasfilename(parent=win, title=he('איפה לשמור את עותק העבודה של האימג\u05f3'),
                                                    initialfile=os.path.basename(disk['image']).replace('.img', '-עותק.img'),
                                                    defaultextension='.img')
            if not workcopy:
                verdict('info', 'השחזור בוטל', 'לא נכתב כלום. האימג\u05f3 המקורי לא שונה.')
                return
            if os.path.abspath(workcopy) == os.path.abspath(disk['image']):
                verdict('stop', 'עותק העבודה חייב להיות קובץ אחר', 'השחזור לא כותב לאימג\u05f3 המקורי. בחר שם או מיקום אחר לעותק העבודה.')
                return
            try:
                log('מעתיק את האימג\u05f3 לעותק עבודה: %s' % workcopy)
                with open(disk['image'], 'rb') as src, open(workcopy, 'wb') as dst:
                    shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
                    dst.flush(); os.fsync(dst.fileno())
            except Exception as e:
                verdict('stop', 'יצירת עותק העבודה נכשלה', str(e))
                return
            log('עותק עבודה מוכן. הרשומה תיכתב אליו בלבד.')
        target_desc = ('עותק העבודה %s' % workcopy) if disk.get('image') else ('דיסק מספר %d' % disk['Number'])
        after_line = ('אחרי הכתיבה אפשר לבדוק את האימג\u05f3: לפתוח אותו שוב כאן בכלי, או לעגן אותו ב-Windows.' if disk.get('image')
                      else 'אחרי הכתיבה צריך לנתק את הכונן ולחבר שוב כדי ש-Windows יקרא את הטבלה מחדש.')
        msg = ('זו פעולת הכתיבה היחידה בכלי, והיא כותבת ל%s.\n\n'
               'מה ייכתב: רשומת מחיצה חדשה (רשומה %d בטבלת MBR) שמצביעה על מחיצת ה-NTFS שנמצאה, '
               'התחלה %.1f GB, גודל %.1f GB.\n'
               'גיבוי של סקטור 0 נשמר במחשב ב:\n%s\n\n'
               '%s\n\n'
               'לכתוב את הרשומה?') % (target_desc, slot + 1, cand['lba'] * ss / 1e9, cand['sectors'] * ss / 1e9, bak, after_line)
        if not messagebox.askyesno(he('אישור כתיבה לדיסק'), he(msg), parent=win, default='no', icon='warning'):
            verdict('info', 'הכתיבה בוטלה', 'לא נכתב כלום לכונן. הגיבוי נשאר ב: ' + bak)
            return
        verdict('info', 'כותב את רשומת המחיצה...', 'שניות ספורות.')

        def work():
            if disk.get('image'):
                fh = open(workcopy, 'r+b', buffering=0)
            else:
                path = v4.device_path(disk['Number'])
                fh = with_timeout(lambda: v4.open_raw_disk(path, ss, True), 20, 'פתיחה לכתיבה')
            try:
                fh.seek(0)
                fh.write(new0)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except Exception:
                    pass
                fh.seek(0)
                back = fh.read(len(new0))
            finally:
                fh.close()
            return back[:512] == new0[:512]

        def done(ok):
            if ok:
                log('רשומת מחיצה נכתבה: רשומה %d, התחלה LBA %d, גודל %d סקטורים. גיבוי: %s' % (slot + 1, cand['lba'], cand['sectors'], bak))
                if disk.get('image'):
                    verdict('ok', 'רשומת המחיצה שוחזרה בעותק העבודה',
                            'נכתבה רשומה %d בטבלת MBR של עותק העבודה בלבד. האימג\u05f3 המקורי לא שונה. אפשר לפתוח את העותק בכלי ("פתח קובץ אימג\u05f3") או לעגן אותו ב-Windows ולראות אם הכונן נפתח.\nגיבוי סקטור 0 נשמר ב: %s' % (slot + 1, bak))
                else:
                    verdict('ok', 'רשומת המחיצה שוחזרה',
                            'נכתבה רשומה %d בטבלת MBR. עכשיו: נתק את הכונן, חבר שוב, ובדוק ש-Windows מציג את הכונן עם הקבצים.\nגיבוי סקטור 0 נשמר ב: %s' % (slot + 1, bak))
            else:
                verdict('stop', 'הכתיבה לא אומתה', 'מה שנקרא אחרי הכתיבה לא זהה. ייתכן שהכתיבה נחסמה. הגיבוי ב: ' + bak)
        run(work, done)

    b_list = app.button(bar, 'רענן רשימה', lambda: refresh_list(), 'link')
    b_list.pack(side='left', padx=10)
    sync()
    pump()
    log('--- חלון "כונן שמופיע חלקית" נפתח')
    refresh_list()
