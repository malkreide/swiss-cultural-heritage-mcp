#!/usr/bin/env python3
"""Was hat der geplante Live-Lauf festgestellt — clear, finding oder unknown?

WARUM DAS EIN SKRIPT IST UND KEIN YAML-BLOCK
--------------------------------------------
`if: failure()` kennt zwei Antworten: rot und nicht rot. Ein Live-Lauf hat
drei, und die dritte ist die, die zaehlt:

  clear    Die Suite ist gelaufen und war gruen.
  finding  Die Suite ist gelaufen und etwas ist gefallen.
  unknown  Die Suite ist NICHT gelaufen — und niemand weiss, ob der Vertrag
           mit der Quelle noch haelt.

Ein gescheitertes `pip install`, ein Timeout, eine umbenannte Marke: alles
`unknown`, alles sieht unter `if: failure()` aus wie ein gebrochener Vertrag.
Und ein Lauf, in dem jeder Test uebersprungen wurde, sieht unter jedem
Exit-Code-Check aus wie Erfolg.

Diese Einordnung entscheidet, ob ein Issue aufgeht oder zugeht. Sie in einen
`run:`-Block zu schreiben hiesse, den einzigen Teil des Workflows, der etwas
behauptet, an die einzige Stelle zu legen, an der ihn niemand testen kann.
Deshalb steht sie hier, neben ihrem Test.

DER UEBERSPRUNGENE LAUF
-----------------------
Gemessen am 7.8.2026 an `swiss-transport-mcp`: Ohne `TRANSPORT_API_KEY`
ueberspringt die Live-Suite alle sechs Tests, und pytest endet mit 0. Ein
woechentlicher Job haette gemeldet: gruen. Geprueft haette er nichts — und ein
offenes Issue haette er zugemacht, mit einem Vergleich, den es nie gab.

`tests - skipped == 0` ist deshalb `unknown` und nicht `clear`. Ein Secret, das
niemand gesetzt hat, ist kein gruener Vertrag mit der Quelle; es ist gar keiner.

DIE QUELLE IST DAS JUNIT-XML, NICHT DER EXIT-CODE
-------------------------------------------------
Der Exit-Code von pytest sagt 0 fuer «alles gruen» und fuer «alles
uebersprungen» dasselbe. Das XML zaehlt Tests, Fehler, Fehlschlaege und
Uebersprungene getrennt, also wird es gelesen. Fehlt es, ist pytest gar nicht
bis zum Schreiben gekommen — auch das ist `unknown`, und zwar mit Grund.

WENN PYTEST NIE GESTARTET WURDE, IST DER EXIT-CODE EINE ERFINDUNG
-----------------------------------------------------------------
Bricht der Workflow ab, bevor er pytest aufruft — etwa weil ein Secret fehlt —,
dann hat er keinen Exit-Code zu melden. Wer an dieser Stelle einen erfindet,
schickt den Leser hinter einer Ursache her, die es nicht gibt: In
`swiss-ip-mcp` stand dort `--pytest-exit 127`, und diese Einordnung machte
daraus «pytest ist nicht bis zum Schreiben gekommen (Exit 127)» — 127 heisst
«command not found», also die Suche nach einem fehlenden Binary, wo in
Wahrheit nie ein Aufruf stattgefunden hatte.

Deshalb `--not-started`: Wer pytest nicht startet, sagt selbst warum, und diese
Einordnung reicht den Grund durch, statt einen zu konstruieren. Sie sieht dann
auch nicht ins XML — ein liegengebliebener Report aus einem frueheren Schritt
belegt nichts ueber einen Lauf, der nicht stattgefunden hat.

WAS GEFALLEN IST, GEHOERT INS ISSUE
-----------------------------------
Issue #121 (5.12.2026) sagte: Die Live-Tests sind fehlgeschlagen, hier der
Link. Welcher Test, gegen welche Quelle, mit welcher Meldung — nichts davon.
Ob Memobase kurz weg war oder ein Schema gebrochen ist, stand erst im Log des
Laufs, und genau diese Frage entscheidet, ob jemand etwas tun muss.

Das XML kennt die Antwort schon: Jeder gefallene Test hat dort ein
`<failure>` oder `<error>` mit `message`. `--befunde DATEI` schreibt daraus
eine Markdown-Liste, die der Workflow ins Issue und ins Log setzt. Jede
Meldung steht einzeilig, gekuerzt und als Code-Span: Sie kann Text der Quelle
enthalten, und in einem Code-Span wird daraus weder ein Link noch eine
@-Erwaehnung noch HTML.

Aufruf:
    python scripts/classify_live_run.py live-report.xml
    python scripts/classify_live_run.py live-report.xml --pytest-exit 1
    python scripts/classify_live_run.py live-report.xml --not-started "kein Secret"
    python scripts/classify_live_run.py live-report.xml --befunde live-befunde.md

Gibt `state=...` und `reason=...` auf stdout aus und haengt beides an
`$GITHUB_OUTPUT` an, wenn die Variable gesetzt ist. Der Exit-Code ist immer 0:
Ueber rot oder gruen entscheidet der Workflow, nicht dieser Reporter.
"""

from __future__ import annotations

import argparse
import os
import xml.etree.ElementTree as ET
from pathlib import Path

CLEAR = "clear"
FINDING = "finding"
UNKNOWN = "unknown"


def classify(
    report: Path,
    pytest_exit: int | None = None,
    not_started: str | None = None,
) -> tuple[str, str]:
    """(state, reason) aus einem JUnit-XML und optional dem pytest-Exit-Code.

    `not_started` schlaegt alles andere: Wurde pytest nie aufgerufen, sagt
    weder der Report noch ein Exit-Code etwas ueber den Lauf.
    """
    if not_started:
        return UNKNOWN, not_started
    if not report.is_file():
        return (
            UNKNOWN,
            f"kein Report unter {report} — pytest ist nicht bis zum Schreiben "
            "gekommen" + (f" (Exit {pytest_exit})" if pytest_exit is not None else ""),
        )
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError) as exc:
        return UNKNOWN, f"{report} ist nicht lesbar: {exc}"

    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if not suites:
        return UNKNOWN, f"{report} enthaelt keine testsuite"

    def total(attr: str) -> int:
        return sum(int(s.get(attr) or 0) for s in suites)

    tests, failures, errors, skipped = (
        total("tests"),
        total("failures"),
        total("errors"),
        total("skipped"),
    )

    if failures or errors:
        return (
            FINDING,
            f"{failures} Fehlschlag/Fehlschlaege und {errors} Fehler von {tests} Test(s)",
        )
    if tests == 0:
        return (
            UNKNOWN,
            "null Tests eingesammelt — die Marke oder die Dateien haben sich "
            "bewegt, und ein Erfolg ohne Test ist kein Erfolg",
        )
    if tests - skipped == 0:
        return (
            UNKNOWN,
            f"alle {tests} Test(s) uebersprungen — meist ein fehlendes Secret oder "
            "eine nicht erfuellte Vorbedingung. Geprueft wurde nichts",
        )
    return CLEAR, f"{tests - skipped} von {tests} Test(s) ausgefuehrt, alle gruen"


# Lang genug fuer «ToolError: Fehler: Alle angefragten Quellen sind derzeit
# nicht erreichbar.» samt Modulpfad, kurz genug, dass ein Assertion-Diff ueber
# eine ganze Antwort der Quelle das Issue nicht fuellt.
MAX_ZEICHEN = 300

KEINE_EINZELBEFUNDE = (
    "_Das XML zaehlt Fehlschlaege, nennt aber keinen einzelnen Test — "
    "Einzelheiten im Log des Laufs._"
)


def befunde(report: Path) -> list[tuple[str, str]]:
    """(Test, Meldung) fuer jedes `<failure>` und `<error>` im JUnit-XML.

    Der Test heisst wie im XML, `classname.name`; eine Umrechnung in die
    pytest-Node-ID muesste raten, wo das Modul endet und die Klasse beginnt.
    """
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError):
        return []
    gefunden = []
    for case in root.iter("testcase"):
        test = ".".join(t for t in (case.get("classname"), case.get("name")) if t)
        for befund in case:
            if befund.tag in ("failure", "error"):
                gefunden.append((test, befund.get("message") or befund.text or ""))
    return gefunden


def _code_span(text: str) -> str:
    """Einzeilig, gekuerzt, ohne Backtick — damit nichts aus dem Span ausbricht."""
    flach = " ".join(text.split()).replace("`", "'")
    if len(flach) > MAX_ZEICHEN:
        flach = flach[: MAX_ZEICHEN - 1].rstrip() + "…"
    return f"`{flach}`" if flach else "_(ohne Angabe)_"


def befunde_markdown(liste: list[tuple[str, str]]) -> str:
    if not liste:
        return KEINE_EINZELBEFUNDE + "\n"
    return "".join(f"- {_code_span(test)}: {_code_span(meldung)}\n" for test, meldung in liste)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="classify_live_run")
    ap.add_argument("report", type=Path, help="Pfad zum JUnit-XML von pytest")
    ap.add_argument("--pytest-exit", type=int, default=None)
    ap.add_argument(
        "--not-started",
        default=None,
        help="Grund, warum pytest gar nicht erst aufgerufen wurde. Setzt `unknown`.",
    )
    ap.add_argument(
        "--befunde",
        type=Path,
        default=None,
        help="Schreibt bei `finding` die gefallenen Tests als Markdown-Liste hierhin.",
    )
    args = ap.parse_args(argv)

    state, reason = classify(args.report, args.pytest_exit, args.not_started)
    print(f"state={state}")
    print(f"reason={reason}")

    # Nur bei `finding`: Bei `clear` gibt es nichts zu nennen, und bei
    # `unknown` belegt der Report nichts — ein Fehlschlag daraus waere aus
    # einem Lauf, der nicht stattgefunden hat.
    if args.befunde is not None and state == FINDING:
        args.befunde.write_text(befunde_markdown(befunde(args.report)), encoding="utf-8")

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        # Zeilenumbruch raus, bevor der Grund in `$GITHUB_OUTPUT` geht: Die
        # `key=value`-Form endet an der ersten neuen Zeile, und was danach
        # steht, liest der Runner als naechstes Output. Ein Grund aus einer
        # Parser-Meldung oder aus `--not-started` koennte so ein `state=clear`
        # nachschieben und den roten Lauf gruen faerben.
        flat = " ".join(reason.split())
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"state={state}\n")
            fh.write(f"reason={flat}\n")
    # Immer 0: Ueber rot oder gruen entscheidet der Workflow.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
