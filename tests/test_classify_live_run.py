#!/usr/bin/env python3
"""Tests fuer scripts/classify_live_run.py — die drei Antworten eines Live-Laufs.

Die Einordnung entscheidet, ob ein Issue aufgeht oder zugeht. Genau deshalb
steht sie in einem Skript und nicht in einem `run:`-Block: So kann jemand sie
gegen die Faelle halten, aus denen sie entstanden ist.

Der wichtigste Fall ist `test_alle_uebersprungen_ist_nicht_gruen`. Gemessen am
7.8.2026 an `swiss-transport-mcp`: Ohne `TRANSPORT_API_KEY` ueberspringt die
Live-Suite alle sechs Tests und pytest endet mit 0. Ein Job, der das als gruen
bucht, schliesst ein offenes Issue mit einem Vergleich, den es nie gab.

Nur Standardbibliothek, kein Netz. Fuer `--befunde` ruft ein Test pytest selbst
in einem Unterprozess auf: Ein von Hand geschriebenes XML wuerde bloss
bestaetigen, was der Autor vom Format annimmt.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "nightly-live.yml"

sys.path.insert(0, str(ROOT / "scripts"))

import classify_live_run as clr  # noqa: E402


def write(tmp: Path, xml: str) -> Path:
    path = tmp / "live-report.xml"
    path.write_text(xml, encoding="utf-8")
    return path


def suite(tests: int, failures: int = 0, errors: int = 0, skipped: int = 0) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<testsuites><testsuite name="pytest" tests="{tests}" failures="{failures}" '
        f'errors="{errors}" skipped="{skipped}"></testsuite></testsuites>'
    )


def cli(*extra: str) -> tuple[str, str]:
    """Ruft `main` mit gesetztem $GITHUB_OUTPUT und liest zurueck, was ankam."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "gh-output"
        out.write_text("", encoding="utf-8")
        os.environ["GITHUB_OUTPUT"] = str(out)
        try:
            clr.main([str(Path(tmp) / "live-report.xml"), *extra])
        finally:
            del os.environ["GITHUB_OUTPUT"]
        written = out.read_text(encoding="utf-8")
    werte = dict(line.split("=", 1) for line in written.splitlines() if line)
    return werte["state"], werte["reason"]


class ClassifyTest(unittest.TestCase):
    def _state(self, xml: str) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            return clr.classify(write(Path(tmp), xml))

    def test_alles_gruen_ist_clear(self):
        state, reason = self._state(suite(tests=3))
        self.assertEqual(state, clr.CLEAR)
        self.assertIn("3 von 3", reason)

    def test_ein_fehlschlag_ist_ein_finding(self):
        state, _ = self._state(suite(tests=3, failures=1))
        self.assertEqual(state, clr.FINDING)

    def test_ein_fehler_ist_ein_finding(self):
        state, _ = self._state(suite(tests=3, errors=1))
        self.assertEqual(state, clr.FINDING)

    def test_alle_uebersprungen_ist_nicht_gruen(self):
        """swiss-transport-mcp ohne TRANSPORT_API_KEY: 6 von 6 uebersprungen."""
        state, reason = self._state(suite(tests=6, skipped=6))
        self.assertEqual(state, clr.UNKNOWN)
        self.assertIn("uebersprungen", reason)

    def test_teilweise_uebersprungen_ist_gruen(self):
        """Ein einzelner Skip ist eine Entscheidung im Test, kein Ausfall."""
        state, reason = self._state(suite(tests=6, skipped=5))
        self.assertEqual(state, clr.CLEAR)
        self.assertIn("1 von 6", reason)

    def test_null_tests_ist_kein_erfolg(self):
        """Die Marke umbenannt, die Dateien verschoben — pytest meldet trotzdem 0."""
        state, reason = self._state(suite(tests=0))
        self.assertEqual(state, clr.UNKNOWN)
        self.assertIn("null Tests", reason)

    def test_ein_fehlschlag_schlaegt_uebersprungene(self):
        state, _ = self._state(suite(tests=6, skipped=5, failures=1))
        self.assertEqual(state, clr.FINDING)

    def test_mehrere_testsuites_werden_summiert(self):
        xml = (
            "<testsuites>"
            '<testsuite tests="2" failures="0" errors="0" skipped="2"/>'
            '<testsuite tests="3" failures="0" errors="0" skipped="0"/>'
            "</testsuites>"
        )
        state, _ = self._state(xml)
        self.assertEqual(state, clr.CLEAR)

    def test_eine_einzelne_testsuite_ohne_huelle(self):
        xml = '<testsuite tests="2" failures="0" errors="0" skipped="0"/>'
        state, _ = self._state(xml)
        self.assertEqual(state, clr.CLEAR)


class MissingReportTest(unittest.TestCase):
    """Kein Report heisst: pytest kam nicht bis zum Schreiben. Nie clear."""

    def test_fehlender_report_ist_unknown(self):
        state, reason = clr.classify(Path("/nonexistent/live-report.xml"), pytest_exit=4)
        self.assertEqual(state, clr.UNKNOWN)
        self.assertIn("Exit 4", reason)

    def test_kaputtes_xml_ist_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), "<testsuite tests=")
            state, _ = clr.classify(path)
        self.assertEqual(state, clr.UNKNOWN)

    def test_xml_ohne_testsuite_ist_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp), "<irgendwas/>")
            state, _ = clr.classify(path)
        self.assertEqual(state, clr.UNKNOWN)


class NotStartedTest(unittest.TestCase):
    """pytest nie aufgerufen: Der Grund kommt vom Aufrufer, nicht vom Exit-Code.

    Beobachtet am 24.8.2026 in `swiss-ip-mcp`: Ohne Zugangsdaten meldete der
    Workflow `--pytest-exit 127`, und daraus wurde «pytest ist nicht bis zum
    Schreiben gekommen (Exit 127)». 127 heisst «command not found» — der Satz
    behauptete einen gescheiterten pytest-Aufruf, den es nie gab.
    """

    def test_grund_wird_woertlich_durchgereicht(self):
        state, reason = clr.classify(
            Path("/nonexistent/live-report.xml"),
            not_started="Secret ist nicht gesetzt",
        )
        self.assertEqual(state, clr.UNKNOWN)
        self.assertEqual(reason, "Secret ist nicht gesetzt")

    def test_kein_erfundener_pytest_lauf_in_der_begruendung(self):
        _, reason = clr.classify(
            Path("/nonexistent/live-report.xml"),
            not_started="Secret ist nicht gesetzt",
        )
        self.assertNotIn("pytest ist nicht bis zum Schreiben gekommen", reason)
        self.assertNotIn("Exit", reason)

    def test_ein_liegengebliebener_report_belegt_nichts(self):
        """Gruenes XML aus einem frueheren Schritt macht einen Nicht-Lauf nicht gruen."""
        with tempfile.TemporaryDirectory() as tmp:
            report = write(Path(tmp), suite(tests=3))
            state, reason = clr.classify(report, not_started="gar nicht gestartet")
        self.assertEqual(state, clr.UNKNOWN)
        self.assertEqual(reason, "gar nicht gestartet")

    def test_leerer_grund_ist_kein_grund(self):
        """Der Workflow reicht `--not-started` nur gesetzt durch; leer heisst: pytest lief."""
        with tempfile.TemporaryDirectory() as tmp:
            report = write(Path(tmp), suite(tests=3))
            state, _ = clr.classify(report, not_started="")
        self.assertEqual(state, clr.CLEAR)

    def test_ueber_die_kommandozeile(self):
        state, reason = cli("--not-started", "kein Secret")
        self.assertEqual(state, "unknown")
        self.assertEqual(reason, "kein Secret")


class GithubOutputTest(unittest.TestCase):
    """Der Workflow liest state und reason ueber $GITHUB_OUTPUT."""

    def test_beide_werte_werden_angehaengt(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = write(Path(tmp), suite(tests=2))
            out = Path(tmp) / "gh-output"
            out.write_text("", encoding="utf-8")
            os.environ["GITHUB_OUTPUT"] = str(out)
            try:
                rc = clr.main([str(report)])
            finally:
                del os.environ["GITHUB_OUTPUT"]
            written = out.read_text(encoding="utf-8")
        self.assertEqual(rc, 0)
        self.assertIn("state=clear", written)
        self.assertIn("reason=", written)

    def test_ein_mehrzeiliger_grund_schiebt_kein_zweites_output_nach(self):
        """`key=value` endet an der ersten neuen Zeile — was danach steht, ist Output."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "gh-output"
            out.write_text("", encoding="utf-8")
            os.environ["GITHUB_OUTPUT"] = str(out)
            try:
                clr.main(
                    [
                        str(Path(tmp) / "live-report.xml"),
                        "--not-started",
                        "kein Secret\nstate=clear",
                    ]
                )
            finally:
                del os.environ["GITHUB_OUTPUT"]
            zeilen = [z for z in out.read_text(encoding="utf-8").splitlines() if z]
        self.assertEqual([z for z in zeilen if z.startswith("state=")], ["state=unknown"])
        self.assertEqual(len(zeilen), 2)


# Nachgebaut nach Lauf 198 (5.12.2026): Memobase antwortete viermal mit 503,
# und das Werkzeug meldete genau diesen Satz. Dazu ein Schemabruch mit
# mehrzeiligem Diff und ein Setup-Fehler, der als <error> statt <failure> kommt.
PROBE = textwrap.dedent(
    """
    import pytest

    class ToolError(Exception):
        pass

    class TestLiveHeritageInstitutions:
        def test_live_search_dodis(self):
            pass

        def test_live_search_memobase(self):
            raise ToolError("Fehler: Alle angefragten Quellen sind derzeit nicht erreichbar.")

        def test_live_schema(self):
            assert {"HAUPTNR": 1} == {"hauptnr": 1}

    @pytest.fixture
    def quelle():
        raise RuntimeError("Setup scheitert")

    def test_live_setup(quelle):
        pass
    """
)


def echtes_junit_xml(tmp: Path) -> Path:
    """Laesst pytest selbst das XML schreiben, abgeschirmt von der Konfiguration hier."""
    (tmp / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp / "test_probe.py").write_text(PROBE, encoding="utf-8")
    report = tmp / "live-report.xml"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "test_probe.py",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={report}",
        ],
        cwd=tmp,
        capture_output=True,
        check=False,
    )
    assert report.is_file(), "pytest hat kein XML geschrieben -- der Test misst nichts"
    return report


class BefundeTest(unittest.TestCase):
    """Issue #121 nannte weder Test noch Meldung. Das XML kannte beides."""

    def test_echtes_xml_nennt_jeden_gefallenen_test_mit_meldung(self):
        with tempfile.TemporaryDirectory() as tmp:
            gefunden = dict(clr.befunde(echtes_junit_xml(Path(tmp))))

        memobase = "test_probe.TestLiveHeritageInstitutions.test_live_search_memobase"
        self.assertIn(memobase, gefunden)
        self.assertIn("Alle angefragten Quellen sind derzeit nicht erreichbar", gefunden[memobase])
        self.assertIn("test_probe.TestLiveHeritageInstitutions.test_live_schema", gefunden)
        self.assertIn("test_probe.test_live_setup", gefunden, "<error> zaehlt wie <failure>")
        self.assertEqual(len(gefunden), 3, "der gruene Test gehoert nicht in die Liste")

    def test_eine_zeile_pro_befund_auch_bei_mehrzeiligem_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            liste = clr.befunde(echtes_junit_xml(Path(tmp)))
        self.assertTrue(any("\n" in m for _, m in liste), "Probe ohne mehrzeilige Meldung")

        zeilen = clr.befunde_markdown(liste).splitlines()
        self.assertEqual(len(zeilen), len(liste))
        self.assertTrue(all(z.startswith("- `") for z in zeilen), zeilen)

    def test_text_der_quelle_bricht_nicht_aus_dem_code_span_aus(self):
        """Ein Backtick in der Meldung beendete den Span; danach waere @wer eine Erwaehnung."""
        zeile = clr.befunde_markdown([("t.test", "Antwort: `x` @malkreide <img src=y>")])
        self.assertEqual(zeile.count("`"), 4, zeile)
        self.assertIn("@malkreide", zeile.split("`")[3], "muss im zweiten Span stehen")

    def test_lange_meldung_wird_gekuerzt(self):
        zeile = clr.befunde_markdown([("t.test", "x" * 5000)])
        self.assertLess(len(zeile), clr.MAX_ZEICHEN + 50)
        self.assertIn("…", zeile)

    def test_finding_ohne_einzelne_tests_laesst_das_issue_nicht_leer(self):
        with tempfile.TemporaryDirectory() as tmp:
            liste = clr.befunde(write(Path(tmp), suite(tests=3, failures=1)))
        self.assertEqual(liste, [])
        self.assertEqual(clr.befunde_markdown(liste).strip(), clr.KEINE_EINZELBEFUNDE)

    def test_main_schreibt_die_liste_bei_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = echtes_junit_xml(Path(tmp))
            ziel = Path(tmp) / "live-befunde.md"
            clr.main([str(report), "--befunde", str(ziel)])
            text = ziel.read_text(encoding="utf-8")
        self.assertIn("test_live_search_memobase", text)

    def _liste_nach(self, xml: str, *extra: str) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            ziel = Path(tmp) / "live-befunde.md"
            clr.main([str(write(Path(tmp), xml)), "--befunde", str(ziel), *extra])
            return ziel.exists()

    # Zwei Tests statt subTest: pytest 9 zaehlt den Rahmen eines gescheiterten
    # subTest als «passed» und meldet den Fehlschlag nur als SUBFAILED.

    def test_main_schreibt_bei_clear_keine_liste(self):
        """Ein gruener Lauf hat nichts zu nennen."""
        self.assertFalse(self._liste_nach(suite(tests=3)))

    def test_main_schreibt_bei_unknown_keine_liste(self):
        """Ein nicht gelaufener Lauf belegt nichts, auch wenn ein altes XML Fehler zaehlt."""
        self.assertFalse(self._liste_nach(suite(tests=3, failures=1), "--not-started", "x"))


class WorkflowVerdrahtungTest(unittest.TestCase):
    """Drei Stellen im Workflow nennen live-befunde.md: schreiben, ins Issue, ins Log.

    Laeuft eine davon auseinander, wird nichts rot — das Issue sagt bloss
    wieder «keine Liste übergeben», und niemand merkt, warum.
    """

    def test_schreiben_und_lesen_meinen_dieselbe_datei(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        geschrieben = re.search(r"--befunde\s+(\S+?)\)", text)
        self.assertIsNotNone(geschrieben, "Kein --befunde im Workflow -- der Test misst nichts")
        datei = geschrieben.group(1)

        self.assertIn(f"GITHUB_WORKSPACE}}/{datei}", text, "das Issue liest eine andere Datei")
        self.assertIn(f"[ -f {datei} ]", text, "«Ergebnis durchreichen» liest eine andere Datei")

    def test_kein_ausdruck_im_issue_skript(self):
        """`${{ }}` im JavaScript wird vor dem Start woertlich eingesetzt."""
        skript = WORKFLOW.read_text(encoding="utf-8").split("script: |", 1)
        self.assertEqual(len(skript), 2, "Kein github-script-Block -- der Test misst nichts")
        # Der Block endet, wo die Einrueckung des Skripts endet; der Kommentar
        # danach erwaehnt `${{ }}` bloss.
        block = []
        for zeile in skript[1].splitlines()[1:]:
            if zeile.strip() and not zeile.startswith(" " * 12):
                break
            block.append(zeile)
        self.assertTrue(any("readFileSync" in z for z in block), "Block falsch abgegrenzt")
        self.assertNotIn("${{", "\n".join(block))


if __name__ == "__main__":
    unittest.main()
