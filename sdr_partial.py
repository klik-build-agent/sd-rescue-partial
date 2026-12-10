"""SD-Rescue (v4, unchanged, loaded from its original compiled module) plus a
read-only 'drive shown partially' mode."""
import sys, os, marshal, types, ctypes, datetime, traceback
import tkinter as tk


def base_dir():
    return getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))


def load_v4():
    path = os.path.join(base_dir(), 'v4', 'SD-Rescue.pyc')
    with open(path, 'rb') as f:
        code = marshal.loads(f.read()[16:])
    mod = types.ModuleType('sd_rescue_v4')
    mod.__file__ = path
    sys.modules['sd_rescue_v4'] = mod
    exec(code, mod.__dict__)
    return mod


v4 = load_v4()
import partial_ui, winprobe

def _robust_list():
    return winprobe.list_disks_robust()


v4.list_disks = _robust_list


class App(v4.App):
    def _build(self):
        super()._build()
        self.root.title(v4.he('חילוץ כרטיס זיכרון — חיים קלים (עם מצב כונן חלקי)'))
        fr = tk.Frame(self.root, bg=v4.BG)
        fr.pack(fill='x', padx=20, pady=(8, 0), before=self.banner)
        self.btn_partial = self.button(fr, 'כונן שמופיע חלקית / לא רואים כמה הוא מלא', self.partial, 'light')
        self.btn_partial.pack(side='right')
        tk.Label(fr, text=v4.he('בדיקה והצלת קבצים, קריאה בלבד'), font=self.f_small, bg=v4.BG, fg=v4.MUTED).pack(side='right', padx=12)

    def sync(self):
        super().sync()
        if hasattr(self, 'btn_partial'):
            self.enable(self.btn_partial, not self.busy)

    def partial(self):
        if self.busy:
            return
        partial_ui.open_partial_window(self, v4)


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    if os.name == 'nt' and not v4.is_admin():
        if v4.relaunch_elevated():
            return
        root = tk.Tk()
        root.title(v4.he('חילוץ כרטיס זיכרון — חיים קלים'))
        root.configure(bg=v4.BG)
        tk.Label(root, text=v4.he('הכלי צריך הרשאות מנהל כדי לקרוא את הכרטיס.\nפתח אותו שוב ואשר את חלון ההרשאות.'), font=('Segoe UI', 12), bg=v4.BG, justify='right').pack(padx=30, pady=24)
        tk.Button(root, text=v4.he('סגור'), command=root.destroy, font=('Segoe UI', 11)).pack(pady=(0, 20))
        root.mainloop()
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        with open(os.path.join(v4.app_dir(), 'sd_rescue_error.log'), 'a', encoding='utf-8') as f:
            f.write('%s\n%s\n' % (datetime.datetime.now(), traceback.format_exc()))
        raise
