# Gilden-Scanner

Fährt im Fiesta-Inventar über jedes Item, liest den Tooltip und macht daraus Zeilen für das Blatt
**Verkauf** der Gildentabelle. Für Windows, nichts zu installieren.

## Benutzen

1. **Gilden-Scanner.exe** unter [Releases](../../releases) herunterladen.
2. Fiesta starten (im **Fenstermodus**), einloggen, Inventar öffnen (Taste **I**).
3. Gilden-Scanner.exe doppelklicken. Im schwarzen Fenster **Enter** = alle Taschen, oder erst die
   Nummern der Taschen mit den Gilden-Items eintippen (z. B. `3 4`), dann Enter. Alle 8 vollen
   Taschen dauern ein paar Minuten.
4. Das Programm holt Fiesta nach vorne und fährt mit der Maus jede Tasche ab. Dabei die Maus nicht
   anfassen. **Abbrechen: Maus bewegen.**
5. Danach steht im schwarzen Fenster die Liste. Zeilen mit **!** bitte prüfen.
6. Die Zeilen sind schon in der Zwischenablage: in Google Sheets im Blatt Verkauf die Spalte
   **Dungeon** der ersten freien Zeile anklicken, **Strg+V**. Preise eintragen.

Items, die nicht in der Itemliste stehen (Tränke, Steine, …), werden weggelassen und unten genannt.
Schon eingetragene Items färbt die Tabelle orange (doppelt): diese Zeilen wieder löschen.

### Beim ersten Start

- Windows warnt „Der Computer wurde durch Windows geschützt“: **Weitere Informationen → Trotzdem
  ausführen**. Das Programm ist nicht signiert, daher die Warnung.
- Der Start dauert ein paar Sekunden (es packt sich selbst aus).

### Wenn es nicht klappt

- **„Inventar nicht gefunden“**: Inventar offen lassen, nichts davor schieben. Bei Windows-Skalierung
  über 100 %: Rechtsklick auf Fiesta.exe → Eigenschaften → Kompatibilität → Hohe DPI-Einstellungen
  ändern → „Hohe DPI-Skalierung überschreiben“ anhaken, „Anwendung“.
- **„Der Screenshot ist schwarz“**: Fiesta im Fenstermodus statt Vollbild laufen lassen.
- Falsch gelesen: neben der .exe liegt der Ordner **Gilden-Scan** mit jedem Tooltip als Bild
  (`01.png`, …) und dem gelesenen Text (`gelesen.txt`). Beides an den schicken, der den Scanner pflegt.

Einzelne Screenshots lesen geht auch: Bilddateien auf Gilden-Scanner.exe ziehen.

## Was übernommen wird

Spalten A bis S von Verkauf: Dungeon, Itemname, Klasse, Itemtyp, Level, Sockel, HP, Dmg, MDmg,
Def, MDef, Aim, Eva, STR, GES, AUS, INT, KON, Liegt bei.

- Nur Werte **in Klammern** sind Rolls (`Verteidigung: 2806 (+339)` → Def 339, `STR (+63)` → STR 63).
- Sockel = Freie Plätze + Belegte Plätze, höchstens 3 („2 frei, 2 belegt“ ist ein 3-Sockel-Item).
- Liegt bei = der Name oben links im Spielerfenster. Die Verkaufscharaktere stehen in `CHARS` in
  `scanner.py` (wie im Blatt Verkaufschar-Check); ein ähnlich gelesener Name wird zu einem davon.
- Karten haben keine Werte und kein Level, nur Name, Dungeon und Itemtyp „Karte“.
- Dungeon, Klasse, Itemtyp und Level kommen aus der Itemliste (`items.js`), nicht aus dem Bild.

## Für die Pflege

- `scanner.py` ist das Programm. GitHub Actions baut daraus die .exe: ein Tag `v1`, `v2`, … pushen
  legt sie als Release an.
- `items.js` = Itemliste der Gildentabelle plus das höchste Roll je Wert aus dem Fiesta-Wiki
  (de.fiesta-wiki.com); damit erkennt der Scanner Lesefehler (`(+8)` als 83). Neue Items in beide
  Listen eintragen.
- `ui/title-inventar.png` = die gelben Buchstaben „Inventar“; daran findet das Programm das Fenster,
  bei jeder Oberfläche. Taschen-Knöpfe nach Farbe: orange offen, blau vorhanden, grau gesperrt.
  `ui/bag-empty.png` = leere Plätze der Halloween-Oberfläche.
