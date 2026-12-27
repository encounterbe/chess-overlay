# ♞ Schach-Overlay

[![Build](https://github.com/encounterbe/schach-overlay/actions/workflows/build.yml/badge.svg)](https://github.com/encounterbe/schach-overlay/actions/workflows/build.yml)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6)
![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB)

*Informatik-Schulprojekt*

Erkennt ein Schachbrett per Bildschirmaufnahme in Echtzeit, rekonstruiert die Partie
und zeigt den Stockfish-Vorschlag als **grüne Markierung** direkt über dem Brett:
Startfeld grün umrandet, Zielfeld grün gefüllt, dazu ein Pfeil.
Bedient wird es über eine Oberfläche im Darkmode mit Live-Vorschau, Bewertungsbalken und Zugliste.

Gedacht für **lokale/offline Schachprogramme** (z. B. Arena, Lucas Chess, ChessX gegen
den Computer). Liegt das Brett in einem Browser oder auf einer Online-Schachseite,
pausiert das Programm die Hinweise (`winapi.online_block_reason`).

## Installation

<img src="docs/installer.png" width="560" alt="Installer">

1. `SchachOverlay-Setup-<version>.exe` von der Seite **Releases** herunterladen und starten.
   Der Installer braucht keine Administratorrechte, installiert nach
   `%LOCALAPPDATA%\Programs\Schach-Overlay`, legt auf Wunsch Desktop- und Startmenü-Verknüpfungen
   an und bringt Stockfish gleich mit. Deinstallieren über *Einstellungen → Apps*.
2. Schach-Overlay starten.

<details><summary>Ohne Installer (portable .exe)</summary>

`SchachOverlay.exe` in einen Ordner kopieren und Stockfish von https://stockfishchess.org/download/
in denselben Ordner entpacken – dann wird es automatisch gefunden. Alternativ den Pfad in der App
über „…“ auswählen.
</details>

## Schnellstart

1. Im Schachprogramm die **Grundstellung** anzeigen, in der App den Monitor wählen und
   **„Brett auswählen & kalibrieren“** klicken. Dann einen Rahmen genau um das Brett ziehen.
5. **Start** klicken (oder **F8**).

### Mitten in einer laufenden Partie einsteigen

Die Partie muss nicht mehr aus der Grundstellung verfolgt werden:

- **Einfach starten:** Zeigt das Brett beim Start nicht die bekannte Partie, liest das
  Programm die Stellung automatisch ein und macht von dort aus weiter.
- **„Stellung übernehmen“ (F10):** liest die aktuelle Stellung jederzeit neu ein.
- **„Wer ist am Zug?“** – *Auto* erkennt ein Schach; sonst wird deine Seite angenommen.
  Bei Bedarf fest auf Weiß/Schwarz stellen.
- **FEN laden:** exakte Stellung (inkl. Rochade/en passant) einfügen und „Laden“.
- **Automatisch neu einlesen:** Passt die Stellung länger als ~1 s nicht zur Partie
  (z. B. Zug zurückgenommen, Stellung im Programm geladen), wird neu synchronisiert.
- **Kalibrieren ohne Grundstellung:** Steht im FEN-Feld eine gültige FEN, wird mit dieser
  Stellung kalibriert. Fehlende Figurentypen werden aus der alten Kalibrierung übernommen.

Beim Einlesen wird abgesichert, dass die Stellung Sinn ergibt:

- **Gedrehtes Brett:** Beide Ausrichtungen werden geprüft (Bauern ziehen nach vorn, Bauern auf
  ihrer Startreihe, Könige auf der eigenen Seite). Ist das Brett im Programm gedreht (du spielst
  Schwarz), wird die Ausrichtung automatisch umgestellt – auch, wenn eine gedrehte Grundstellung
  erscheint.
- **Regeln:** genau ein König pro Farbe, keine Bauern auf der Grundreihe, höchstens 8 Bauern.
  Verstöße werden mit dem nächstbesten erkannten Figurentyp korrigiert.
- **Farbe über die Helligkeit:** Sind helle und dunkle Figuren in der Kalibrierung klar getrennt,
  entscheidet die Helligkeit über die Farbe.
- Die erkannte Stellung landet im **FEN-Feld** – dort lässt sie sich korrigieren und neu laden.

Rochaderechte werden beim Einlesen aus der Stellung geschätzt (König und Turm auf dem
Grundfeld); en passant ist erst nach dem nächsten Zug wieder bekannt.

Einstellungen und Kalibrierung werden in `%APPDATA%\SchachOverlay` gespeichert.

## Oberfläche

| Bereich | Funktion |
|---|---|
| Engine | Pfad zu Stockfish, Bedenkzeit (0,1–5 s), Spielstärke (0–20) |
| Bildschirm | Monitorauswahl, Brett auswählen und kalibrieren (auf einem eingefrorenen Screenshot) |
| Laufende Partie | Am Zug (Auto/Weiß/Schwarz), Stellung übernehmen, FEN laden, automatisch neu einlesen |
| Anzeige | Hinweise für Auto (Seite unten) / Weiß / Schwarz / Beide, Deckkraft, Status-Overlay, Animationen |
| Kopfzeile | Status mit pulsierendem Punkt, Ampel-Chips für Engine / Brett / Sync / Offline |
| Rechts | Live-Vorschau mit Pfeil, animierter Bewertungsbalken, bester Zug + Variante, Zugliste, „PGN kopieren“ (mit FEN-Header bei Einstieg), „Neue Partie“ |

### Status-Overlay (HUD)

Kleines, verschiebbares Fenster, immer im Vordergrund (F9 oder Schalter „Status-Overlay“):
Zustand (Läuft / Pausiert / Desync / Gestoppt), bester Zug mit Bewertung und Balken,
wer am Zug ist, sowie sechs Checks: Engine, Brett, Erkennung, Partie, Offline-Schutz,
Brett-Overlay. Unten die Zeit pro Analysebild. ▶/■ startet/stoppt, ✕ blendet aus.
Wird es auf das Brett gezogen, rutscht es automatisch daneben (sonst stört es die Erkennung).

### Tastenkürzel (wenn das Hauptfenster aktiv ist)

| Taste | Funktion |
|---|---|
| F8 | Start / Stop |
| F9 | Status-Overlay ein/aus |
| F10 | Stellung vom Bildschirm übernehmen |

## Aus dem Quellcode starten / selbst bauen

```powershell
pip install -r requirements.txt
```

```powershell
python main.py
```

Tests (ohne Bildschirm, mit künstlich gerenderten Brettern):

```powershell
python test_vision.py
```

App **und** Installer bauen (Ergebnis: `release\SchachOverlay-Setup-<version>.exe`).
Stockfish wird aus `dist\stockfish\` bzw. `stockfish\` genommen oder mit `-DownloadStockfish`
von GitHub geladen:

```powershell
.\build_installer.ps1
```

Nur die portable App (`dist\SchachOverlay.exe`): `build.bat`.

Bei jedem Push baut GitHub Actions den Installer (Artefakt „SchachOverlay-Setup“).
Ein Tag `v*` (z. B. `v1.1.0`) erstellt zusätzlich ein Release mit dem Installer.
Die Versionsnummer steht in `version.py`.

## Aufbau (für die Projektdokumentation)

| Datei | Aufgabe |
|---|---|
| `vision.py` | Brett in 8×8 Felder teilen, Hintergrund pro Feld aus dem Rand schätzen (Median), Figurenmaske bilden, Felder per Vorlagenvergleich (MSE) klassifizieren; beim Einstieg Regeln erzwingen und Ausrichtung prüfen (`read_position`) |
| `tracker.py` | Führt ein `chess.Board` mit. Bei jeder Änderung wird der **legale Zug** gesucht, der zur erkannten Stellung passt. So stimmen Zugrecht, Rochade und en passant, und Erkennungsfehler beim Figurentyp schaden nicht. |
| `engine.py` | Stockfish über UCI (`python-chess`) in einem Hintergrund-Thread |
| `winapi.py` | DPI-Awareness, durchklickbares Overlay, Tool-Fenster fürs HUD, Ausblenden des Overlays aus der eigenen Aufnahme (`SetWindowDisplayAffinity`), Offline-Prüfung |
| `main.py` | Darkmode-Oberfläche (customtkinter), Brettauswahl, Overlay, Einstieg in laufende Partien, Hauptschleife (alle 150 ms) |
| `hud.py` | Kleines Status-Overlay, komplett auf einem Canvas gezeichnet |
| `anim.py` | Animationshilfen: `tween()` mit Easing, Farbüberblendung |
| `installer/setup_app.py` | Installer und Deinstaller (customtkinter, animiert, pro Benutzer, Eintrag in „Apps“) |
| `version.py` | Name und Version für App, Installer und Build |
| `test_vision.py` | Test ohne Bildschirm mit künstlich gerenderten Brettern, inkl. Einstieg mitten in der Partie |

## Grenzen

- Animierte Figuren werden ignoriert: Eine Stellung zählt erst, wenn sie in zwei Bildern hintereinander gleich ist.
- Pfeile oder Markierungen, die das Schachprogramm selbst ins Brett zeichnet, können stören.
- Beim Einstieg mitten in der Partie kennt das Programm die Zugnummer nicht (Zählung beginnt bei 1)
  und rät Rochaderechte; für exakte Werte eine FEN laden.
- Die Figurentypen müssen beim Einlesen richtig erkannt werden (beim reinen Verfolgen reicht hell/dunkel).
  Bei falscher Erkennung zeigt das Programm den Grund an – dann FEN verwenden oder neu kalibrieren.

## Lizenzhinweis Stockfish

Der Installer enthält [Stockfish](https://stockfishchess.org/) – freie Software unter der
GNU GPLv3. Die Lizenz liegt nach der Installation in `stockfish\Copying.txt`, der Quellcode ist unter
https://github.com/official-stockfish/Stockfish verfügbar. Stockfish ist nicht im Repository enthalten.
