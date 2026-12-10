import os, queue, threading, datetime, shutil, traceback
import tkinter as tk
from tkinter import filedialog, ttk
import partial_engine as pe
import winprobe


def open_partial_window(app, v4):
    """Window for a drive Windows shows only partially. Read-only on the device."""
    he = v4.he
    d = app.disk or {}
    win = tk.Toplevel(app.root)
    win.title(he('כונן שמופיע חלקית — בדיקה והצלה (קריאה בלבד)'))
    win.configure(bg=v4.BG)
    w = min(app.px(860), app.root.winfo_screenwidth() - app.px(40))
    h = min(app.px(640), app.root.winfo_screenheight() - app.px(90))
    win.geometry('%dx%d+%d+%d' % (w, h, app.px(60), app.px(40)))
    q = queue.Queue()
    state = {'busy': False, 'stop': False, 'dest': None, 'disks': [], 'disk': None}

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

    info = tk.Label(win, bg=v4.BG, fg=v4.TEXT, font=app.f_body, justify='right', anchor='e',
                    text=he('שלב 1: בדיקה. קוראת את תחילת הכונן, טבלת המחיצות ומערכת הקבצים, מחפשת מערכת קבצים שאבדה, ובודקת שהכונן נקרא לכל אורכו.\nשלב 2: הצלת קבצים. סורקת את כל הכונן ושומרת תמונות וסרטונים לתיקייה במחשב.\nשום דבר לא נכתב לכונן. הכתיבה היחידה היא לתיקייה שתבחר במחשב.'))
    info.pack(fill='x', padx=20, pady=(12, 4))

    bar = tk.Frame(win, bg=v4.BG)
    bar.pack(fill='x', padx=20, pady=6)
    b_check = app.button(bar, 'בדוק את הכונן', lambda: start_check(), 'primary')
    b_rescue = app.button(bar, 'הצל תמונות וסרטונים למחשב', lambda: start_rescue())
    b_stop = app.button(bar, 'עצור', lambda: stop())
    b_check.pack(side='right')
    b_rescue.pack(side='right', padx=(10, 0))
    b_stop.pack(side='left')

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

    def pick_disk():
        x = chosen()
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
            try:
                log('התקן %s, גודל שנקרא %d בתים (%.2f GB), גודל סקטור %d' % (v4.device_path(disk['Number']), length, length / 1e9, ss))
                return pe.analyze(rd, ss, length, log, lambda: state['stop'],
                                  lambda x: q.put(('prog', (x, ''))))
            finally:
                fh.close()

        def done(f):
            prog['value'] = 1
            verdict(*f['verdict'])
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

    b_list = app.button(bar, 'רענן רשימה', lambda: refresh_list(), 'link')
    b_list.pack(side='left', padx=10)
    sync()
    pump()
    log('--- חלון "כונן שמופיע חלקית" נפתח')
    refresh_list()
