"""Gilden-Scanner: fährt im Fiesta-Inventar über jedes Item, liest den Tooltip und gibt Zeilen
für das Blatt Verkauf der Gildentabelle aus (Spalten A bis S, mit Tabs getrennt). Spalte S (Liegt
bei) ist der Charakter, dessen Name oben links im Spielerfenster steht.

Start ohne Argumente: das Inventar wird abgefahren. Mit Bilddateien als Argumenten (oder Bilder
auf die .exe gezogen): nur diese Screenshots werden gelesen, ohne Maus.

Windows: die .exe aus GitHub Actions bringt Python und Tesseract mit. Linux (zum Testen im
nix-fiesta-Repo): Maus und Screenshots über fiesta-bot, tesseract aus dem PATH.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import combinations
from pathlib import Path

import numpy as np
from PIL import Image

WINDOWS = sys.platform == "win32"
FROZEN = getattr(sys, "frozen", False)
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))  # items.js, ui/, tesseract/
OUT = (Path(sys.executable).parent if FROZEN else Path.cwd()) / "Gilden-Scan"

# Spalten A bis S von Verkauf, in dieser Reihenfolge. Ab T (Preis extern) trägt man selbst ein.
STATS = ["HP", "Dmg", "MDmg", "Def", "MDef", "Aim", "Eva", "STR", "GES", "AUS", "INT", "KON"]
SHORT = ["STR", "GES", "AUS", "INT", "KON"]
COLS = ["Dungeon", "Itemname", "Klasse", "Itemtyp", "Level", "Sockel", *STATS, "Liegt bei"]
MAX_SOCKETS = 3  # „2 frei, 2 belegt“ gibt es, das Item hat trotzdem 3 (so ist der Server)
# Die Verkaufscharaktere der Gilde (Blatt Verkaufschar-Check). Ein ähnlich gelesener Name wird zu
# einem von diesen; ein anderer Name bleibt, wie er gelesen wurde.
CHARS = ["ReinInMeinTeil", "VerkaufsKek", "OfflineVK"]
CHAR_MATCH = 0.7
# Der eigene Name: weiß, mittig im Balken des Spielerfensters oben links (in Pixeln der Spielfläche).
NAME_X = (112, 392)
NAME_Y = 80  # so weit von oben wird gesucht (bei einem Screenshot mit Fenstertitel liegt er tiefer)
NAME_BRIGHT, NAME_GREY = 170, 40
NAME_MATCH = 0.85  # so ähnlich muss der gelesene Name einem aus der Itemliste sein
# Langer Name (ab Level 120, Roll in Klammern dahinter) und kurzer (darunter).
LONG = [("magieverteidigung", "MDef"), ("magieschaden", "MDmg"), ("verteidigung", "Def"),
        ("zielgenauigkeit", "Aim"), ("ausweichen", "Eva"), ("schaden", "Dmg"), ("maxhp", "HP")]

# Der Tooltip: dünner hellgelber Rahmen, innen dunkel, Schrift hell (wie bot/fiesta_bot/scan.py).
FRAME_COLOUR, FRAME_NEAR = (255, 223, 132), 14
FRAME_MIN = (150, 60)  # Karten-Tooltips sind nur gut 200 breit
INSIDE_DARK = 80
TEXT_BRIGHT = 150

# Das Inventar, in Pixeln ab der linken oberen Ecke von ui/title-inventar.png: den gelben Buchstaben
# „Inventar“ (gemessen am Screenshot des Admins; die Fenster des Spiels haben bei jeder Auflösung
# dieselbe Pixelgröße). Nur die gelben Pixel zählen, so passt es zu jeder Oberfläche (blau, Halloween, …).
TITLE_MATCH = 0.8
BAG_GRID = (-103, 503)  # Rand von Platz (0, 0)
SLOT_PITCH = 37
ROWS, COLS_BAG = 4, 6
TAB_X, TAB_PITCH, TAB_Y = -98, 46, (426, 468)  # Mitte der runden Taschen-Knöpfe I–IV und V–VIII
BAG_NAMES = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI", 7: "VII", 8: "VIII"}
AWAY_LEFT, AWAY_RIGHT = -180, 300  # neben dem Inventar: dort zeigt die Maus keinen Item-Tooltip
TAB_PIXELS = 20  # so viele orange (offen) oder blaue (vorhanden) Pixel im Bildchen eines Knopfs
MATCH = 15  # mittlerer Farbunterschied, unter dem zwei Bildchen gleich sind
EMPTY_FLAT, EMPTY_DARK = 8, 70  # ein leerer Platz ist einfarbig dunkel
INVENTAR_KEY_VK = 0x49  # I

# Tempo in Sekunden.
LOOK_EVERY = 0.15
TOOLTIP_WAIT = 2.0  # so lange auf einen Tooltip warten, sonst wird der Platz übersprungen
TOOLTIP_CHANGE = 1.0
TOOLTIP_GONE = 1.0
INVENTAR_WAIT = 3.0
READ_AT_ONCE = 2  # Tooltips, die gleichzeitig gelesen werden; der Rest der CPU bleibt dem Spiel


class Stop(Exception):
    """Ein Ende mit einer Meldung für den Benutzer."""


# ---------- Itemliste ----------

def load_items():
    text = (HERE / "items.js").read_text(encoding="utf-8")
    return json.loads(text[text.index("["): text.rindex("]") + 1])


ITEMS = load_items()


def key(s):
    return " ".join(s.lower().split())


ITEM_BY_NAME = {key(i["n"]): i for i in ITEMS}


def lev(a, b):
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def ratio(a, b):
    return 1 - lev(a, b) / max(len(a), len(b), 1)


def match_item(name, runner_up=False):
    """(Item oder None, Ähnlichkeit); mit runner_up dazu das zweitähnlichste Item und seine Ähnlichkeit."""
    k = key(name)
    if k in ITEM_BY_NAME:
        return (ITEM_BY_NAME[k], 1.0, None, 0.0) if runner_up else (ITEM_BY_NAME[k], 1.0)
    scored = sorted(((ratio(k, key(it["n"])), i) for i, it in enumerate(ITEMS)), reverse=True)
    (score, best), (score2, second) = scored[0], scored[1]
    item = ITEMS[best] if score >= NAME_MATCH else None
    return (item, score, ITEMS[second], score2) if runner_up else (item, score)


# ---------- Text verstehen ----------

def letters(s):
    return re.sub(r"[^a-zäöüß]", "", s.lower())


# Was Tesseract in den kurzen Namen gern verwechselt: 6ES, GE5, GE$, C0N, 1NT, …
SHORT_FIX = str.maketrans({"5": "S", "$": "S", "0": "O", "6": "G", "1": "I", "|": "I", "!": "I", "8": "B"})


def stat_column(head):
    words = head.split()
    word = words[0] if len(words) == 1 else ""
    if 2 <= len(word) <= 4:  # die kurzen Namen (unter Level 120): STR (+63)
        w = word.upper().translate(SHORT_FIX)
        scored = sorted(((ratio(w, s), s) for s in SHORT), reverse=True)
        if scored[0][0] >= 0.66 and scored[0][0] > scored[1][0]:
            return scored[0][1]
    h = letters(head)
    if not h:
        return None
    for word, col in LONG:
        if h == word:
            return col
    best, score = None, 0.0
    for word, col in LONG:
        s = ratio(h, word)
        if s > score:
            best, score = col, s
    return best if score >= 0.75 else None


DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1"})


def parse(text):
    """Name, Level, Sockel und Rolls (Zahlen in runden Klammern) aus dem Text eines Tooltips."""
    lines = [" ".join(re.sub(r"^[|!l] ", "", line).split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    out = {"name": "", "level": None, "stats": {}, "free": None, "used": None}
    name_line, name_score = 0, -1.0
    for i, line in enumerate(lines[:4]):
        s = match_item(re.sub(r"\s*\+\d+$", "", line))[1]
        if i == 0 or (s >= 0.6 and s > name_score + 0.05):
            name_line, name_score = i, s
    if lines:
        out["name"] = re.sub(r"\s*\+\d+$", "", lines[name_line])
    for line in lines[name_line + 1:]:
        if re.search(r"item\s*[li1]evel", line, re.I):
            continue
        m = re.search(r"level\s*:?\s*(\d+)", line, re.I)
        if out["level"] is None and m:
            out["level"] = int(m[1])
            continue
        m = re.search(r"freie\s*pl\S*\s*:?\s*(\d+)", line, re.I)
        if m:
            out["free"] = int(m[1])
            continue
        m = re.search(r"belegte\s*pl\S*\s*:?\s*(\d+)", line, re.I)
        if m:
            out["used"] = int(m[1])
            continue
        roll = re.search(r"\(\s*\+?\s*([\dOolI|]*\d[\dOolI|]*)\s*\)", line)
        if not roll:
            continue
        col = stat_column(re.split(r"[:(]", line)[0])
        if col:
            out["stats"][col] = int(roll[1].translate(DIGIT_FIX))
    return out


def to_row(parsed):
    """(Zeile als {Spalte: Text}, Hinweise, Item aus der Liste oder None)."""
    notes = []
    row = dict.fromkeys(COLS, "")
    item, score, second, score2 = match_item(parsed["name"], runner_up=True)
    if item:
        row.update(Dungeon=item["d"], Itemname=item["n"], Klasse=item["k"], Itemtyp=item["t"], Level=str(item["l"] or ""))
        if score < 1 and score - score2 < 0.05:  # Tippfehler im Namen sind egal, solange kein anderes Item fast so passt
            notes.append(f"Name unsicher: gelesen „{parsed['name']}“, könnte auch {second['n']} sein")
        if parsed["level"] is not None and item["l"] and parsed["level"] != item["l"]:
            notes.append(f"Level gelesen: {parsed['level']}")
    else:
        row.update(Itemname=parsed["name"], Level="" if parsed["level"] is None else str(parsed["level"]))
    sockets = min((parsed["free"] or 0) + (parsed["used"] or 0), MAX_SOCKETS)
    if sockets:
        row["Sockel"] = str(sockets)
    for col, v in parsed["stats"].items():
        top = item["max"].get(col) if item else None
        if top and v > top:
            if v // 10 <= top:  # eine schließende Klammer als Ziffer gelesen: (+8) als 83
                notes.append(f"{col} {v} als {v // 10} gelesen")
                v //= 10
            else:
                notes.append(f"{col} {v} über dem Maximum {top}")
        elif item and not top:
            notes.append(f"{col} rollt laut Wiki nicht bei diesem Item")
        row[col] = str(v)
    if item and item["max"] and not parsed["stats"]:
        notes.append("keine Werte in Klammern gefunden")
    return row, notes, item


# ---------- Bilder ----------

def load_png(path):
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB"), np.int16).copy()


def tooltip_box(img):
    """(x0, y0, x1, y1) des Tooltips innerhalb seines Rahmens, oder None."""
    frame = (np.abs(img - np.array(FRAME_COLOUR)) <= FRAME_NEAR).all(axis=2)
    for x0, x1 in combinations(np.flatnonzero(frame.sum(axis=0) > FRAME_MIN[1]), 2):
        if x1 - x0 < FRAME_MIN[0]:
            continue
        rows = np.flatnonzero(frame[:, x0: x1 + 1].mean(axis=1) > 0.95)
        if len(rows) >= 2 and rows[-1] - rows[0] >= FRAME_MIN[1]:
            box = int(x0) + 2, int(rows[0]) + 2, int(x1) - 1, int(rows[-1]) - 1
            if cut(img, box).mean() < INSIDE_DARK:
                return box
    return None


def cut(img, box):
    x0, y0, x1, y1 = box
    return img[y0:y1, x0:x1]


def ink(tip):
    return tip.max(axis=2) > TEXT_BRIGHT


def find(img, tpl):
    """Beste Übereinstimmung (normierte Korrelation) von tpl in img: (x, y, Wert)."""
    g = img if img.ndim == 2 else img.mean(2)
    t = tpl if tpl.ndim == 2 else tpl.mean(2)
    th, tw = t.shape
    t = t - t.mean()
    tn = np.sqrt((t * t).sum())
    if tn == 0:
        return 0, 0, 0.0
    H, W = g.shape
    if H < th or W < tw:
        return 0, 0, 0.0
    corr = np.fft.irfft2(np.fft.rfft2(g) * np.conj(np.fft.rfft2(t, s=(H, W))), s=(H, W))[: H - th + 1, : W - tw + 1]

    def boxsum(a):
        s = np.pad(a.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return s[th:, tw:] - s[:-th, tw:] - s[th:, :-tw] + s[:-th, :-tw]

    var = boxsum(g * g) - boxsum(g) ** 2 / (th * tw)
    score = corr / (tn * np.sqrt(np.maximum(var, 1e-6)))
    y, x = np.unravel_index(np.argmax(score), score.shape)
    return int(x), int(y), float(score[y, x])


def title_letters(img):
    """Die gelben Pixel (wie die Buchstaben im Fenstertitel) als 0/1."""
    r, g, b = img[:, :, 0], img[:, :, 1], img[:, :, 2]
    return ((r > 170) & (g > 140) & (b < 120)).astype(np.float64)


def find_title(img, ui):
    return find(title_letters(img), (ui["title-inventar"].mean(2) > 127).astype(np.float64))


def diff(a, b):
    return float(np.abs(a - b).mean()) if a.shape == b.shape else 999.0


# ---------- Texterkennung ----------

def tesseract_cmd():
    bundled = HERE / "tesseract" / ("tesseract.exe" if WINDOWS else "tesseract")
    if bundled.exists():
        return str(bundled), {"TESSDATA_PREFIX": str(bundled.parent / "tessdata")}
    found = shutil.which("tesseract")
    if not found:
        raise Stop("tesseract fehlt (mit deutschen Sprachdaten).")
    return found, {}


def read_text(tip):
    """Der Text eines Tooltips: schwarz auf weiß, viermal so groß, Tesseract deutsch, Block-Modus."""
    return ocr(ink(tip), "6")


def ocr(mask, psm):
    """Text der Pixel in mask (True = Schrift); psm 6 ein Block, 7 eine Zeile."""
    exe, env = tesseract_cmd()
    picture = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8))
    picture = picture.resize((picture.width * 4, picture.height * 4), Image.LANCZOS)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "text.png"
        picture.save(path)
        run = subprocess.run([exe, str(path), "-", "--psm", psm, "-l", "deu"], capture_output=True,
                             env={**os.environ, **env, "OMP_THREAD_LIMIT": "1"},
                             creationflags=0x08000000 if WINDOWS else 0)  # kein schwarzes Fenster je Bild
    if run.returncode:
        raise Stop(f"Tesseract konnte nicht lesen: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout.decode("utf-8", errors="replace")


def char_name(img):
    """(Name des Charakters, Hinweis oder ""). Er steht weiß im Spielerfenster oben links; gesucht
    wird die erste Zeile mit einzelnen weißen Pixeln (ganz helle Zeilen sind Ränder oder der
    Fenstertitel eines Screenshots)."""
    area = img[:NAME_Y, NAME_X[0]:NAME_X[1]]
    white = (area.min(axis=2) > NAME_BRIGHT) & (area.max(axis=2) - area.min(axis=2) < NAME_GREY)
    count = white.sum(axis=1)
    text_rows = (count > 0) & (count < 0.6 * white.shape[1])
    run = []
    for y, on in enumerate(text_rows):
        if on:
            run.append(y)
        elif len(run) >= 5:
            break
        else:
            run = []
    if len(run) < 5:
        return "", "Charaktername oben links nicht gefunden"
    y0, y1 = max(run[0] - 3, 0), run[-1] + 4
    read = re.sub(r"[^0-9A-Za-zÄÖÜäöüß]", "", ocr(white[y0:y1], "7"))
    if not read:
        return "", "Charaktername nicht lesbar"
    score, best = max((ratio(read.lower(), c.lower()), c) for c in CHARS)
    if score >= CHAR_MATCH:
        return best, ""
    return read, f"Charakter „{read}“ steht nicht in Verkaufschar-Check"


# ---------- das Spiel: Windows ----------

class WindowsGame:
    """Das Fiesta-Fenster unter Windows: Screenshots seiner Fläche, Maus und Tasten."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u32 = ctypes.windll.user32
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # echte Pixel, auch bei 125 % Skalierung
        except (AttributeError, OSError):
            self.u32.SetProcessDPIAware()
        self.hwnd = self.u32.FindWindowW(None, "FiestaOnline") or self.find_window()
        if not self.hwnd:
            raise Stop("Fiesta läuft nicht (kein Fenster „FiestaOnline“ gefunden).")
        if self.u32.IsIconic(self.hwnd):
            self.u32.ShowWindow(self.hwnd, 9)
        self.u32.SetForegroundWindow(self.hwnd)
        end = time.time() + 15
        while self.u32.GetForegroundWindow() != self.hwnd:  # Windows lässt das nicht immer zu
            if time.time() > end:
                raise Stop("Fiesta kam nicht nach vorne.")
            print("Bitte einmal ins Fiesta-Fenster klicken ...", end="\r")
            time.sleep(0.3)
        time.sleep(0.8)
        self.placed = None  # wo das Programm die Maus zuletzt hingesetzt hat

    def find_window(self):
        found = []
        proc = self.ct.WINFUNCTYPE(self.ct.c_bool, self.wt.HWND, self.wt.LPARAM)

        def each(hwnd, _):
            n = self.u32.GetWindowTextLengthW(hwnd)
            buf = self.ct.create_unicode_buffer(n + 1)
            self.u32.GetWindowTextW(hwnd, buf, n + 1)
            if self.u32.IsWindowVisible(hwnd) and buf.value.lower().startswith("fiesta"):
                found.append(hwnd)
            return True

        self.u32.EnumWindows(proc(each), 0)
        return found[0] if found else None

    def origin(self):
        r, p = self.wt.RECT(), self.wt.POINT(0, 0)
        self.u32.GetClientRect(self.hwnd, self.ct.byref(r))
        self.u32.ClientToScreen(self.hwnd, self.ct.byref(p))
        return p.x, p.y, r.right, r.bottom

    def check_hand(self):
        """Wer selbst die Maus bewegt oder das Fenster wechselt, bricht ab."""
        if self.u32.GetForegroundWindow() != self.hwnd:
            raise Stop("Fiesta ist nicht mehr im Vordergrund: abgebrochen.")
        if self.placed:
            p = self.wt.POINT()
            self.u32.GetCursorPos(self.ct.byref(p))
            if abs(p.x - self.placed[0]) > 4 or abs(p.y - self.placed[1]) > 4:
                raise Stop("Maus bewegt: abgebrochen.")

    def shot(self):
        from PIL import ImageGrab
        self.check_hand()
        x, y, w, h = self.origin()
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
        return np.asarray(img.convert("RGB"), np.int16)

    def move(self, x, y):
        self.check_hand()
        ox, oy, _, _ = self.origin()
        self.u32.SetCursorPos(ox + x, oy + y)
        self.u32.mouse_event(0x0001, 0, 0, 0, 0)  # eine Mausbewegung um 0, damit das Spiel sie bemerkt
        self.placed = (ox + x, oy + y)

    def click(self, x, y):
        self.move(x, y)
        time.sleep(0.15)
        self.u32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.06)
        self.u32.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.2)

    def key_inventar(self):
        self.check_hand()
        scan = self.u32.MapVirtualKeyW(INVENTAR_KEY_VK, 0)
        self.u32.keybd_event(INVENTAR_KEY_VK, scan, 0, 0)
        time.sleep(0.08)
        self.u32.keybd_event(INVENTAR_KEY_VK, scan, 0x0002, 0)

    def done(self):
        console = self.ct.windll.kernel32.GetConsoleWindow()
        if console:
            self.u32.SetForegroundWindow(console)


# ---------- das Spiel: Linux (zum Testen, über fiesta-bot) ----------

class LinuxGame:
    def __init__(self):
        bot = Path(__file__).resolve().parent.parent / "bot"
        if not (bot / "fiesta_bot").is_dir():
            raise Stop("Unter Linux geht das Abfahren nur im nix-fiesta-Repo (über fiesta-bot). "
                       "Screenshots lesen: Bilddateien als Argumente angeben.")
        sys.path.insert(0, str(bot))
        from fiesta_bot.core import Game
        self.game = Game()

    def shot(self):
        return self.game.shot().astype(np.int16)

    def move(self, x, y):
        self.game.move(x, y)

    def click(self, x, y):
        self.game.click(x, y)

    def key_inventar(self):
        self.game.key("i")

    def done(self):
        pass


# ---------- das Inventar ----------

class Inventar:
    def __init__(self, ui, img):
        self.ui = ui
        self.look(img)

    def look(self, img):
        x, y, s = find_title(img, self.ui)
        if s < TITLE_MATCH:
            raise Stop("Inventar nicht gefunden: offen lassen und nichts davor schieben.")
        self.img, self.x, self.y = img, x, y

    def at(self, x, y):
        return x + self.x, y + self.y

    def crop(self, x, y, w, h):
        x, y = self.at(x, y)
        return self.img[max(y, 0): max(y + h, 0), max(x, 0): max(x + w, 0)]

    def away(self):
        """Ein Punkt neben dem Inventar, im Fenster."""
        x, y = self.at(AWAY_LEFT, 0)
        return (x if x >= 10 else self.at(AWAY_RIGHT, 0)[0]), max(y, 10)

    def slot(self, r, c):
        return self.crop(BAG_GRID[0] + 1 + SLOT_PITCH * c, BAG_GRID[1] + 1 + SLOT_PITCH * r, 32, 32)

    def slot_centre(self, r, c):
        return self.at(BAG_GRID[0] + 17 + SLOT_PITCH * c, BAG_GRID[1] + 17 + SLOT_PITCH * r)

    def is_empty(self, r, c):
        """Ein leerer Platz ist einfarbig dunkel; bei der Halloween-Oberfläche zeigt er das Muster
        aus ui/bag-empty.png. Ein leerer Platz, der hier durchrutscht, zeigt beim Drüberfahren
        einfach keinen Tooltip."""
        slot = self.slot(r, c)
        inner = slot[3:29, 3:29]
        if inner.size and inner.std(axis=(0, 1)).max() <= EMPTY_FLAT and inner.mean() < EMPTY_DARK:
            return True
        e = self.ui["bag-empty"][1 + SLOT_PITCH * r: 33 + SLOT_PITCH * r, 1 + SLOT_PITCH * c: 33 + SLOT_PITCH * c]
        return diff(slot, e) < MATCH / 3

    def tab_centre(self, n):
        return self.at(TAB_X + TAB_PITCH * ((n - 1) % 4), TAB_Y[(n - 1) // 4])

    def tabs(self):
        """{Tasche: offen?} für die Taschen, die der Charakter hat. Im Bildchen eines Knopfs:
        orange = offen, blau = vorhanden, grau = gesperrt."""
        states = {}
        for n in BAG_NAMES:
            cx, cy = self.tab_centre(n)
            icon = self.img[cy - 10: cy - 1, cx - 7: cx + 8]
            r, g, b = icon[:, :, 0], icon[:, :, 1], icon[:, :, 2]
            orange = int(((r > 170) & (g > 90) & (g < 190) & (b < 100)).sum())
            blue = int(((b > 150) & (b > r + 50)).sum())
            if orange >= TAB_PIXELS:
                states[n] = True
            elif blue >= TAB_PIXELS:
                states[n] = False
        return states

    def open_tab(self):
        found = [n for n, active in self.tabs().items() if active]
        return found[0] if len(found) == 1 else None


def wait_tooltip(game, wanted, seconds):
    end = time.time() + seconds
    while True:
        img = game.shot()
        box = tooltip_box(img)
        if (box is not None) == wanted or time.time() >= end:
            return img, box
        time.sleep(LOOK_EVERY)


def wait_new_tooltip(game, last):
    """Wartet, bis ein anderer Tooltip als der des letzten Items da ist (der kann kurz stehen bleiben)."""
    end = time.time() + (TOOLTIP_CHANGE if last else TOOLTIP_WAIT)
    while time.time() < end:
        img = game.shot()
        box = tooltip_box(img)
        if box and (not last or box != last[0] or not np.array_equal(ink(cut(img, box)), last[1])):
            return
        time.sleep(LOOK_EVERY)


def look(game, inv):
    """Das Inventar neu ansehen, die Maus aus dem Weg."""
    game.move(*inv.away())
    img, _ = wait_tooltip(game, False, TOOLTIP_GONE)
    inv.look(img)
    return inv


def open_inventar(game, ui):
    img, _ = wait_tooltip(game, False, TOOLTIP_GONE)
    if find_title(img, ui)[2] >= TITLE_MATCH:
        return Inventar(ui, img)
    if img.max() < 20:
        raise Stop("Der Screenshot ist schwarz. Fiesta im Fenstermodus laufen lassen (Optionen → Grafik).")
    game.key_inventar()
    end = time.time() + INVENTAR_WAIT
    while time.time() < end:
        time.sleep(LOOK_EVERY)
        img = game.shot()
        if find_title(img, ui)[2] >= TITLE_MATCH:
            return Inventar(ui, img)
    raise Stop("Inventar nicht gefunden. Im Spiel mit I öffnen, nichts davor schieben, dann neu starten.")


def click_tab(game, inv, n):
    for _ in range(2):  # das Spiel überhört ab und zu einen Klick
        game.click(*inv.tab_centre(n))
        inv = look(game, inv)
        if inv.open_tab() == n:
            return inv
        time.sleep(0.5)
    raise Stop(f"Tasche {BAG_NAMES[n]} ließ sich nicht öffnen.")


def walk(game, ui, pool, only=None):
    """Fährt die Taschen ab (only: nur diese Nummern). ([(Ort, Tooltip-Bild, Future mit dem Text,
    (Charakter, Hinweis))],
    [Orte ohne Tooltip])."""
    inv = open_inventar(game, ui)
    inv = look(game, inv)
    char = char_name(inv.img)
    print(f"  Charakter: {char[0] or '?'}")
    start = inv.open_tab()
    bags = [n for n in inv.tabs() if not only or n in only]
    if not bags:
        raise Stop("Keine dieser Taschen gefunden." if only else "Keine Taschen-Knöpfe gefunden.")
    tips, unread = [], []
    for n in bags:
        if inv.open_tab() != n:
            inv = click_tab(game, inv, n)
        filled = [(r, c) for r in range(ROWS) for c in range(COLS_BAG) if not inv.is_empty(r, c)]
        print(f"  Tasche {BAG_NAMES[n]}: {len(filled)} Plätze")
        last = None
        for r, c in filled:
            where = f"Tasche {BAG_NAMES[n]}, Reihe {r + 1}, Platz {c + 1}"
            game.move(*inv.slot_centre(r, c))
            wait_new_tooltip(game, last)
            time.sleep(LOOK_EVERY)  # er blendet sich ein
            img = game.shot()
            box = tooltip_box(img)
            if box is None:
                last = None
                unread.append(where)
                continue
            tip = cut(img, box).copy()
            last = (box, ink(tip))
            tips.append((where, tip, pool.submit(read_text, tip), char))
    if start and inv.open_tab() != start:
        inv = click_tab(game, inv, start)
    game.move(*inv.away())
    return tips, unread


def check_inventar(name, img, ui):
    """Zum Testen mit ganzen Screenshots: findet das Programm hier Inventar, Taschen und Items?"""
    try:
        inv = Inventar(ui, img)
    except Stop:
        print(f"  {name}: Inventar nicht gefunden (verdeckt?)")
        return
    tabs = inv.tabs()
    filled = sum(not inv.is_empty(r, c) for r in range(ROWS) for c in range(COLS_BAG))
    print(f"  {name}: Inventar bei {inv.at(0, 0)}, Taschen {[BAG_NAMES[n] for n in tabs]}, "
          f"offen {BAG_NAMES.get(inv.open_tab(), '?')}, {filled} Plätze belegt")


def from_files(paths, pool, ui):
    tips, unread = [], []
    for p in paths:
        img = load_png(p)
        char = ("", "")
        if img.shape[1] > 900:
            check_inventar(p.name, img, ui)
            char = char_name(img)
        box = tooltip_box(img)
        if box is None and img.shape[1] <= 900:
            box = (0, 0, img.shape[1], img.shape[0])  # schon auf den Tooltip zugeschnitten
        if box is None:
            unread.append(p.name)
            continue
        tip = cut(img, box).copy()
        tips.append((p.name, tip, pool.submit(read_text, tip), char))
    return tips, unread


# ---------- Ausgabe ----------

def copy_to_clipboard(text):
    if WINDOWS:
        import ctypes
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        data = text.encode("utf-16-le") + b"\0\0"
        handle = k32.GlobalAlloc(0x0002, len(data))
        ctypes.memmove(k32.GlobalLock(handle), data, len(data))
        k32.GlobalUnlock(handle)
        for _ in range(5):  # die Zwischenablage kann kurz belegt sein
            if u32.OpenClipboard(None):
                break
            time.sleep(0.1)
        else:
            return False
        try:
            u32.EmptyClipboard()
            return bool(u32.SetClipboardData(13, handle))  # CF_UNICODETEXT
        finally:
            u32.CloseClipboard()
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]):
            return subprocess.run(cmd, input=text.encode()).returncode == 0
    return False


def report(tips, unread):
    """Liest die Texte, schreibt den Ordner Gilden-Scan und gibt die Zeilen für Verkauf zurück."""
    if OUT.exists():
        for old in OUT.glob("*"):
            if old.is_file():
                old.unlink()
    OUT.mkdir(parents=True, exist_ok=True)
    rows, skipped, log = [], [], [f"kein Tooltip: {where}" for where in unread]
    for i, (where, tip, text, (char, char_note)) in enumerate(tips, 1):
        picture = OUT / f"{i:02d}.png"
        Image.fromarray(tip.clip(0, 255).astype(np.uint8)).save(picture)
        text = text.result()
        parsed = parse(text)
        row, notes, item = to_row(parsed)
        row["Liegt bei"] = char
        if char_note:
            notes.append(char_note)
        log.append(f"{i:02d} {where}: " + " / ".join(l.strip() for l in text.splitlines() if l.strip()))
        if not item:
            skipped.append(parsed["name"] or "?")
            picture.unlink()
            continue
        rows.append((i, where, row, notes))
    tsv = "\r\n".join("\t".join(row[c] for c in COLS) for _, _, row, _ in rows)
    (OUT / "verkauf.txt").write_text(tsv + "\r\n", encoding="utf-8")
    (OUT / "gelesen.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    return rows, skipped, tsv


def show(rows, skipped, unread):
    print()
    for i, where, row, notes in rows:
        stats = ", ".join(f"{c} {row[c]}" for c in STATS if row[c])
        sockets = f", {row['Sockel']} Sockel" if row["Sockel"] else ""
        print(f"{i:3d}  {row['Itemname']}  ({stats or 'keine Werte'}{sockets})  bei {row['Liegt bei'] or '?'}")
        for note in notes:
            print(f"       ! {note}  [{where}]")
    if skipped:
        print(f"\nNicht in der Itemliste, weggelassen ({len(skipped)}): {', '.join(skipped)}")
    if unread:
        print(f"\nKein Tooltip, wohl leer ({len(unread)}): {'; '.join(unread)}")
    flagged = sum(1 for *_, notes in rows if notes)
    print(f"\n{len(rows)} Items für die Tabelle" + (f", {flagged} davon mit ! bitte prüfen" if flagged else "") + ".")


def bag_numbers(text):
    """Taschen-Nummern aus "3 4", "III, IV" oder "3-5"; leer: alle (None)."""
    roman = {v: k for k, v in BAG_NAMES.items()}
    out = set()
    for part in re.split(r"[\s,;]+", text.strip().upper()):
        if not part:
            continue
        span = re.fullmatch(r"(\d)-(\d)", part)
        if span:
            out.update(range(int(span[1]), int(span[2]) + 1))
        elif part.isdigit():
            out.add(int(part))
        elif part in roman:
            out.add(roman[part])
        else:
            raise Stop(f"„{part}“ ist keine Tasche (1–8 oder I–VIII).")
    bad = out - set(BAG_NAMES)
    if bad:
        raise Stop(f"Taschen gibt es nur 1–8, nicht {sorted(bad)}.")
    return out or None


def main(args):
    files = [Path(a) for a in args if Path(a).is_file()]
    ui = {p.stem: load_png(p) for p in (HERE / "ui").glob("*.png")}
    with ThreadPoolExecutor(READ_AT_ONCE) as pool:
        if files:
            tips, unread = from_files(files, pool, ui)
        else:
            print("Gilden-Scanner: fährt im Inventar über jedes Item und liest es.\n")
            print("  1. Fiesta im Fenstermodus, eingeloggt, Inventar offen (Taste I).")
            print("  2. Hier Enter drücken. Das Programm holt Fiesta nach vorne und bewegt die Maus.")
            print("  3. Währenddessen die Maus nicht anfassen. Abbrechen: Maus bewegen.\n")
            print("Alle Taschen: einfach Enter. Nur bestimmte: ihre Nummern, z. B. 3 4 (oder III IV), dann Enter.")
            only = bag_numbers(input("Taschen: "))
            game = WindowsGame() if WINDOWS else LinuxGame()
            print("Läuft ...")
            try:
                tips, unread = walk(game, ui, pool, only)
            finally:
                game.done()
        print(f"{len(tips)} Tooltips, Text wird gelesen ...")
        rows, skipped, tsv = report(tips, unread)
    show(rows, skipped, unread)
    if rows:
        if copy_to_clipboard(tsv + "\r\n"):
            print("\nIn der Zwischenablage. Google Sheets → Blatt Verkauf → Spalte Dungeon der ersten freien")
            print("Zeile anklicken → Strg+V. Dann die Preise eintragen.")
        else:
            print(f"\nZwischenablage ging nicht: die Zeilen stehen in {OUT / 'verkauf.txt'}.")
        print(f"Bilder und gelesener Text: {OUT}")


if __name__ == "__main__":
    code = 0
    try:
        main(sys.argv[1:])
    except Stop as stop:
        print(f"\n{stop}")
        code = 1
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        code = 1
    except Exception as err:  # noqa: BLE001 — für den Admin lesbar statt eines Tracebacks, der sich sofort schließt
        import traceback
        traceback.print_exc()
        print(f"\nFehler: {err}")
        code = 1
    if FROZEN:
        input("\nEnter = Fenster schließen ")
    sys.exit(code)
