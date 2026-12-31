#!/usr/bin/env python3
"""
Swiss Cultural Heritage MCP Server

AI-nativer Zugang zu Schweizer Kulturerbe-Quellen:
  · SIK-ISEA:          SIKART-Künstlerdaten (~17'000) via opendata.swiss CKAN DataStore
  · Nationalmuseum:    Sammlungsdaten via opendata.swiss CKAN API
  · Nationalbibliothek: Helveticat (Schweizerische Nationalbibliografie) via OAI-PMH
  · Memobase:          Audiovisuelles Kulturerbe (Memoriav) via Linked Open Data
  · Dodis:             Diplomatische Dokumente der Schweiz via JSON-REST

Hier steht bewusst keine Anzahl: Die Aufzählung ist die Quelle. Sie nannte
lange «drei Quellen», während Memobase und Dodis über die föderierte Fassade
längst dazugekommen waren.

Kein API-Schlüssel erforderlich. Alle Daten öffentlich zugänglich unter offenen Lizenzen.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import random
import re
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any, Final, Literal, NoReturn, TypeVar

import httpx
import structlog
from defusedxml import ElementTree as ET
from mcp.server.caching import CacheHint
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __dist__, __homepage__, __summary__, __version__

# Wer fragt hier an? Ohne eigenen User-Agent geht der httpx-Default
# hinaus und der Betreiber der Datenquelle sieht bloss eine Bibliothek.
# Version UND Projekt-URL stammen aus den Paket-Metadaten und koennen nicht
# driften. Die URL stand hier bis zum 18.09.2026 als Literal — und damit ein
# zweites Mal neben `[project.urls].Homepage`. Fehlen die Metadaten (nicht
# installiert, Lauf aus dem Quellbaum), faellt der Verweis weg statt falsch zu
# werden; `__version__` degradiert an derselben Stelle auf `0.0.0+local`.
_UA_REFERRER = f" (+{__homepage__})" if __homepage__ else ""
USER_AGENT = f"{__dist__}/{__version__}{_UA_REFERRER}"


# ─────────────────────────── Konfiguration (ARCH-004) ──────────────────────────
# Einziger Konfig-Ladepunkt: alle Endpunkte, Timeouts, die Egress-Allow-List sowie
# Host/Port/Transport/Log-Level kommen aus diesem Settings-Objekt (statt aus frei
# verstreuten Modul-Globals). Jedes Feld ist per Umgebungsvariable mit Präfix
# ``MCP_`` überschreibbar (z. B. ``MCP_HTTP_TIMEOUT=10``), ohne Code zu ändern.
class Settings(BaseSettings):
    """Zentrale, env-überschreibbare Server-Konfiguration (Präfix ``MCP_``)."""

    model_config = SettingsConfigDict(env_prefix="MCP_", extra="ignore")

    # Upstream-Endpunkte / Ressourcen
    ckan_api: str = "https://ckan.opendata.swiss/api/3/action"
    # `-snm` gehoert dazu. Ohne das Kuerzel gibt es die Organisation auf
    # opendata.swiss nicht, und CKAN beantwortet einen `q` mit einem
    # unbekannten `organization:`-Term mit HTTP 200 und null Treffern — kein
    # Fehler, keine Warnung. `heritage_search_museum_datasets` lieferte damit
    # zu jeder Anfrage nichts. Gemessen am 15.08.2026: ohne Kuerzel 0, mit 10.
    snm_org: str = "schweizerisches-nationalmuseum-snm"
    sikart_resource_id: str = "ef3a9fd2-2fb3-49ee-bfba-75d58e40b2ea"
    nb_oai_pmh: str = "https://helveticat.nb.admin.ch/view/oai/41SNL_51_INST/request"
    # Zweiter Zugang derselben Quelle, gleiche Domain (die Allow-List unten
    # bleibt unveraendert). OAI-PMH kennt keine Volltextsuche — es liefert
    # Seiten eines Sets. Ein Suchbegriff blieb damit eine clientseitige
    # Filterung ueber die ersten 100 Records, also ueber 100 von Millionen in
    # einer Reihenfolge, die niemand waehlt. SRU sucht serverseitig und nennt
    # die Gesamtzahl der Treffer. Gemessen am 20.09.2026: `alma.title="Volks-
    # schule"` → 960 Treffer in ~0,17 s.
    nb_sru: str = "https://helveticat.nb.admin.ch/view/sru/41SNL_51_INST"
    # Gedächtnisinstitutionen — föderierte Fassade (Live-Probe 2026-07-19):
    #   Memobase = Linked-Open-Data-API (JSON-LD/Hydra, RiC-O), No-Auth.
    #   Dodis    = JSON-REST (Solr-Backend der neuen Angular-App), No-Auth.
    memobase_api: str = "https://api.memobase.ch"
    #   Host seit dem Ende der Beta `dodis.ch`; `beta.dodis.ch` leitet mit 301
    #   dorthin um (Nightly 2026-12-22). Der GET scheiterte an der Allow-List,
    #   der POST folgt bewusst keinem Redirect.
    dodis_api: str = "https://dodis.ch/api"

    # HTTP-Verhalten
    http_timeout: float = 30.0
    default_limit: int = 20
    max_limit: int = 100
    max_redirects: int = 5

    # Retry mit exponentiellem Backoff (Resilienz-Leitplanke): 5xx/429/Netzwerk-
    # fehler werden bis zu ``retry_attempts``-mal wiederholt; die Wartezeit ist
    # ``retry_backoff_base * 2**(versuch-1)`` (Default 2s/4s/8s). 4xx (ausser 429)
    # werden nie wiederholt.
    retry_attempts: int = 4
    retry_backoff_base: float = 2.0

    # Gesamtbudget über den ganzen Aufruf, in Sekunden. Eine Versuchszahl ist
    # keine Schranke: vier Versuche gegen eine Quelle mit 30s Timeout sind zwei
    # Minuten in einem Tool-Call, und ``retry_attempts`` sagt das nie. Der Anker
    # ist gemessen, nicht geraten — das Python-MCP-SDK liefert
    # ``MCP_DEFAULT_TIMEOUT = 30.0``; 25s lassen Luft für Framing und Parsing.
    retry_total_budget: float = 25.0

    # Deckel für den EINZELNEN Versuch. Ohne ihn bekommt der erste Versuch das
    # ganze Budget, und eine Anfrage, die hängt, verbraucht es allein — der
    # Retry existiert dann nur auf dem Papier. Gemessen am 22.11.2026 an
    # opendata.swiss (`datastore_search` auf SIKART): gesunde Antworten in
    # 0,4–3,5 s, Helveticat um 1 s; dazwischen einzelne Anfragen, die über 60 s
    # hingen, während dieselbe Anfrage direkt danach in 1,9 s kam. 10 s lassen
    # der langsamsten gesunden Antwort fast die dreifache Reserve und passen
    # zweimal ins Budget.
    retry_attempt_timeout: float = 10.0

    # Deckel für die EINZELNE Wartezeit. Begrenzt die exponentielle Leiter und
    # ein ``Retry-After``, das die Quelle senden darf, das wir aber nicht
    # aussitzen müssen.
    retry_max_delay: float = 20.0

    # Streuung. Ohne sie wiederholen alle Clients, die denselben Ausfall trafen,
    # im Gleichschritt, und die Last kommt als Welle zurück, genau wenn die
    # Quelle sich erholt — der Retry-Sturm verlängert den Ausfall, den er
    # überbrücken sollte.
    retry_jitter_spread: float = 0.5  # exponentiell in [0.5x, 1.5x]

    # Auf ein ``Retry-After`` bewusst EINSEITIG: Die Quelle hat gesagt, wann man
    # wiederkommen soll — später ist höflich, früher missachtet die Angabe.
    retry_after_jitter: float = 0.25  # [1.0x, 1.25x]

    # Egress-Allow-List (SEC-021)
    allowed_hosts: frozenset[str] = frozenset(
        {
            "ckan.opendata.swiss",
            "helveticat.nb.admin.ch",
            "api.memobase.ch",
            "dodis.ch",
        }
    )

    # Transport / Netzwerk
    transport: Literal["stdio", "http"] = "stdio"
    host: str = "127.0.0.1"  # SEC-016: loopback-Default; Container setzt 0.0.0.0
    port: int = 8000
    cors_origins: str = ""  # komma-separiert; leer = keine Cross-Origin-Freigabe
    # SEC-005, eingehend: Hostnamen, unter denen dieser Server erreichbar ist —
    # nötig für die Host/Origin-Prüfung des Transports, sobald nicht auf Loopback
    # gebunden wird. Bewusst NICHT `allowed_hosts`: das oben ist die
    # Egress-Allow-List (SEC-021) und meint die Gegenrichtung.
    inbound_allowed_hosts: str = ""  # komma-separiert, via MCP_INBOUND_ALLOWED_HOSTS
    log_level: str = "INFO"


settings = Settings()


# ─────────────────────────── Structured Logging (OBS-003) ──────────────────────
def _configure_logging(stream=sys.stderr, level: int | None = None) -> None:
    """Strukturiertes JSON-Logging nach stderr (OBS-003).

    JSON-Logs gehen ausschliesslich nach stderr; stdout bleibt für das
    MCP-Protokoll (stdio-Transport) reserviert (OBS-004). Bewusst werden *keine*
    Payloads/PII geloggt — nur Tool-Name, Request-ID, Fehlerklasse und HTTP-Status.
    Das Log-Level steuert ``MCP_LOG_LEVEL`` (debug/info/warning/error/critical).
    """
    if level is None:
        level = getattr(logging, settings.log_level.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.WriteLoggerFactory(file=stream),
        wrapper_class=structlog.make_filtering_bound_logger(level),
        cache_logger_on_first_use=True,
    )


_configure_logging()
log = structlog.get_logger("swiss_cultural_heritage_mcp")


# ─────────────────────────── Distributed Tracing (OBS-006) ─────────────────────
# OpenTelemetry ist ein *optionales* Extra (`pip install '...[otel]'`) und wird
# nur aktiv, wenn ``OTEL_EXPORTER_OTLP_ENDPOINT`` gesetzt ist. Ohne Endpoint (z. B.
# stdio/lokal) bleibt Tracing komplett aus — kein Overhead, keine Pflichtabhängig-
# keit. ``_otel_span`` ist entweder ``tracer.start_as_current_span`` oder ``None``.
_otel_span = None


def _init_tracing(*, exporter=None) -> bool:
    """Aktiviert OpenTelemetry-Tracing (OBS-006); gated über Env-Var.

    Setzt einen Span pro Tool-Call (siehe ``mask_unexpected_errors``) und
    instrumentiert httpx automatisch, sodass jede Upstream-Anfrage (SIKART/SNM/NB)
    als Child-Span erscheint. Es werden keine sensiblen Daten als Attribute
    gesetzt — nur Tool-Name und ``is_error``. Fehlen die OTel-Pakete, wird eine
    Warnung geloggt und ohne Tracing weitergemacht.
    """
    global _otel_span
    if exporter is None and not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    except ImportError:
        log.warning(
            "otel.unavailable",
            reason="opentelemetry nicht installiert — `pip install '.[otel]'`",
        )
        return False

    try:
        from importlib.metadata import version as _pkg_version

        svc_version = _pkg_version("swiss-cultural-heritage-mcp")
    except Exception:
        svc_version = "0.0.0+local"

    resource = Resource.create(
        {
            "service.name": "swiss-cultural-heritage-mcp",
            "service.version": svc_version,
            "deployment.environment": os.getenv("DEPLOYMENT_ENV", "production"),
        }
    )
    provider = TracerProvider(resource=resource)
    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    else:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()
    _otel_span = trace.get_tracer("swiss_cultural_heritage_mcp").start_as_current_span
    log.info("otel.enabled")
    return True


@contextmanager
def _tool_span(name: str):
    """Span pro Tool-Call (no-op, solange Tracing nicht aktiv ist)."""
    if _otel_span is None:
        yield None
        return
    with _otel_span(f"mcp.tool.{name}") as span:
        span.set_attribute("mcp.tool.name", name)
        yield span


def _is_error_result(result: object) -> bool:
    """True, wenn ein Tool eine (behandelte) Fehlermeldung als Text zurückgibt."""
    return isinstance(result, str) and result.startswith("Fehler")


# Beim Import aktivieren — no-op, solange OTEL_EXPORTER_OTLP_ENDPOINT nicht gesetzt ist.
_init_tracing()

# ─────────────────────────── Konstanten (aus Settings abgeleitet) ──────────────
# Modulweite Aliase für die Konfigwerte — Quelle der Wahrheit ist ``settings``
# (ARCH-004); diese Namen bleiben für Tools, Tests und Importeure stabil.
CKAN_API = settings.ckan_api
SNM_ORG = settings.snm_org
SIKART_RESOURCE_ID = settings.sikart_resource_id
NB_OAI_PMH = settings.nb_oai_pmh
NB_SRU = settings.nb_sru
MEMOBASE_API = settings.memobase_api
DODIS_API = settings.dodis_api

HTTP_TIMEOUT = settings.http_timeout
DEFAULT_LIMIT = settings.default_limit
MAX_LIMIT = settings.max_limit
MAX_REDIRECTS = settings.max_redirects

# Egress-Allow-List (SEC-021): nur diese Hosts dürfen kontaktiert werden.
ALLOWED_HOSTS: Final[frozenset[str]] = settings.allowed_hosts

# OAI-PMH XML-Namespaces
OAI_NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
    "dc": "http://purl.org/dc/elements/1.1/",
}

# MARCXML und SRU/SRW — die Namensraeume der beiden Antwortformen, die dieser
# Server von der Nationalbibliothek tatsaechlich bekommt.
MARC_NS = {"marc": "http://www.loc.gov/MARC21/slim"}
SRW_NS = {
    "srw": "http://www.loc.gov/zing/srw/",
    "diag": "http://www.loc.gov/zing/srw/diagnostic/",
    "dc": "http://purl.org/dc/elements/1.1/",
}

# ─────────────────── Die Profilkarte der Nationalbibliothek ────────────────────
# Der Endpunkt laeuft auf Ex Libris Alma. Dort ist ein `metadataPrefix` KEINE
# Eigenschaft des Repositoriums, sondern eines *Publishing Profile* je Set.
# `ListMetadataFormats` beschreibt deshalb, was die Software kann, nicht was
# dieses Haus publiziert — es nennt fuenf Formate, von denen vier fast nirgends
# abrufbar sind.
#
# Gemessen am 20.09.2026 ueber alle 68 Sets x alle 5 Prefixe (340 Abfragen,
# `ListIdentifiers`; siehe PROBE_REPORT_helveticat.md):
#
#     marc21    66/68   alle ausser RFN, RFN2
#     oai_dc     1/68   nur RFN
#     oai_qdc    1/68   nur RFN2
#     mods       0/68
#     etdms      0/68
#
# Bis dahin stand hier `oai_dc`: ein Format, das dieses Haus fuer genau EIN
# Set publiziert, als Voreinstellung fuer alle 68. (Nicht: das einzige mit
# Ausfaellen — `mods` und `etdms` antworten fuer gar keines. Der Defekt ist die
# Wahl der Voreinstellung, nicht die Luecke im Format.) Die Quelle antwortete
# mit `noRecordsMatch: No Publishing profile exists for given set and
# metadataPrefix`, und das las sich wie eine Absage der Quelle. Sie war die
# Antwort auf eine Anfrage, die es so nicht gibt.
#
# Diese Tabelle steht hier und nicht bloss im Report, damit der naechste Griff
# nach `oai_dc` — `ListMetadataFormats` fuehrt es ja auf — an ihr vorbeimuss.
NB_PREFIX_DEFAULT: Final = "marc21"
NB_PREFIX_BY_SET: Final[dict[str, str]] = {"RFN": "oai_dc", "RFN2": "oai_qdc"}


def _nb_prefix(set_spec: str | None) -> str:
    """Der `metadataPrefix`, den die Quelle fuer dieses Set publiziert.

    Fuer die Listen-Verben (`ListRecords`, `ListIdentifiers`) entscheidend:
    ohne passendes Profil antwortet Alma mit `noRecordsMatch` statt mit Daten.
    `GetRecord` ist davon nicht betroffen — dort hat `marc21` am 20.09.2026
    auch fuer einen Record aus `RFN` geantwortet, das fuer die Listen-Verben
    kein marc21-Profil hat.
    """
    return NB_PREFIX_BY_SET.get(set_spec or "", NB_PREFIX_DEFAULT)


# ─────────────────────────── HTTP-Client-Lifecycle (SDK-001) ───────────────────
# Genau ein httpx.AsyncClient pro Serverprozess. Der Lifespan erzeugt/schliesst
# ihn; ausserhalb des Lifespans (z. B. in Unit-Tests) wird lazy initialisiert.
_http_client: httpx.AsyncClient | None = None


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=HTTP_TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    )


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = _new_client()
    return _http_client


@asynccontextmanager
async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
    """Erzeugt einen geteilten httpx-Client für die Lebensdauer des Servers."""
    global _http_client
    _http_client = _new_client()
    try:
        yield
    finally:
        client, _http_client = _http_client, None
        if client is not None:
            await client.aclose()


# ─────────────────────────── Server ────────────────────────────────────────────
# SEP-2549, Spec 2026-07-28: die auflistenden Methoden tragen `ttlMs` und
# `cacheScope`. Das SDK setzt beides auf «sofort veraltet, nie geteilt» — ein
# Server ohne `cache_hints` verhaelt sich also nicht neutral, sondern laesst
# jeden Client bei jeder Verbindung neu auflisten, fuer Listen, die beim Import
# feststehen und sich zur Laufzeit des Prozesses nicht aendern koennen.
#
# `public` folgt aus der Sache, nicht aus Bequemlichkeit: die 11 Tools werden
# per Dekorator beim Import registriert, es gibt keine Filterung nach Aufrufer.
# Sobald eine Liste vom Aufrufer abhaengt, muss der Scope im selben Commit auf
# `private` wechseln.
#
# `resources/read` und `prompts/get` stehen bewusst nicht dabei: das waere eine
# Zusicherung ueber den INHALT statt ueber das Verzeichnis. Die auflistenden
# Methoden sagen, WAS es gibt, und nur das steht beim Import fest.
LIST_CACHE_TTL_MS = 300_000

CACHE_HINTS = {
    "tools/list": CacheHint(ttl_ms=LIST_CACHE_TTL_MS, scope="public"),
    "resources/list": CacheHint(ttl_ms=LIST_CACHE_TTL_MS, scope="public"),
    "resources/templates/list": CacheHint(ttl_ms=LIST_CACHE_TTL_MS, scope="public"),
    "prompts/list": CacheHint(ttl_ms=LIST_CACHE_TTL_MS, scope="public"),
    "server/discover": CacheHint(ttl_ms=LIST_CACHE_TTL_MS, scope="public"),
}

# ─────────────────────── Server-Identität (Spec 2026-07-28) ────────────────────
# `name` ist ein Bezeichner (snake_case, maschinenlesbar). Was ein Mensch liest,
# steht in `title`.
SERVER_TITLE = "Schweizer Kulturerbe"

# `instructions` ist das einzige Feld, das `server/discover` neben den
# Capabilities trägt — die moderne Ära hat keinen Handshake, in dem sonst noch
# etwas über diesen Server stünde. Die Spec sagt dazu: nicht wiederholen, was in
# den Tool-Beschreibungen ohnehin steht. Hier steht deshalb, was KEIN einzelnes
# Tool sagen kann — welche Quelle es überhaupt gibt, wann die föderierte Suche
# der quellenspezifischen vorzuziehen ist, und dass jedes Ergebnis eine
# Lizenzpflicht mitführt.
#
# Die Quellen sind hier aufgezählt und nicht aus den `SourceInfo`-Konstanten
# erzeugt: Die stehen erst weiter unten im Modul, nach dem Dekorator-Ziel `mcp`.
# Gegen die Drift, die eine Aufzählung von Hand erzeugt, steht
# `tests/test_registry_manifest.py` — dieselbe Mechanik, die den
# Verzeichniseintrag und den Modul-Docstring hält, in beide Richtungen.
INSTRUCTIONS = """\
Zugang zu fünf offenen Schweizer Kulturerbe-Quellen: SIKART (SIK-ISEA, \
Künstler·innen), Schweizerisches Nationalmuseum (Sammlungsdatensätze), \
Helveticat (Schweizerische Nationalbibliothek), Memobase (Memoriav, \
audiovisuelles Kulturerbe) und Dodis (diplomatische Dokumente).

Es gibt ZWEI quellenübergreifende Einstiege, und sie decken verschiedene \
Quellen ab: `heritage_cross_search` fragt SIKART, Nationalmuseum und \
Helveticat in einem Aufruf ab, `search_heritage` die Gedächtnisinstitutionen \
Memobase und Dodis. Keiner von beiden erreicht die Quellen des anderen. \
Steht die Quelle fest, ist das quellenspezifische Tool genauer — es kennt \
die Filter der jeweiligen API.

`list_heritage_collections` beschreibt ausschliesslich die \
Gedächtnisinstitutionen hinter `search_heritage`, samt den geprüften, aber \
bewusst nicht angebundenen Häusern. Über SIKART, Nationalmuseum und \
Helveticat sagt es nichts; die Tools dafür stehen in `tools/list`.

Jedes Ergebnis führt Quelle und Lizenz mit, und beides gehört in die Antwort \
an die nutzende Person: Die Metadaten sind offen, die Digitalisate und \
Dokumente tragen je Objekt eigene Rechte.

`response_format='json'` liefert die Felder der Quelle strukturiert (mit \
`outputSchema`), `'markdown'` eine kuratierte, teils gekürzte Ansicht für die \
direkte Anzeige. Die beiden sind nicht deckungsgleich — wer vollständige \
Felder braucht, nimmt `json`.\
"""

# `version`, `description` und `website_url` kommen aus den Paket-Metadaten,
# nicht aus Literalen — dieselbe Quelle, die PyPI und den Verzeichniseintrag
# speist.
#
# Ohne `version` meldet dieses SDK den LEEREN String und setzt bewusst nichts
# Eigenes ein (`Server.server_info`: «An unversioned server reports an empty
# version; the SDK never substitutes its own»). Das wog unter `initialize` je
# Verbindung einmal; seit `2026-07-28` stempelt das SDK `serverInfo` in
# `_meta` JEDER Antwort — gemessen am 18.09.2026 an `tools/list`,
# `resources/list`, `prompts/list` und `server/discover`, alle vier mit
# `"version": ""`.
#
# `name` kommt aus `__dist__` und ist kein Literal. Bis zum 20.09.2026 stand
# hier `swiss_cultural_heritage_mcp` — die Schreibweise des Python-Moduls. Als
# Server-Bezeichner gibt es sie sonst nirgends: `server.json` fuehrt
# `io.github.malkreide/swiss-cultural-heritage-mcp` und als PyPI-Namen
# `swiss-cultural-heritage-mcp`, das Konsolen-Skript heisst so, das Repo auch,
# und der User-Agent meldete es schon immer mit Bindestrichen. Gemessen am
# 20.09.2026 landete die abweichende Form auf allen sechs Antwortwegen
# (`tools/list`, `resources/list`, `resources/templates/list`, `prompts/list`,
# `server/discover`, `initialize`) — seit der Aera `2026-07-28` also in `_meta`
# JEDER Antwort, nicht mehr einmal je Verbindung.
mcp = MCPServer(
    __dist__,
    title=SERVER_TITLE,
    description=__summary__,
    instructions=INSTRUCTIONS,
    website_url=__homepage__,
    version=__version__,
    lifespan=lifespan,
    cache_hints=CACHE_HINTS,
)


# ─────────────────────────── Fehler-Maskierung (OBS-002) ───────────────────────
# Die offizielle mcp-SDK (mcp.server.fastmcp) kennt kein `mask_error_details`-Flag
# (das gibt es nur im eigenständigen `fastmcp`-Paket). Stattdessen verpackt sie
# jede Tool-Exception als ``ToolError(f"Error executing tool {name}: {e}")`` und
# leitet den Original-Text an den Client/das LLM weiter.
#
# Erwartete Upstream-Fehler fangen die Tools selbst ab und geben saubere Meldungen
# zurück (siehe ``_handle_error``). Programmierfehler sollen weiterhin als Fehler-
# Ergebnis propagieren (OBS-001) — aber mit einer generischen, internen-frei
# maskierten Meldung. Der vollständige Stacktrace landet nur im Server-Log (stderr).
F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


def _request_log_context(tool: str) -> dict[str, str]:
    """Pro-Aufruf-Kontext fürs Logging (OBS-003): Tool-Name + Request-ID.

    Die Request-ID wird best-effort aus dem MCP-Request gezogen; bei direkten
    Aufrufen ausserhalb eines Requests (z. B. Tests) fehlt sie einfach.
    """
    data = {"tool": tool}
    try:
        data["request_id"] = str(mcp.get_context().request_context.request_id)
    except Exception:
        pass
    return data


def mask_unexpected_errors(fn: F) -> F:
    """Maskiert unerwartete Exceptions: Detail ins Server-Log, generisch an den Client."""
    name = getattr(fn, "__name__", "?")

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        bound = log.bind(tool=name)
        # contextvars sorgen dafür, dass auch tief im Tool-Body emittierte Logs
        # (z. B. aus _handle_error) Tool-Name + Request-ID mittragen.
        with (
            structlog.contextvars.bound_contextvars(**_request_log_context(name)),
            _tool_span(name) as span,
        ):
            bound.info("tool.call")
            try:
                result = await fn(*args, **kwargs)
            except ToolError:
                if span is not None:
                    span.set_attribute("mcp.tool.is_error", True)
                raise
            except Exception as e:
                if span is not None:
                    span.set_attribute("mcp.tool.is_error", True)
                    span.set_attribute("error.type", type(e).__name__)
                bound.error("tool.unexpected_error", error_type=type(e).__name__, exc_info=True)
                raise ToolError(
                    "Interner Fehler bei der Tool-Ausführung. "
                    "Details wurden serverseitig protokolliert."
                ) from None
            if span is not None:
                span.set_attribute("mcp.tool.is_error", _is_error_result(result))
            return result

    return wrapper  # type: ignore[return-value]


# ─────────────────────────── Enum ──────────────────────────────────────────────
class ResponseFormat(StrEnum):
    """Ausgabeformat für Tool-Antworten."""

    MARKDOWN = "markdown"
    JSON = "json"


# ─────────────────────────── Response-Envelope (SDK-002) ───────────────────────
# Konsistenter, typisierter Envelope für alle Such-/Listen-Tools. Im JSON-Modus
# geben die Tools dieses Modell zurück — das offizielle mcp-SDK erzeugt daraus
# echten *structured output* inkl. ``outputSchema``. Im Markdown-Modus rendern die
# Tools eine menschenlesbare Ansicht über denselben Daten (``str``). Der
# Rückgabetyp ist deshalb ``ResultEnvelope | str``.
class SourceInfo(BaseModel):
    """Provenienz und Lizenz einer Datenquelle."""

    name: str
    license: str
    url: str | None = None


class ResultEnvelope(BaseModel):
    """Einheitlicher Response-Envelope für Such-/Listen-Tools."""

    source: SourceInfo | list[SourceInfo] = Field(description="Quelle(n) inkl. Lizenz")
    count: int = Field(description="Anzahl zurückgegebener Einträge")
    total: int | None = Field(default=None, description="Gesamtzahl upstream verfügbar")
    offset: int | None = Field(default=None, description="Paginierungs-Offset")
    has_more: bool = Field(default=False, description="Weitere Ergebnisse verfügbar")
    match_type: Literal["exact", "fuzzy", "none"] = Field(
        default="exact",
        description=(
            "Trefferart (ARCH-003): 'exact' = direkte Suche, 'fuzzy' = gelockerte/"
            "erweiterte Suche nach 0 exakten Treffern, 'none' = keine Treffer"
        ),
    )
    results: list[dict] = Field(default_factory=list, description="Datensätze (quellnah)")
    meta: dict | None = Field(default=None, description="Tool-spezifische Zusatzfelder")


# Quellen-/Lizenz-Konstanten (Provenienz + Lizenz pro Datensatz, CH-004).
# Lizenzangaben spiegeln die im Projekt dokumentierten OGD-Bedingungen wider
# (vgl. heritage://*/overview-Ressourcen). Wo ein Datensatz/Record ein eigenes
# Lizenzfeld trägt (SIKART `NUTZUNGSLIZENZ`, DC `rights`), ist dieses massgeblich
# und wird in den Detailansichten zusätzlich ausgewiesen.
SOURCE_SIKART: Final = SourceInfo(
    name="SIK-ISEA / SIKART", license="CC BY", url="https://www.sik-isea.ch"
)
SOURCE_SNM: Final = SourceInfo(
    name="Schweizerisches Nationalmuseum (opendata.swiss)",
    license="CC BY / CC0 (pro Datensatz)",
    url="https://www.nationalmuseum.ch",
)
SOURCE_NB: Final = SourceInfo(
    # Ohne Protokollangabe: die Quelle hat zwei Zugaenge (SRU fuer die Suche,
    # OAI-PMH fuer Sammlungen und Einzelabruf), und ein Lizenzhinweis, der
    # einen davon nennt, waere fuer die Haelfte der Ergebnisse falsch.
    name="Schweizerische Nationalbibliothek (Helveticat)",
    license="offen / pro Datensatz",
    url="https://www.nb.admin.ch",
)
# Gedächtnisinstitutionen (föderierte Fassade). Für diese Quellen ist die
# Divergenz zwischen Metadaten- und Digitalisat-Lizenz der kritische Punkt:
# die Metadaten sind offen (LOD), die Digitalisate/Dokumente tragen je Objekt
# eigene Rechte. Die pro-Objekt-Rechte werden in den Ergebnissen zusätzlich
# ausgewiesen (Memobase: rightsstatements.org; Dodis: je Dokument).
SOURCE_MEMOBASE: Final = SourceInfo(
    name="Memoriav / Memobase",
    license="Metadaten: offen (Linked Open Data) · Digitalisate: je Rechteinhaber",
    url="https://memobase.ch",
)
SOURCE_DODIS: Final = SourceInfo(
    name="Diplomatische Dokumente der Schweiz (Dodis)",
    license="Metadaten: offen (Zitierpflicht) · Dokumente: je Dokument",
    url="https://dodis.ch",
)


def _attribution(source: SourceInfo | list[SourceInfo]) -> str:
    """Markdown-Attributionsfooter (CH-004).

    Open-Government-Data unter CC BY verlangt die Nennung von Quelle und Lizenz.
    Dieser Footer stellt sicher, dass *jede* Antwort ihre Provenienz mitführt —
    auch dann, wenn einzelne Datensätze aus dem Kontext kopiert werden.
    """
    sources = source if isinstance(source, list) else [source]
    rows = "\n".join(
        f"- {s.name} — Lizenz: {s.license}" + (f" · <{s.url}>" if s.url else "") for s in sources
    )
    return f"\n\n---\n**Datenquelle & Lizenz:**\n{rows}\n"


# Markdown-Hinweis, wenn nur über eine gelockerte (fuzzy) Suche Treffer gefunden
# wurden — damit das LLM weiss, dass es sich um erweiterte und nicht um exakte
# Treffer handelt (ARCH-003).
_FUZZY_NOTE: Final = (
    "> ℹ️ *Keine exakten Treffer — Ergebnisse stammen aus einer gelockerten Suche "
    "(`match_type: fuzzy`). Bitte Relevanz prüfen.*\n"
)


def _no_match(
    source: SourceInfo, response_format: ResponseFormat, hint: str
) -> ResultEnvelope | str:
    """Null-Treffer-Antwort (ARCH-003).

    Im JSON-Modus ein strukturierter Envelope mit ``match_type='none'`` (statt
    eines blanken Strings), im Markdown-Modus der bestehende, handlungsleitende
    Hinweistext.
    """
    if response_format == ResponseFormat.JSON:
        return ResultEnvelope(source=source, count=0, total=0, results=[], match_type="none")
    return hint


# ─────────────────────────── Shared Utilities ──────────────────────────────────
# Tupel der erwarteten Upstream-Fehler. Andere Exceptions (KeyError, TypeError, …)
# sind Programmierfehler und sollen propagieren, damit sie nicht in
# Benutzer-Strings versteckt werden (OBS-001).
ExpectedUpstreamError = (
    httpx.HTTPStatusError,
    httpx.TimeoutException,
    httpx.RequestError,
    ET.ParseError,
    ValueError,
)


class UpstreamSchemaError(ValueError):
    """Die Antwort kam an, sieht aber anders aus, als der Code sie liest.

    Erbt von ``ValueError`` und ist damit automatisch Teil von
    ``ExpectedUpstreamError``: Der Fehler wird als handlungsorientierte Meldung
    gemeldet statt als Programmierfehler zu propagieren — und in den
    Mehrquellen-Werkzeugen fällt nur *diese* Quelle aus, während die anderen
    weiter antworten.
    """


def _ckan_result(data: object, action: str, field: str) -> dict:
    """Den ``result``-Block holen und ``field`` darin bestätigen (FID-006).

    ``data.get("result", {}).get(field, [])`` schrieb jede Strukturänderung in
    eine leere Trefferliste um: Das Werkzeug antwortete «keine Daten gefunden»,
    und für das Modell war das nicht davon zu unterscheiden, dass die Quelle
    nichts hat.

    Bestätigt wird die **Anwesenheit** der Schlüssel, nicht ihr Inhalt —
    ``records: []`` ist eine Aussage der Quelle und bleibt ein normales
    Ergebnis. CKAN liefert ``records`` bzw. ``results`` auch bei null Treffern.
    """
    if not isinstance(data, dict):
        raise UpstreamSchemaError(
            f"CKAN `{action}`: Antwort ist {type(data).__name__} und kein Objekt."
        )
    if "result" not in data:
        raise UpstreamSchemaError(
            f"CKAN `{action}`: Antwort ohne `result`. Vorhandene Schlüssel: "
            f"{sorted(data)}. Das ist keine Leermenge — die Struktur der Quelle "
            "hat sich geändert."
        )
    result = data["result"]
    if not isinstance(result, dict):
        raise UpstreamSchemaError(
            f"CKAN `{action}`: `result` ist {type(result).__name__} und kein Objekt."
        )
    if field not in result:
        raise UpstreamSchemaError(
            f"CKAN `{action}`: `result` ohne `{field}`. Vorhandene Schlüssel: "
            f"{sorted(result)}. CKAN liefert `{field}` auch bei null Treffern — "
            "dies ist keine leere Suche."
        )
    return result


def _assert_allowed(url: str) -> None:
    """Egress-Guard: nur HTTPS und nur Hosts aus der statischen Allow-List.

    - SEC-021: Host muss in ``ALLOWED_HOSTS`` sein (greift via ``_http_get`` auch
      auf jedem Redirect-Hop).
    - SEC-004: zusätzlich HTTPS erzwingen (Defense-in-Depth) — blockiert u. a.
      einen Redirect-Downgrade auf ``http://`` oder ein ``file://``-Schema, selbst
      wenn der Host erlaubt wäre.
    """
    parsed = httpx.URL(url)
    if parsed.scheme != "https":
        raise ValueError(f"Nur HTTPS erlaubt, nicht: {parsed.scheme or '(leer)'}")
    if parsed.host not in ALLOWED_HOSTS:
        raise ValueError(f"Host nicht in Allow-List: {parsed.host}")


async def _http_get(
    url: str, params: dict | None = None, headers: dict | None = None
) -> httpx.Response:
    """HTTP-GET über den geteilten Client, mit Egress-Allow-List.

    Redirects werden manuell verfolgt, damit die Allow-List (SEC-021) bei
    *jedem* Hop greift. Automatisches ``follow_redirects`` würde nur die
    Start-URL prüfen und so ein SSRF-Schlupfloch über einen Redirect öffnen.

    ``headers`` erlaubt Quell-spezifische Header (z. B. Content-Negotiation:
    Memobase liefert nur mit ``Accept: application/ld+json`` JSON-LD statt der
    HTML-App). Die Header werden auf jedem Redirect-Hop mitgesendet.
    """
    _assert_allowed(url)
    client = _get_http_client()
    resp = await client.get(url, params=params, headers=headers)
    for _ in range(MAX_REDIRECTS):
        if not resp.is_redirect:
            break
        location = resp.headers.get("location")
        if not location:
            break
        next_url = str(resp.url.join(location))
        _assert_allowed(next_url)
        await resp.aclose()
        resp = await client.get(next_url, headers=headers)
    return resp


async def _http_post(
    url: str, json_body: dict | list | None = None, headers: dict | None = None
) -> httpx.Response:
    """HTTP-POST (JSON) über den geteilten Client, mit Egress-Allow-List.

    Wird für die Dodis-Solr-Suche gebraucht (``POST /api/solr/query``). Anders
    als GET folgen wir hier bewusst *keinem* Redirect — ein POST, der umgeleitet
    wird, ist ein Fehlersignal und soll nicht still auf eine andere URL wandern.
    """
    _assert_allowed(url)
    client = _get_http_client()
    return await client.post(url, json=json_body, headers=headers)


# Retry mit exponentiellem Backoff (Resilienz-Leitplanke). Eigene Indirektion
# für das Sleep, damit Tests den Backoff auf 0 setzen können, ohne echte Wartezeit.
async def _retry_sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


RETRY_AFTER_STATUSES: Final[frozenset[int]] = frozenset({429, 503})


class UpstreamUnavailableError(Exception):
    """Kein Versuch unternommen — das Budget war vor dem ersten schon weg.

    Bewusst ein eigener Typ und kein ``RuntimeError``: Darauf lässt sich
    verzweigen, und ein nacktes ``RuntimeError`` liesse sich nicht von einem
    Bug in diesem Server selbst unterscheiden. Wird nur geworfen, wenn es gar
    keine Ursprungs-Exception zum Durchreichen gibt.
    """


class UpstreamTimeoutError(httpx.TimeoutException):
    """Die Quelle hat innerhalb der Wanduhr von ``_fetch_with_retry`` nicht geantwortet.

    Die Wanduhr ist ein ``asyncio.timeout``, und das wirft das eingebaute
    ``TimeoutError`` — eine Klasse, die mit ``httpx.TimeoutException`` nichts zu
    tun hat und deshalb nicht in ``ExpectedUpstreamError`` steht. Bis zum
    22.11.2026 lief sie roh durch: Eine hängende Quelle erreichte den Client als
    «Interner Fehler bei der Tool-Ausführung», also als Bug in diesem Server,
    und nicht als Zeitüberschreitung, die sie war.

    Als Unterklasse von ``httpx.TimeoutException`` gilt sie überall, wo ein
    httpx-Timeout schon richtig behandelt wird: ``ExpectedUpstreamError``, die
    Meldung in ``_handle_error``, die Fehlerblöcke der Quersuche. Und anders als
    ein httpx-Timeout trägt sie eine Meldung — ``str()`` ist nie leer.
    """


def parse_retry_after(resp: httpx.Response | None) -> float | None:
    """Sekunden laut ``Retry-After`` der Antwort, oder ``None``.

    RFC 9110 §10.2.3 erlaubt zwei Formen — Sekundenzahl (``120``) und
    HTTP-Datum (``Wed, 21 Oct 2026 07:28:00 GMT``). Beide kommen in freier
    Wildbahn vor, also werden beide gelesen. Alles Unlesbare ergibt ``None``,
    und der Aufrufer fällt auf die eigene Kurve zurück: Ein kaputter Header darf
    kein Absturz auf dem Fehlerpfad werden — dem einen Pfad, auf dem es ohnehin
    schon schlecht läuft.
    """
    if resp is None or resp.status_code not in RETRY_AFTER_STATUSES:
        return None
    raw = (resp.headers.get("retry-after") or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return float(raw)
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:  # RFC-9110-Daten sind GMT; naiv heisst UTC
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def compute_delay(attempt: int, last_error: Exception | None) -> float:
    """Wartezeit vor ``attempt`` (1-basiert für den ersten Retry).

    Die Angabe der Quelle schlägt die eigene Schätzung: Ein ``Retry-After`` auf
    429 oder 503 gewinnt gegen die exponentielle Kurve. Alles wird gestreut und
    danach gedeckelt.

    Der Deckel umschliesst den Jitter und nicht umgekehrt. ``min(deckel, base) *
    jitter`` und ``min(deckel, base * jitter)`` enthalten beide einen Deckel und
    einen Jitter — beschränkt ist nur das zweite: Ein auf 20s gedeckelter Wert
    mal 1.5 landet bei 30s, und die Konstante behauptete eine Schranke, die sie
    nicht hält.
    """
    hinted = parse_retry_after(getattr(last_error, "response", None))
    if hinted is not None:
        return min(
            hinted * (1.0 + random.random() * settings.retry_after_jitter),
            settings.retry_max_delay,
        )
    spread = settings.retry_jitter_spread
    return min(
        settings.retry_backoff_base
        * (2 ** (attempt - 1))
        * (1.0 - spread + random.random() * 2 * spread),
        settings.retry_max_delay,
    )


async def _fetch_with_retry(
    make_request: Callable[[], Awaitable[httpx.Response]],
) -> httpx.Response:
    """Führt einen Request mit Retry aus und ruft ``raise_for_status`` auf.

    Wiederholt bei 5xx, 429 und Netzwerk-/Timeout-Fehlern, bis entweder
    ``settings.retry_attempts`` Versuche verbraucht sind ODER
    ``settings.retry_total_budget`` Sekunden vergangen sind — je nachdem, was
    zuerst eintritt. Die Wartezeit kommt aus ``compute_delay``: ein
    ``Retry-After`` der Quelle, sonst die gestreute exponentielle Kurve, in
    jedem Fall gedeckelt.

    Jeder einzelne Versuch endet spätestens nach
    ``settings.retry_attempt_timeout`` Sekunden; eine hängende Anfrage wird
    abgebrochen und wiederholt, solange das Budget reicht. Läuft die Uhr ab,
    kommt ein ``UpstreamTimeoutError`` — ein ``httpx.TimeoutException`` und
    damit ein erwarteter Upstream-Fehler, kein «Interner Fehler».

    4xx (ausser 429) werden sofort durchgereicht — ein Client-Fehler wird durch
    Wiederholen nicht besser.
    """
    last_error: Exception | None = None
    deadline = time.monotonic() + settings.retry_total_budget
    attempts = 0

    for attempt in range(max(1, settings.retry_attempts)):
        if attempt:
            delay = compute_delay(attempt, last_error)
            # Eine Wartezeit, die das Budget überdauert, wartet für niemanden:
            # Der Aufrufende hat aufgegeben, bevor sie endet. Dann lieber Schluss.
            if delay >= deadline - time.monotonic():
                break
            await _retry_sleep(delay)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        attempts += 1
        # Der Versuch bekommt seinen eigenen Deckel, nicht das Restbudget. Sonst
        # verbraucht eine hängende Anfrage alles, und die Wiederholung, die sie
        # hätte retten können, findet nie statt.
        window = min(remaining, settings.retry_attempt_timeout)
        try:
            # httpx begrenzt pro Operation, und sein Read-Timeout beginnt mit
            # jedem Chunk von vorn — eine langsam tröpfelnde Antwort überdauert
            # jede Einzelschranke, ohne dass ein Read abläuft. `asyncio.timeout`
            # ist die Wanduhr, die das Budget wirklich zusagt.
            async with asyncio.timeout(window):
                resp = await make_request()
                resp.raise_for_status()
                return resp
        except TimeoutError:
            last_error = UpstreamTimeoutError(
                f"Keine Antwort innerhalb von {window:g}s (Versuch {attempts})."
            )
            if window >= remaining:  # Budget weg, nicht bloss dieser Versuch
                break
        except httpx.HTTPStatusError as e:
            last_error = e
            code = e.response.status_code
            if not (code == 429 or 500 <= code < 600):
                raise
        except (httpx.TimeoutException, httpx.RequestError) as e:
            last_error = e

    if last_error is None:
        raise UpstreamUnavailableError(
            f"Kein Versuch unternommen: Das Budget von "
            f"{settings.retry_total_budget:g}s war schon aufgebraucht."
        )
    # Durchgereicht, nicht verpackt — das war hier schon richtig. Der Aufrufende
    # behält Typ und ``.response``; ein Wrapper nähme beides weg und würde bei
    # ``httpx.ConnectTimeout``, ``ReadTimeout`` und ``ConnectError`` ein LEERES
    # ``str()`` interpolieren, also genau bei den Fehlern, die ein echter
    # Ausfall produziert.
    log.warning(
        "upstream_unreachable",
        attempts=attempts,
        limit="attempts" if attempts >= max(1, settings.retry_attempts) else "time_budget",
        error_type=type(last_error).__name__,
    )
    raise last_error


def _handle_error(e: Exception) -> str:
    """Einheitliche, handlungsorientierte Fehlermeldungen (auf Deutsch)."""
    # Strukturierte Warnung für jeden Upstream-Fehler (OBS-003) — nur Fehlerklasse
    # und HTTP-Status, keine Payloads. Tool-Name/Request-ID kommen via contextvars.
    log.warning(
        "upstream.error",
        error_kind=type(e).__name__,
        status=getattr(getattr(e, "response", None), "status_code", None),
    )
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code == 404:
            return "Fehler: Ressource nicht gefunden. Bitte ID oder Parameter prüfen."
        if code == 429:
            return "Fehler: Rate-Limit erreicht. Bitte kurz warten und erneut versuchen."
        if code in (503, 502):
            return "Fehler: Dienst vorübergehend nicht verfügbar. Bitte erneut versuchen."
        return f"Fehler: API-Anfrage fehlgeschlagen (HTTP {code})."
    if isinstance(e, httpx.TimeoutException):
        return "Fehler: Zeitüberschreitung. Der Dienst antwortet nicht. Bitte erneut versuchen."
    if isinstance(e, ET.ParseError):
        return "Fehler: XML-Antwort konnte nicht verarbeitet werden. Möglicherweise vorübergehend."
    if isinstance(e, ValueError):
        return f"Fehler: {e}"
    if isinstance(e, httpx.RequestError):
        return f"Fehler: Netzwerkfehler ({type(e).__name__}): {e}"
    return f"Fehler: Unerwarteter Fehler ({type(e).__name__}): {e}"


def _raise_tool_error(e: Exception) -> NoReturn:
    """Behandelten Upstream-Fehler als *isError*-Tool-Ergebnis melden (OBS-001).

    ``_handle_error`` baut die handlungsorientierte deutsche Meldung (und loggt
    strukturiert); diese wird als ``ToolError`` geworfen. ``mask_unexpected_errors``
    reicht ``ToolError`` unverändert durch, und das MCP-SDK verpackt sie in ein
    ``CallToolResult`` mit ``isError: true`` — so unterscheidet der Client einen
    Fehler von einem normalen (leeren) Ergebnis, statt eine «Fehler: …»-Zeichen-
    kette wie Inhalt zu lesen.
    """
    raise ToolError(_handle_error(e))


class OaiError(ValueError):
    """Die OAI-Schnittstelle hat die Anfrage abgelehnt.

    OAI-PMH meldet Fehler *im Rumpf* und mit HTTP 200: ein `<error code="…">`
    statt einer Trefferliste. Ohne Erkennung parst man null Records und meldet
    «keine Publikationen gefunden» — ein Ausfall in der Form eines gueltigen
    Negativbefunds, den ein Modell nicht unterscheiden kann.

    Erbt von ``ValueError`` und ist damit automatisch Teil von
    ``ExpectedUpstreamError`` — genau wie ``UpstreamSchemaError``. Die
    Einzelquellen-Werkzeuge melden ihn als handlungsorientierten Fehler, und in
    ``heritage_cross_search`` faellt nur *diese* Quelle aus, waehrend die
    anderen weiter antworten.
    """


class SruError(ValueError):
    """Der SRU-Endpunkt hat die Abfrage abgelehnt.

    Wie OAI-PMH meldet SRU im Rumpf und mit HTTP 200 — ein
    `<diag:diagnostic>` statt einer Trefferliste. Erbt aus demselben Grund von
    ``ValueError`` wie ``OaiError``: in ``heritage_cross_search`` soll nur
    *diese* Quelle ausfallen, nicht die ganze foederierte Suche.
    """


def _raise_if_oai_error(xml_text: str) -> None:
    """Wirft `OaiError`, wenn die Antwort ein `<error>`-Element traegt.

    Genau so blieb unbemerkt, dass `heritage_search_helveticat` seine Anfrage
    ohne das verlangte `set` und mit einem nicht publizierten
    `metadataPrefix` stellte: die Quelle antwortete mit
    `<error code="badArgument">The request is missing required set argument</error>`
    beziehungsweise `noRecordsMatch`, und das Werkzeug las beides als leere
    Trefferliste.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return
    fehler = root.find("oai:error", OAI_NS)
    if fehler is None:
        return
    code = fehler.get("code", "unbekannt")
    raise OaiError(
        f"Die OAI-Schnittstelle hat die Anfrage abgelehnt (code={code}): "
        f"{(fehler.text or '').strip() or 'ohne Begruendung'}. "
        "Das ist KEIN leeres Ergebnis — es wurde nichts durchsucht."
    )


def _ein_wert(wert: Any) -> str:
    """Ein Feld als EIN String — der erste Eintrag, wenn es eine Liste ist.

    Dublin Core erlaubt jedes Element mehrfach, und die Nationalbibliothek
    nutzt das: `['[2010]', '2010']` fuer ein Erscheinungsjahr ist der
    Normalfall, nicht die Ausnahme. Wer hier `str()` nimmt, schreibt die
    Python-Repraesentation der Liste in die Antwort.
    """
    if isinstance(wert, list):
        return str(wert[0]) if wert else ""
    return str(wert) if wert else ""


# Der Normdaten-Apparat, den Alma an Personen- und Koerperschaftsnamen haengt:
# «Peter, Matthias 1961- (DE-588)124364993 gnd aut». Das ist die GND-Nummer,
# ihre Herkunft und ein MARC-Relator-Code — fuer eine Anzeige Rauschen, das
# den Namen unlesbar macht. Der OAI/MARC-Zweig liefert die Namen sauber, der
# SRU/DC-Zweig nicht; ohne diesen Schnitt saehe dasselbe Werkzeug je nach
# Zugang anders aus.
#
# Geschnitten wird nur, was als Apparat erkennbar ist: eine Klammer-ID der
# Form `(DE-…)` samt allem danach, und andernfalls ein abschliessender
# Relator-Code aus der geschlossenen MARC-Liste. Ein Name wird dadurch nie
# gekuerzt. Wer die Normnummern braucht, holt ueber `mms_id` den vollen
# MARC-Satz mit `heritage_get_publication`.
_NORMDATEN_SCHWANZ: Final = re.compile(r"\s*\(DE-\d+\).*$")
_RELATOR_CODES: Final[frozenset[str]] = frozenset(
    {
        "aut", "pbl", "edt", "ctb", "ill", "trl", "cmp", "prf", "nrt", "art",
        "aui", "cre", "dir", "hnr", "own", "sng", "spk", "ive", "ivr", "rcp",
    }
)  # fmt: skip


def _ohne_normdaten(wert: str) -> str:
    """Entfernt GND-Nummer und Relator-Code aus einem Namensfeld."""
    wert = _NORMDATEN_SCHWANZ.sub("", wert).strip()
    teile = wert.split()
    while len(teile) > 1 and teile[-1].lower() in _RELATOR_CODES:
        teile.pop()
    return " ".join(teile)


def _add_feld(rec: dict, key: str, val: str) -> None:
    """Haengt einen Wert an — str beim ersten, Liste ab dem zweiten.

    Diese Form erwarten beide Renderer (`heritage_search_helveticat`,
    `heritage_get_publication`): sie pruefen ``isinstance(val, list)``. Sie ist
    hier in eine Funktion gezogen, weil jetzt drei Parser sie erzeugen —
    Dublin Core, MARCXML und SRU — und drei Kopien derselben sechs Zeilen
    genau dann auseinanderlaufen, wenn es niemand bemerkt.
    """
    val = val.strip()
    if not val:
        return
    if key not in rec:
        rec[key] = val
        return
    vorhanden = rec[key]
    if isinstance(vorhanden, list):
        vorhanden.append(val)
    else:
        rec[key] = [vorhanden, val]


# MARC21 → dieselben Schluessel, die der Dublin-Core-Zweig erzeugt. Je Eintrag:
# (MARC-Tag, Unterfelder, Zielschluessel). Die Unterfelder EINES Datenfelds
# werden mit Leerzeichen verbunden (245 $a + $b sind ein Titel); jedes weitere
# Vorkommen desselben Tags ist ein eigener Wert.
#
# Die Abbildung ist an zwei MARCXML-Records im Volltext und neun DC-Records in
# den Feldnamen beurteilt (20.09.2026) — genug fuer die Feldauswahl, keine
# Zusicherung ueber alle Materialarten des Hauses.
_MARC_MAP: Final[tuple[tuple[str, tuple[str, ...], str], ...]] = (
    ("245", ("a", "b"), "title"),
    ("100", ("a", "d"), "creator"),
    ("110", ("a",), "creator"),
    ("111", ("a",), "creator"),
    ("700", ("a", "d"), "contributor"),
    ("710", ("a",), "contributor"),
    ("711", ("a",), "contributor"),
    ("260", ("a", "b"), "publisher"),
    ("264", ("a", "b"), "publisher"),
    ("260", ("c",), "date"),
    ("264", ("c",), "date"),
    ("336", ("a",), "type"),
    ("655", ("a",), "type"),
    ("300", ("a", "c"), "format"),
    ("041", ("a",), "language"),
    ("600", ("a", "d"), "subject"),
    ("610", ("a",), "subject"),
    ("650", ("a",), "subject"),
    ("651", ("a",), "subject"),
    ("653", ("a",), "subject"),
    ("500", ("a",), "description"),
    ("520", ("a",), "description"),
    ("506", ("a",), "rights"),
    ("540", ("a",), "rights"),
    ("490", ("a",), "relation"),
    ("830", ("a",), "relation"),
    ("024", ("a",), "identifier"),
    ("020", ("a",), "identifier"),
    ("022", ("a",), "identifier"),
)


def _marc_in_dict(marc_el, rec: dict) -> None:
    """Traegt ein MARCXML-`<record>` in die Dublin-Core-Schluessel ein."""
    for tag, unterfelder, ziel in _MARC_MAP:
        for feld in marc_el.findall(f'marc:datafield[@tag="{tag}"]', MARC_NS):
            teile = [
                (sub.text or "").strip()
                for code in unterfelder
                for sub in feld.findall(f'marc:subfield[@code="{code}"]', MARC_NS)
                if (sub.text or "").strip()
            ]
            if teile:
                _add_feld(rec, ziel, " ".join(teile))


def _parse_oai_records(xml_text: str) -> list[dict]:
    """Parsed eine OAI-PMH-`ListRecords`/`GetRecord`-Antwort in Dicts.

    Bewusst formatunabhaengig: Welches Metadatenformat im `<metadata>`-Element
    steht, haengt bei dieser Quelle vom Set ab (siehe `NB_PREFIX_BY_SET`) —
    `marc21` fuer 66 der 68 Sets, `oai_dc` fuer `RFN`, `oai_qdc` fuer `RFN2`.
    Ein auf `oai_dc:dc` fest verdrahteter Zugriff fand in den ersten beiden
    Faellen nichts und lieferte Records ohne ein einziges Feld — sichtbar erst
    als «Ohne Titel» in der Ausgabe, nicht als Fehler.

    Deshalb wird das Kindelement von `<metadata>` genommen, wie es kommt: liegt
    es im MARCXML-Namensraum, liest `_marc_in_dict`; sonst gelten seine Kinder
    als Dublin-Core-artig und ihr Tag ohne Namensraum als Feldname. Das traegt
    `oai_dc` und `oai_qdc` mit demselben Code.
    """
    _raise_if_oai_error(xml_text)
    root = ET.fromstring(xml_text)
    records = []
    for record in root.findall(".//oai:record", OAI_NS):
        header = record.find("oai:header", OAI_NS)
        if header is not None and header.get("status") == "deleted":
            continue
        identifier_el = record.find("oai:header/oai:identifier", OAI_NS)
        datestamp_el = record.find("oai:header/oai:datestamp", OAI_NS)
        metadata_el = record.find("oai:metadata", OAI_NS)

        rec: dict = {
            "oai_identifier": identifier_el.text if identifier_el is not None else "",
            "datestamp": datestamp_el.text if datestamp_el is not None else "",
        }
        sets = [s.text for s in record.findall("oai:header/oai:setSpec", OAI_NS) if s.text]
        if sets:
            rec["sets"] = sets

        inhalt = next(iter(metadata_el), None) if metadata_el is not None else None
        if inhalt is not None:
            if inhalt.tag == f"{{{MARC_NS['marc']}}}record":
                _marc_in_dict(inhalt, rec)
            else:
                for child in inhalt:
                    _add_feld(rec, child.tag.split("}")[-1], child.text or "")

        records.append(rec)
    return records


def _extract_resumption_token(xml_text: str) -> str | None:
    """Extrahiert OAI-PMH Resumption Token für Paginierung."""
    root = ET.fromstring(xml_text)
    token_el = root.find(".//oai:resumptionToken", OAI_NS)
    if token_el is not None and token_el.text and token_el.text.strip():
        return token_el.text.strip()
    return None


# ─────────────────────────── SRU (Volltextsuche NB) ───────────────────────────
# Die Indexe, die dieser Server in eine CQL-Abfrage einsetzen darf. Eine
# Whitelist und keine Durchreiche, aus einem gemessenen Grund:
#
#     alma.title="Volksschule"    →      960 Treffer
#     dc.title="Volksschule"      →  2'244'233 Treffer  (der ganze Katalog)
#     alma.unknown_index="x"      →  2'244'233 Treffer
#
# Ein unbekannter Index ergibt HTTP 200, kein `diagnostic` und den gesamten
# Bestand — eine stille Falschantwort in der Form eines sehr guten Ergebnisses.
# `dc.` ist dabei der naheliegende Tippfehler, weil daneben `recordSchema=dc`
# steht. Was hier nicht aufgefuehrt ist, geht deshalb nicht hinaus.
# (Gemessen 20.09.2026; der Endpunkt fuehrt 327 Indexe, hier stehen die, die
# die Werkzeuge brauchen.)
_SRU_INDEXES: Final[frozenset[str]] = frozenset(
    {"all_for_ui", "title", "creator", "subjects", "main_pub_date", "mms_id"}
)

# Serverseitiger Deckel, aus `operation=explain`:
# `<setting type="maximumRecords">50</setting>`. Eine Anfrage mit 100 oder 200
# liefert trotzdem 50 — ohne Warnung und ohne `diagnostic`. Der Deckel steht
# hier, damit eine stille Kuerzung nicht als Trefferzahl gelesen wird.
SRU_MAX_RECORDS: Final = 50


def _cql_term(index: str, term: str, relation: str = "=") -> str:
    """Baut einen CQL-Ausdruck aus geprueftem Index und maskiertem Begriff.

    Der Index kommt aus `_SRU_INDEXES` und nie aus der Eingabe; der Begriff
    wird maskiert, damit ein Anfuehrungszeichen darin die Abfrage nicht
    verlaesst und zu einem zweiten Kriterium wird.
    """
    if index not in _SRU_INDEXES:
        raise ValueError(f"Unbekannter SRU-Index: {index!r}")
    sauber = term.replace("\\", "\\\\").replace('"', '\\"')
    return f'alma.{index}{relation}"{sauber}"'


def _parse_sru_records(xml_text: str) -> tuple[list[dict], int]:
    """Parsed eine SRU-`searchRetrieve`-Antwort (`recordSchema=dc`).

    Gibt (Records, Gesamtzahl) zurueck. Die Gesamtzahl stammt aus
    `<numberOfRecords>` und ist die erste ehrliche Angabe, die dieser Server
    zur Nationalbibliothek machen kann — OAI-PMH nennt keine.

    Die Records tragen dieselben Schluessel wie der OAI-Zweig, und der
    Identifier wird in die OAI-Form gebracht: SRU gibt `<recordIdentifier>`
    (die Alma-MMS-ID) aus, `heritage_get_publication` erwartet
    `oai:helveticat.nb.admin.ch:<mms_id>`. Geprueft am 20.09.2026 als
    Roundtrip — die so gebaute ID beantwortet `GetRecord`.
    """
    root = ET.fromstring(xml_text)
    diagnose = root.find(".//diag:diagnostic", SRW_NS)
    if diagnose is not None:
        code = (diagnose.findtext("diag:uri", "", SRW_NS) or "").strip()
        text = (diagnose.findtext("diag:message", "", SRW_NS) or "").strip()
        raise SruError(
            f"Die SRU-Schnittstelle hat die Abfrage abgelehnt (uri={code or 'unbekannt'}): "
            f"{text or 'ohne Begruendung'}. "
            "Das ist KEIN leeres Ergebnis — es wurde nichts durchsucht."
        )

    total = int((root.findtext("srw:numberOfRecords", "0", SRW_NS) or "0").strip() or 0)
    records: list[dict] = []
    for record in root.findall(".//srw:record", SRW_NS):
        rec: dict = {}
        mms = (record.findtext("srw:recordIdentifier", "", SRW_NS) or "").strip()
        if mms:
            rec["oai_identifier"] = f"oai:helveticat.nb.admin.ch:{mms}"
            rec["mms_id"] = mms
        daten = record.find("srw:recordData", SRW_NS)
        inhalt = next(iter(daten), None) if daten is not None else None
        if inhalt is not None:
            for child in inhalt:
                feld = child.tag.split("}")[-1]
                text = child.text or ""
                if feld in ("creator", "contributor", "publisher"):
                    text = _ohne_normdaten(text)
                _add_feld(rec, feld, text)
        # Alma fuellt `dc:creator` in dieser Ansicht nicht: MARC 100/110/700/710
        # landen gemeinsam in `dc:contributor`. In allen neun am 20.09.2026
        # geprueften Records war `dc:creator` leer. Ohne diesen Rueckgriff
        # verschwiege die Markdown-Ansicht — sie liest `creator` — JEDE
        # Autorenangabe, und zwar lautlos.
        if "creator" not in rec and "contributor" in rec:
            rec["creator"] = rec["contributor"]
        records.append(rec)
    return records, total


async def _sru_suche(
    term: str, limit: int, index: str = "all_for_ui", relation: str = "="
) -> tuple[list[dict], int]:
    """Serverseitige Volltextsuche in Helveticat ueber SRU."""
    resp = await _fetch_with_retry(
        lambda: _http_get(
            NB_SRU,
            params={
                "version": "1.2",
                "operation": "searchRetrieve",
                "recordSchema": "dc",
                "query": _cql_term(index, term, relation),
                "maximumRecords": str(min(limit, SRU_MAX_RECORDS)),
            },
        )
    )
    return _parse_sru_records(resp.text)


def _normalize_ckan_title(title) -> str:
    """Normalisiert CKAN-Titel (dict mit Sprachschlüsseln oder String)."""
    if isinstance(title, dict):
        return (
            title.get("de") or title.get("fr") or title.get("en") or next(iter(title.values()), "—")
        )
    return str(title) if title else "—"


# ══════════════════════════════════════════════════════════════════════════════
#  MODUL 1 — SIK-ISEA / SIKART  (Schweizerisches Institut für Kunstwissenschaft)
# ══════════════════════════════════════════════════════════════════════════════
# Datenquelle: SIKART-Künstlerdaten (~17'000 Einträge) als DataStore-Ressource
# auf opendata.swiss. Abfrage über die CKAN-DataStore-API (datastore_search) mit
# serverseitiger Volltextsuche und Paginierung.


# Spaltennamen am 31.12.2026 an der Live-Antwort abgelesen. Bis mindestens zum
# 20.09.2026 (alte Aufzeichnung) hiess die Nummer `HAUPTNR`, der Name stand in
# `NAME`/`VORNAME`, der Link in `SIKART_LINK`.
SIKART_ID_FIELD: Final[str] = "ID"

_KANTONE: Final[frozenset[str]] = frozenset(
    "AG AI AR BE BL BS FR GE GL GR JU LU NE NW OW SG SH SO SZ TG TI UR VD VS ZG ZH".split()
)


def _sikart_records(data: dict) -> tuple[list[dict], int]:
    """Liest Records und Gesamtzahl und prüft, ob die Schlüsselspalte noch da ist.

    Der Spaltenwechsel vom Herbst 2026 fiel an der Suche nicht auf: Sie
    antwortete weiter ohne Fehler, nur stand bei jeder Person «(Unbekannt)» und
    als ID «—». Eine fehlende Schlüsselspalte ist deshalb ein Fehler der Quelle
    und kein Eintrag ohne Nummer.
    """
    result = _ckan_result(data, "datastore_search", "records")
    records = result["records"]
    if records and SIKART_ID_FIELD not in records[0]:
        raise UpstreamSchemaError(
            f"SIKART-Datensatz ohne Spalte «{SIKART_ID_FIELD}» — die Quelle hat ihr "
            f"Schema geändert. Vorhanden: {', '.join(sorted(records[0]))}"
        )
    return records, result.get("total", len(records))


def _artist_full_name(rec: dict) -> str:
    """Name eines SIKART-Records, «Vorname Nachname»."""
    full = (rec.get("VORNAME_NACHNAME") or "").strip()
    return full or (rec.get("NACHNAME_VORNAME") or "").strip() or "(Unbekannt)"


def _artist_lifespan(rec: dict) -> str:
    """Liefert eine Lebensdaten-Zeile aus einem SIKART-Record."""
    lebensdaten = (rec.get("LEBENSDATEN") or "").strip()
    if lebensdaten:
        return lebensdaten
    start = (rec.get("STARTDATUM") or "").strip()
    end = (rec.get("ENDDATUM") or "").strip()
    if start or end:
        return f"{start or '?'}–{end or '?'}"
    return ""


def _artist_canton(rec: dict) -> str:
    """Kantonskürzel aus «Davos (GR)»; Ausland («Paris (FRA)») ergibt nichts."""
    for field in ("STARTORT", "ENDORT"):
        match = re.search(r"\(([A-Z]{2})\)\s*$", rec.get(field) or "")
        if match and match.group(1) in _KANTONE:
            return match.group(1)
    return ""


def _artist_links(rec: dict) -> str:
    """Links eines SIKART-Records auf einer Zeile; leere Felder fallen weg.

    Die Quelle liefert Wikidata, GND und HLS (Historisches Lexikon der Schweiz)
    als volle URLs. Es wird nichts nachgeschlagen und nichts ergänzt.
    """
    links = []
    for field, label in (
        ("PERMALINK", "SIKART-Eintrag"),
        ("WIKIDATA", "Wikidata"),
        ("GND", "GND"),
        ("HLS", "HLS"),
    ):
        url = (rec.get(field) or "").strip()
        if url:
            links.append(f"[{label}]({url})")
    return " · ".join(links)


class ArtistSearchInput(BaseModel):
    """Input für die SIKART-Künstler·innen-Suche."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    query: str | None = Field(
        default=None,
        max_length=200,
        description="Name, Beruf oder Stichwort (z. B. 'Hodler', 'Bildhauer', 'Taeuber-Arp')",
    )
    region: str | None = Field(
        default=None,
        max_length=100,
        description="Geburts-/Sterbeort oder Kanton (z. B. 'Basel', 'Genf', 'BE', 'Zürich')",
    )
    limit: int = Field(
        default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max. Ergebnisse (1–100)"
    )
    offset: int = Field(default=0, ge=0, description="Offset für Paginierung")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)

    @field_validator("query", "region")
    @classmethod
    def not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("Darf nicht leer sein.")
        return v


@mcp.tool(
    name="heritage_search_artists",
    annotations={
        "title": "Schweizer Künstler·innen suchen (SIKART)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_search_artists(params: ArtistSearchInput) -> ResultEnvelope | str:
    """Sucht Schweizer Künstler·innen in den SIKART-Daten (~17'000 Einträge).

    SIKART (Lexikon zur Kunst in der Schweiz, herausgegeben vom Schweizerischen
    Institut für Kunstwissenschaft SIK-ISEA) dokumentiert historische und
    zeitgenössische Kunstschaffende mit biografischen Grunddaten. Die Suche läuft
    als CKAN-DataStore-Volltextsuche über alle Felder; mehrere Begriffe werden
    UND-verknüpft. Liefert die exakte Suche keine Treffer, wird automatisch
    breiter mit dem spezifischsten Begriff gesucht und das Resultat als
    `match_type: fuzzy` markiert (ARCH-003); bleibt es leer, `match_type: none`.

    Args:
        params (ArtistSearchInput):
            - query (str | None):  Name, Beruf oder Stichwort (z. B. 'Hodler')
            - region (str | None): Geburts-/Sterbeort oder Kanton (z. B. 'Basel')
            - limit (int):         Max. Ergebnisse (Standard: 20)
            - offset (int):        Paginierungs-Offset
            - response_format:     'markdown' oder 'json'

    Returns:
        str: Liste gefundener Künstler·innen mit Name, Lebensdaten, Kanton, Kurzbiografie.
    """
    try:

        async def _query(q: str | None) -> tuple[list[dict], int]:
            api_params: dict = {
                "resource_id": SIKART_RESOURCE_ID,
                "limit": params.limit,
                "offset": params.offset,
            }
            if q:
                api_params["q"] = q
            resp = await _fetch_with_retry(
                lambda: _http_get(f"{CKAN_API}/datastore_search", params=api_params)
            )
            data = resp.json()
            if not data.get("success"):
                raise ValueError("CKAN-DataStore-Anfrage fehlgeschlagen.")
            return _sikart_records(data)

        q_terms = [t for t in (params.query, params.region) if t]
        records, total = await _query(" ".join(q_terms) if q_terms else None)
        match_type: Literal["exact", "fuzzy", "none"] = "exact"

        # Fuzzy-Retry (ARCH-003): bei 0 Treffern und mehreren Begriffen breiter
        # mit dem spezifischsten (längsten) Begriff suchen.
        if not records and len(q_terms) >= 2:
            records, total = await _query(max(q_terms, key=len))
            if records:
                match_type = "fuzzy"

        if not records:
            return _no_match(
                SOURCE_SIKART,
                params.response_format,
                "Keine Künstler·innen gefunden für die angegebenen Suchkriterien.",
            )

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(
                source=SOURCE_SIKART,
                count=len(records),
                total=total,
                offset=params.offset,
                has_more=(params.offset + len(records)) < total,
                results=records,
                match_type=match_type,
            )

        filters = []
        if params.query:
            filters.append(f"Stichwort: *{params.query}*")
        if params.region:
            filters.append(f"Ort/Kanton: *{params.region}*")

        lines = ["# SIKART — Schweizer Künstler·innen-Suche\n"]
        if filters:
            lines.append("**Filter:** " + " · ".join(filters))
        if match_type == "fuzzy":
            lines.append(_FUZZY_NOTE)
        lines.append(f"\nGefunden: {total} Einträge (zeige {len(records)})\n")
        lines.append("---\n")

        for rec in records:
            lines.append(f"## {_artist_full_name(rec)}")
            meta: list = []
            lifespan_line = _artist_lifespan(rec)
            if lifespan_line:
                meta.append(f"**Lebensdaten:** {lifespan_line}")
            canton = _artist_canton(rec)
            if canton:
                meta.append(f"**Kanton:** {canton}")
            meta.append(f"**SIKART-ID:** `{rec[SIKART_ID_FIELD]}`")
            lines.append("  ·  ".join(meta))
            vita = (rec.get("VITAZEILE") or "").strip()
            if vita:
                lines.append(f"*{vita}*")
            links = _artist_links(rec)
            if links:
                lines.append(links)
            lines.append("")

        if (params.offset + len(records)) < total:
            lines.append(f"*Weitere Ergebnisse ab Offset {params.offset + len(records)}*")

        return "\n".join(lines) + _attribution(SOURCE_SIKART)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


class ArtistDetailInput(BaseModel):
    """Input für SIKART Künstler·in-Detailabfrage."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    artist_id: str = Field(
        ...,
        min_length=1,
        description="SIKART-ID (Feld «ID» aus heritage_search_artists, z. B. '4023423')",
    )
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_get_artist",
    annotations={
        "title": "Künstler·in-Details abrufen (SIKART)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_get_artist(params: ArtistDetailInput) -> ResultEnvelope | str:
    """Ruft den vollständigen SIKART-Datensatz zu einer Künstler·in ab.

    Args:
        params (ArtistDetailInput):
            - artist_id (str): SIKART-ID (Feld «ID» aus heritage_search_artists)
            - response_format: 'markdown' oder 'json'

    Returns:
        str: Vollständiges Profil mit Lebensdaten, Orten, Kurzbiografie und Links.
    """
    try:
        # Die Spalte ist numerisch. Ohne diese Prüfung fiele `int()` mit einer
        # Meldung, die der aufrufenden Seite nicht sagt, woher die ID kommt.
        if not re.fullmatch(r"[0-9]{1,18}", params.artist_id):
            raise ValueError(
                f"Ungültige SIKART-ID «{params.artist_id}» — erwartet wird eine Zahl. "
                "`heritage_search_artists` liefert sie im Feld «ID»."
            )
        resp = await _fetch_with_retry(
            lambda: _http_get(
                f"{CKAN_API}/datastore_search",
                params={
                    "resource_id": SIKART_RESOURCE_ID,
                    "filters": json.dumps({SIKART_ID_FIELD: int(params.artist_id)}),
                    "limit": 1,
                },
            )
        )
        data = resp.json()

        if not data.get("success"):
            _raise_tool_error(ValueError("CKAN-DataStore-Anfrage fehlgeschlagen."))

        records, _ = _sikart_records(data)
        if not records:
            return f"Keine Daten gefunden für SIKART-ID `{params.artist_id}`."

        artist = records[0]

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(source=SOURCE_SIKART, count=1, total=1, results=[artist])

        lines = [
            f"# {_artist_full_name(artist)}\n",
            f"**SIKART-ID:** `{params.artist_id}`\n",
        ]
        field_map = [
            ("LEBENSDATEN", "Lebensdaten"),
            # Die Quelle nennt selbst, was Start und Ende bedeuten
            # («Geburtsdatum», «Todesort»); feste Beschriftungen wären geraten.
            ("STARTDATUM", artist.get("STARTDATUM_TYP") or "Startdatum"),
            ("STARTORT", artist.get("STARTORT_TYP") or "Startort"),
            ("ENDDATUM", artist.get("ENDDATUM_TYP") or "Enddatum"),
            ("ENDORT", artist.get("ENDORT_TYP") or "Endort"),
            ("PERSONENART", "Personenart"),
            ("VITAZEILE", "Kurzbiografie"),
            ("NUTZUNGSLIZENZ", "Lizenz"),
            ("GND", "GND"),
            ("HLS", "HLS"),
            ("WIKIDATA", "Wikidata"),
            ("PERMALINK", "SIKART-Eintrag"),
            ("WEBSITE", "Website"),
        ]
        for field, label in field_map:
            val = artist.get(field)
            if val and str(val).strip():
                lines.append(f"**{label}:** {str(val).strip()}")

        return "\n".join(lines) + _attribution(SOURCE_SIKART)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


# ══════════════════════════════════════════════════════════════════════════════
#  MODUL 2 — NATIONALMUSEUM (SNM) via opendata.swiss CKAN API
# ══════════════════════════════════════════════════════════════════════════════


class MuseumSearchInput(BaseModel):
    """Input für SNM-Datensatzsuche."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    query: str | None = Field(
        default=None,
        max_length=200,
        description="Suchbegriff (z. B. 'Münzen', 'Siegel', 'Mittelalter', 'Waffen', 'Textil')",
    )
    collection: str | None = Field(
        default=None,
        max_length=100,
        description="Sammlungsfilter (z. B. 'numismatik', 'siegelsammlung', 'spezialsammlungen')",
    )
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(default=0, ge=0)
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_search_museum_datasets",
    annotations={
        "title": "SNM-Datensätze suchen (opendata.swiss)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_search_museum_datasets(params: MuseumSearchInput) -> ResultEnvelope | str:
    """Sucht Datensätze des Schweizerischen Nationalmuseums (SNM) auf opendata.swiss.

    Das SNM publiziert Sammlungsdaten als Open Data: Numismatik (~100'000 Münzen),
    Siegelsammlung (~80'000 Objekte), Spezialsammlungen und weitere. Bei 0
    exakten Treffern wird die Solr-Suche automatisch gelockert (OR-verknüpfte
    Präfix-Wildcards) und das Resultat als `match_type: fuzzy` markiert (ARCH-003).

    Args:
        params (MuseumSearchInput):
            - query (str | None):      Suchbegriff über Titel/Beschreibung
            - collection (str | None): Sammlungsfilter (z. B. 'numismatik')
            - limit / offset:             Paginierung
            - response_format:            'markdown' oder 'json'

    Returns:
        str: Liste verfügbarer SNM-Datensätze mit Titel, Beschreibung und
             Download-URLs (CSV, XLSX, JSON).
    """
    try:
        org_filter = f"organization:{SNM_ORG}"
        extra = f" {params.collection}" if params.collection else ""

        async def _query(query: str | None, fuzzy: bool = False) -> tuple[list[dict], int]:
            if query and fuzzy:
                # Gelockerte Solr-Suche: OR-verknüpfte Präfix-Wildcards je Wort.
                words = [w for w in query.split() if w]
                q_part = "(" + " OR ".join(f"{w}*" for w in words) + ") " if words else ""
            elif query:
                q_part = f"{query} "
            else:
                q_part = ""
            search_q = f"{q_part}{org_filter}{extra}"
            resp = await _fetch_with_retry(
                lambda: _http_get(
                    f"{CKAN_API}/package_search",
                    params={"q": search_q, "rows": params.limit, "start": params.offset},
                )
            )
            data = resp.json()
            if not data.get("success"):
                raise ValueError(
                    f"CKAN-API-Anfrage fehlgeschlagen — {data.get('error', 'Unbekannt')}"
                )
            res = _ckan_result(data, "package_search", "results")
            return res["results"], res.get("count", 0)

        packages, total = await _query(params.query)
        match_type: Literal["exact", "fuzzy", "none"] = "exact"

        # Fuzzy-Retry (ARCH-003): bei 0 Treffern die Suchbegriffe lockern.
        if not packages and params.query:
            packages, total = await _query(params.query, fuzzy=True)
            if packages:
                match_type = "fuzzy"

        if not packages:
            return _no_match(
                SOURCE_SNM,
                params.response_format,
                "Keine SNM-Datensätze gefunden für die angegebenen Kriterien.",
            )

        if params.response_format == ResponseFormat.JSON:
            simplified = [
                {
                    "name": pkg.get("name", ""),
                    "title": _normalize_ckan_title(pkg.get("title")),
                    "description": _normalize_ckan_title(pkg.get("notes"))
                    if pkg.get("notes")
                    else "",
                    "resources": [
                        {
                            "name": r.get("name") or r.get("title") or "Unbenannt",
                            "format": r.get("format") or r.get("media_type", ""),
                            "url": r.get("download_url") or r.get("url") or "",
                        }
                        for r in pkg.get("resources", [])
                    ],
                }
                for pkg in packages
            ]
            return ResultEnvelope(
                source=SOURCE_SNM,
                count=len(packages),
                total=total,
                offset=params.offset,
                has_more=total > params.offset + len(packages),
                results=simplified,
                match_type=match_type,
            )

        lines = ["# Schweizerisches Nationalmuseum (SNM) — Open Data\n"]
        if params.query:
            lines.append(f"**Suche:** *{params.query}*\n")
        if match_type == "fuzzy":
            lines.append(_FUZZY_NOTE)
        lines.append(f"Gefunden: {total} Datensätze (zeige {len(packages)})\n")
        lines.append("---\n")

        for pkg in packages:
            title = _normalize_ckan_title(pkg.get("title"))
            pkg_name = pkg.get("name", "")
            notes = pkg.get("notes")
            desc = _normalize_ckan_title(notes) if notes else ""
            if desc and len(desc) > 200:
                desc = desc[:200] + "…"
            resources = pkg.get("resources", [])

            lines.append(f"## {title}")
            lines.append(f"**Paket-ID:** `{pkg_name}`")
            if desc:
                lines.append(f"{desc}")
            if resources:
                lines.append(f"**{len(resources)} Ressource(n):**")
                for r in resources[:4]:
                    r_name = r.get("name") or r.get("title") or "Unbenannt"
                    r_format = r.get("format") or r.get("media_type", "?")
                    r_url = r.get("download_url") or r.get("url") or ""
                    lines.append(f"  - [{r_name}]({r_url}) `{r_format}`")
            lines.append("")

        if total > params.offset + len(packages):
            lines.append(f"*Weitere Datensätze ab Offset {params.offset + len(packages)}*")

        return "\n".join(lines) + _attribution(SOURCE_SNM)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


class CollectionBrowseInput(BaseModel):
    """Input für SNM-Sammlungsobjekt-Suche via CKAN DataStore."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    resource_id: str = Field(
        ...,
        min_length=1,
        description="CKAN Resource-ID (aus heritage_search_museum_datasets, z. B. 'abc123-...')",
    )
    query: str | None = Field(default=None, max_length=200, description="Suchbegriff im Datensatz")
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(default=0, ge=0)
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_browse_collection",
    annotations={
        "title": "SNM-Sammlungsobjekte durchsuchen (CKAN DataStore)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_browse_collection(params: CollectionBrowseInput) -> ResultEnvelope | str:
    """Durchsucht Objekte innerhalb eines SNM-Sammlungsdatensatzes via CKAN DataStore.

    Voraussetzung: Resource-ID aus `heritage_search_museum_datasets`.

    Args:
        params (CollectionBrowseInput):
            - resource_id (str): CKAN Resource-ID (aus heritage_search_museum_datasets)
            - query (str | None): Suchbegriff (z. B. 'Zürich', 'Karl der Grosse', 'Gold')
            - limit / offset: Paginierung
            - response_format: 'markdown' oder 'json'

    Returns:
        str: Liste von Sammlungsobjekten mit verfügbaren Feldern.
    """
    try:
        api_params: dict = {
            "resource_id": params.resource_id,
            "limit": params.limit,
            "offset": params.offset,
        }
        if params.query:
            api_params["q"] = params.query

        resp = await _fetch_with_retry(
            lambda: _http_get(f"{CKAN_API}/datastore_search", params=api_params)
        )
        data = resp.json()

        if not data.get("success"):
            _raise_tool_error(
                ValueError(f"DataStore-Anfrage fehlgeschlagen — {data.get('error', 'Unbekannt')}")
            )

        result = _ckan_result(data, "datastore_search", "records")
        records = result["records"]
        total = result.get("total", 0)
        fields = [f["id"] for f in result.get("fields", []) if f["id"] != "_id"]

        if not records:
            return (
                f"Keine Objekte gefunden in Ressource `{params.resource_id}`.\n\n"
                "Tipp: Prüfe mit `heritage_search_museum_datasets` die verfügbaren Resource-IDs."
            )

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(
                source=SOURCE_SNM,
                count=len(records),
                total=total,
                offset=params.offset,
                has_more=(params.offset + len(records)) < total,
                results=records,
                meta={"resource_id": params.resource_id, "fields": fields},
            )

        # Titelfeld ermitteln (erste sinnvolle Spalte)
        title_field = next(
            (
                f
                for f in ["Titel", "Title", "Bezeichnung", "Name", "Objekt", "Beschriftung"]
                if f in fields
            ),
            fields[0] if fields else None,
        )

        lines = ["# SNM-Sammlung: Objekte\n"]
        lines.append(f"**Ressource:** `{params.resource_id}`")
        if params.query:
            lines.append(f"**Suche:** *{params.query}*")
        lines.append(f"Gefunden: {total} Objekte (zeige {len(records)})\n")
        lines.append("---\n")

        display_fields = [f for f in fields if f != title_field][:7]

        for rec in records:
            title = (
                rec.get(title_field, f"Objekt #{rec.get('_id', '?')}")
                if title_field
                else f"#{rec.get('_id', '?')}"
            )
            lines.append(f"## {title}")
            for f in display_fields:
                if rec.get(f):
                    lines.append(f"**{f}:** {rec[f]}")
            lines.append("")

        if (params.offset + len(records)) < total:
            lines.append(f"*Weitere Objekte ab Offset {params.offset + len(records)}*")

        return "\n".join(lines) + _attribution(SOURCE_SNM)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


# ══════════════════════════════════════════════════════════════════════════════
#  MODUL 3 — NATIONALBIBLIOTHEK (NB) via OAI-PMH
# ══════════════════════════════════════════════════════════════════════════════


class HelvticatSearchInput(BaseModel):
    """Input für die OAI-PMH-Suche in der Nationalbibliothek."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    query: str | None = Field(
        default=None,
        max_length=300,
        description=(
            "Suchbegriff (Titel, Autor·in, Schlagwort) — z. B. 'Volksschule Zürich', "
            "'Gottfried Keller', 'Bildungspolitik'. Ohne `set_spec` läuft er als "
            "serverseitige Volltextsuche über den ganzen Bestand; zusammen mit "
            "`set_spec` filtert er nur innerhalb der abgerufenen Seite dieser Sammlung."
        ),
    )
    set_spec: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Sammlung durchblättern statt suchen — OAI-Set-Bezeichner aus "
            "heritage_list_nb_collections (z. B. 'swissbook', 'xrara'). Schliesst die "
            "serverseitige Volltextsuche aus: die Sammlungen sind dort nicht abbildbar."
        ),
    )
    from_date: str | None = Field(
        default=None,
        description=(
            "Nur Katalogsätze, die seit diesem Datum geändert wurden (YYYY-MM-DD). "
            "ACHTUNG: Änderungsdatum des Katalogsatzes, NICHT Erscheinungsjahr — "
            "ein Buch von 1890 kann letzte Woche bearbeitet worden sein. "
            "Nur zusammen mit `set_spec`."
        ),
        pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$",
    )
    until_date: str | None = Field(
        default=None,
        description=(
            "Nur Katalogsätze, die bis zu diesem Datum geändert wurden (YYYY-MM-DD). "
            "Änderungsdatum, nicht Erscheinungsjahr. Nur zusammen mit `set_spec`."
        ),
        pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$",
    )
    limit: int = Field(default=10, ge=1, le=50, description="Max. Ergebnisse (1–50, Standard: 10)")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_search_helveticat",
    annotations={
        "title": "Helveticat durchsuchen (Nationalbibliothek)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_search_helveticat(params: HelvticatSearchInput) -> ResultEnvelope | str:
    """Durchsucht die Schweizerische Nationalbibliothek (Helveticat).

    Zwei Zugänge derselben Quelle, und der Aufruf wählt sie:

    * **`query` ohne `set_spec`** → SRU, eine echte serverseitige
      Volltextsuche über den Gesamtbestand, mit Trefferzahl. Findet die
      Anfrage nichts, wird einmal gelockert wiederholt (alle Wörter statt der
      Wortfolge) und das Ergebnis als `match_type: fuzzy` markiert.
    * **`set_spec`** (mit oder ohne Zeitfenster) → OAI-PMH, das eine Sammlung
      seitenweise ausliefert. `query` filtert dann nur noch *innerhalb* der
      abgerufenen Seite; die Ausgabe sagt das.

    Die Trennung ist nicht Geschmack, sondern gemessen: SRU kennt die
    OAI-Sets nicht (`alma.mms_memberOf="helveticat"` → 0 Treffer), und
    OAI-PMH kennt keine Volltextsuche. Beide Identifier sind dieselben, also
    frisst `heritage_get_publication` jedes Ergebnis von beiden Wegen.

    Args:
        params (HelvticatSearchInput):
            - query (str | None):      Suchbegriff (serverseitig ohne `set_spec`)
            - set_spec (str | None):   Sammlung aus heritage_list_nb_collections
            - from_date (str | None):  Änderungsdatum von (nur mit `set_spec`)
            - until_date (str | None): Änderungsdatum bis (nur mit `set_spec`)
            - limit (int):             Max. Ergebnisse 1–50 (Standard: 10)
            - response_format:         'markdown' oder 'json'

    Returns:
        str: Liste von Publikationen mit Titel, Autor, Jahr, Schlagwörtern und Identifier.
    """
    # Die Reihenfolge der beiden Waechter ist nicht beliebig: Eine Anfrage mit
    # nur `from_date` hat weder Begriff noch Sammlung und liefe sonst in die
    # allgemeine Meldung unten, die vom Zeitfenster gar nicht spricht. Die
    # speziellere Auskunft zuerst — sonst ist sie unerreichbar.
    if (params.from_date or params.until_date) and not params.set_spec:
        return _no_match(
            SOURCE_NB,
            params.response_format,
            "Ein Zeitfenster gibt es nur zusammen mit `set_spec`.\n\n"
            "Die Sammlungen stehen in `heritage_list_nb_collections`. Hinweis: "
            "`from_date`/`until_date` meinen das **Änderungsdatum des "
            "Katalogsatzes**, nicht das Erscheinungsjahr — für Letzteres den "
            "Jahrgang in `query` nennen.",
        )
    if not params.query and not params.set_spec:
        return _no_match(
            SOURCE_NB,
            params.response_format,
            "Diese Abfrage nennt weder einen Suchbegriff noch eine Sammlung.\n\n"
            "**Entweder** `query` für eine Volltextsuche über den Gesamtbestand, "
            "**oder** `set_spec` (aus `heritage_list_nb_collections`), um eine "
            "Sammlung durchzublättern. Die Schnittstelle liefert ohne eines von "
            "beidem nichts aus.",
        )

    try:
        match_type: Literal["exact", "fuzzy", "none"] = "exact"
        total: int | None = None
        resumption: str | None = None
        ueber_sru = bool(params.query) and not params.set_spec

        if ueber_sru:
            # `=` sucht die Wortfolge, `all` alle Wörter irgendwo im Satz. Am
            # 20.09.2026 gemessen: «Volksschule Zürich» → 4 bzw. 346 Treffer.
            # Erst eng, dann gelockert — dasselbe ARCH-003-Muster wie bei
            # `heritage_search_artists`.
            records, total = await _sru_suche(params.query, params.limit)
            if not records:
                records, total = await _sru_suche(params.query, params.limit, relation=" all ")
                if records:
                    match_type = "fuzzy"
        else:
            oai_params: dict = {
                "verb": "ListRecords",
                "metadataPrefix": _nb_prefix(params.set_spec),
                "set": params.set_spec,
            }
            if params.from_date:
                oai_params["from"] = params.from_date
            if params.until_date:
                oai_params["until"] = params.until_date

            resp = await _fetch_with_retry(lambda: _http_get(NB_OAI_PMH, params=oai_params))

            records = _parse_oai_records(resp.text)
            resumption = _extract_resumption_token(resp.text)

            # Filterung innerhalb der abgerufenen Seite. Das ist KEINE Suche
            # über die Sammlung, und die Ausgabe unten sagt das auch — sonst
            # liest sich ein leeres Ergebnis wie «gibt es nicht» statt wie
            # «war nicht auf dieser Seite».
            if params.query:
                q_lower = params.query.lower()

                def _matches(r: dict) -> bool:
                    blob = " ".join(
                        [
                            str(r.get("title", "")),
                            str(r.get("creator", "")),
                            str(r.get("subject", "")),
                            str(r.get("description", "")),
                        ]
                    ).lower()
                    return q_lower in blob

                records = [r for r in records if _matches(r)]

        records = records[: params.limit]

        if not records:
            hinweis = (
                "Keine Publikationen gefunden für die angegebenen Kriterien.\n\n"
                "Gesucht wurde serverseitig über den Gesamtbestand, eng und "
                "gelockert. Für Feldsuchen und Facetten: "
                "[helveticat.ch](https://www.helveticat.ch)"
                if ueber_sru
                else (
                    f"In der abgerufenen Seite der Sammlung `{params.set_spec}` "
                    "kommt der Suchbegriff nicht vor.\n\n"
                    "**Das ist keine Aussage über die Sammlung:** OAI-PMH liefert "
                    "sie seitenweise aus, und durchsucht wurde nur diese eine "
                    "Seite. Für eine Suche über den Gesamtbestand `query` ohne "
                    "`set_spec` verwenden."
                )
            )
            return _no_match(SOURCE_NB, params.response_format, hinweis)

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(
                source=SOURCE_NB,
                count=len(records),
                total=total,
                has_more=bool(resumption) or (total is not None and total > len(records)),
                results=records,
                match_type=match_type,
            )

        lines = ["# Nationalbibliothek — Helveticat\n"]
        if params.query:
            lines.append(f"**Suche:** *{params.query}*")
        if params.from_date or params.until_date:
            lines.append(
                f"**Geändert:** {params.from_date or '—'} bis {params.until_date or 'heute'}"
            )
        if params.set_spec:
            lines.append(f"**Sammlung:** `{params.set_spec}`")
        if total is not None:
            lines.append(f"\nGefunden: {len(records)} von {total} Treffern\n")
        else:
            lines.append(f"\nGefunden: {len(records)} Einträge\n")
        if match_type == "fuzzy":
            lines.append(_FUZZY_NOTE)
        if params.query and params.set_spec:
            lines.append(
                "> ℹ️ *Gefiltert innerhalb der abgerufenen Seite dieser Sammlung — "
                "keine Suche über den ganzen Bestand. Dafür `query` ohne `set_spec`.*\n"
            )
        lines.append("---\n")

        for rec in records:
            title = rec.get("title") or "Ohne Titel"
            if isinstance(title, list):
                title = title[0]
            creator = rec.get("creator", "")
            if isinstance(creator, list):
                creator = " / ".join(creator)
            # `date` und `language` duerfen Listen sein — `oai_dc` liefert fuer
            # dieselbe Publikation gern `['[2010]', '2010']`. Ohne diesen Griff
            # stand die Python-Repraesentation der Liste in der Ausgabe.
            date = _ein_wert(rec.get("date"))
            description = _ein_wert(rec.get("description"))
            subject = rec.get("subject", "")
            if isinstance(subject, list):
                subject = " | ".join(subject[:4])
            identifier = rec.get("oai_identifier", "") or _ein_wert(rec.get("identifier"))
            language = _ein_wert(rec.get("language"))

            lines.append(f"## {title}")
            if creator:
                lines.append(f"**Autor·in:** {creator}")
            if date:
                lines.append(f"**Jahr:** {date}")
            if language:
                lines.append(f"**Sprache:** {language}")
            if subject:
                lines.append(f"**Schlagwörter:** {subject}")
            if description:
                short = (
                    str(description)[:280] + "…"
                    if len(str(description)) > 280
                    else str(description)
                )
                lines.append(f"*{short}*")
            if identifier:
                lines.append(f"**OAI-ID:** `{identifier}`")
            lines.append("")

        if resumption:
            lines.append("*Weitere Ergebnisse verfügbar (OAI Resumption Token vorhanden).*")
        elif total is not None and total > len(records):
            lines.append(
                f"*Weitere {total - len(records)} Treffer verfügbar — `limit` erhöhen "
                f"(serverseitiges Maximum: {SRU_MAX_RECORDS}) oder die Suche verengen.*"
            )

        return "\n".join(lines) + _attribution(SOURCE_NB)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


class NbCollectionsInput(BaseModel):
    """Input für die OAI-PMH ListSets-Abfrage der Nationalbibliothek."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_list_nb_collections",
    annotations={
        "title": "NB-Sammlungen auflisten (OAI-PMH ListSets)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_list_nb_collections(
    params: NbCollectionsInput | None = None,
) -> ResultEnvelope | str:
    """Listet verfügbare Sammlungen/Sets der Nationalbibliothek auf (OAI-PMH ListSets).

    Args:
        params (NbCollectionsInput | None):
            - response_format: 'markdown' (Standard) oder 'json'

    Returns:
        str: Liste aller OAI-PMH Sets mit Bezeichner (setSpec) und Name.
    """
    params = params or NbCollectionsInput()
    try:
        resp = await _fetch_with_retry(lambda: _http_get(NB_OAI_PMH, params={"verb": "ListSets"}))

        root = ET.fromstring(resp.text)
        sets = []
        for s in root.findall(".//oai:set", OAI_NS):
            spec_el = s.find("oai:setSpec", OAI_NS)
            name_el = s.find("oai:setName", OAI_NS)
            sets.append(
                {
                    "spec": spec_el.text if spec_el is not None else "",
                    "name": name_el.text if name_el is not None else "",
                }
            )

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(source=SOURCE_NB, count=len(sets), results=sets)

        lines = ["# Nationalbibliothek — Verfügbare Sammlungen (OAI-PMH Sets)\n"]
        lines.append(f"Insgesamt {len(sets)} Sets\n")
        for s in sets:
            lines.append(f"- **{s['name']}** — `{s['spec']}`")
        lines.append(
            "\n*Verwende den `set_spec`-Wert als Parameter `set_spec` in `heritage_search_helveticat`.*"
        )
        return "\n".join(lines) + _attribution(SOURCE_NB)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


class PublicationDetailInput(BaseModel):
    """Input für NB OAI-PMH GetRecord."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    identifier: str = Field(
        ...,
        min_length=5,
        description="OAI-Identifier aus heritage_search_helveticat (z. B. 'oai:helveticat.ch:...')",
    )
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="heritage_get_publication",
    annotations={
        "title": "Publikationsdetails abrufen (NB OAI-PMH GetRecord)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_get_publication(params: PublicationDetailInput) -> ResultEnvelope | str:
    """Ruft die Metadaten einer Publikation der NB ab — ausgewählte MARC21-Felder.

    Die Quelle liefert MARCXML. Dieses Werkzeug bildet daraus eine **Auswahl**
    von Feldern auf Dublin-Core-ähnliche Schlüssel ab: Titel, Urheber·innen,
    Mitwirkende, Verlag, Erscheinungsjahr, Typ, Umfang, Sprache, Schlagwörter,
    Beschreibung, Rechte, Reihe und Identifier.

    Was NICHT enthalten ist: alles ausserhalb dieser Auswahl — Kontrollfelder,
    die Ausgabebezeichnung (MARC 250), Erscheinungsverlauf, lokale Felder.
    «Vollständige Metadaten» wäre also falsch, und die Antwort darf nicht als
    der ganze Katalogsatz gelesen werden. Wer den braucht, nimmt den Permalink
    aus `identifier` und geht an die Quelle.

    Args:
        params (PublicationDetailInput):
            - identifier (str): OAI-ID aus heritage_search_helveticat
            - response_format: 'markdown' oder 'json'

    Returns:
        str: Ausgewählte, auf DC-Schlüssel normalisierte Felder — nicht der
            vollständige Katalogsatz.
    """
    try:
        resp = await _fetch_with_retry(
            lambda: _http_get(
                NB_OAI_PMH,
                params={
                    "verb": "GetRecord",
                    "identifier": params.identifier,
                    # `marc21`, nicht `oai_dc`: Das Format haengt bei dieser Quelle
                    # am Publishing Profile (siehe `NB_PREFIX_BY_SET`). Mit
                    # `oai_dc` antwortete `GetRecord` auf JEDE gueltige ID mit
                    # `idDoesNotExist` — eine Meldung, die vom Identifier spricht
                    # und das Profil meint. Dieses Werkzeug hat dadurch nie einen
                    # Datensatz geliefert. `marc21` antwortete am 20.09.2026 auch
                    # fuer einen Record aus `RFN`, wo die Listen-Verben es nicht
                    # tun; ein Sonderfall je Set ist hier deshalb nicht noetig.
                    "metadataPrefix": NB_PREFIX_DEFAULT,
                },
            )
        )

        records = _parse_oai_records(resp.text)
        if not records:
            return f"Keine Publikation gefunden mit OAI-ID `{params.identifier}`."

        rec = records[0]

        if params.response_format == ResponseFormat.JSON:
            return ResultEnvelope(source=SOURCE_NB, count=1, total=1, results=[rec])

        title = rec.get("title") or "Ohne Titel"
        if isinstance(title, list):
            title = title[0]

        lines = [f"# {title}\n"]

        dc_fields = [
            ("creator", "Autor·in / Urheber·in"),
            ("contributor", "Mitwirkende"),
            ("publisher", "Verlag / Herausgeber"),
            ("date", "Erscheinungsjahr"),
            ("type", "Typ"),
            ("format", "Format"),
            ("language", "Sprache"),
            ("subject", "Schlagwörter"),
            ("description", "Beschreibung"),
            ("source", "Quelle"),
            ("relation", "Verwandte Ressourcen"),
            ("coverage", "Abdeckung (Zeit/Raum)"),
            ("rights", "Rechte / Lizenz"),
            ("oai_identifier", "OAI-Identifier"),
            ("identifier", "Identifier (DC)"),
        ]
        for key, label in dc_fields:
            val = rec.get(key)
            if val:
                if isinstance(val, list):
                    val = " | ".join(v for v in val if v)
                lines.append(f"**{label}:** {val}")

        return "\n".join(lines) + _attribution(SOURCE_NB)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


# ══════════════════════════════════════════════════════════════════════════════
#  MODUL 4 — QUELLENÜBERGREIFENDE SUCHE
# ══════════════════════════════════════════════════════════════════════════════


class CrossSearchInput(BaseModel):
    """Input für quellenübergreifende Suche."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    query: str = Field(
        ...,
        min_length=2,
        max_length=200,
        description=(
            "Suchbegriff (z. B. 'Ferdinand Hodler', 'Volksschule Zürich', 'Mittelalter', "
            "'Industrialisierung Schweiz')"
        ),
    )
    sources: list[str] = Field(
        default=["sik_isea", "snm", "nb"],
        description="Quellen: 'sik_isea', 'snm', 'nb' (Standard: alle drei)",
    )
    limit_per_source: int = Field(
        default=5, ge=1, le=20, description="Max. Ergebnisse pro Quelle (Standard: 5)"
    )
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)

    @field_validator("sources")
    @classmethod
    def validate_sources(cls, v: list[str]) -> list[str]:
        valid = {"sik_isea", "snm", "nb"}
        invalid = set(v) - valid
        if invalid:
            raise ValueError(f"Ungültige Quellen: {invalid}. Gültig: {valid}")
        return list(dict.fromkeys(v))  # Deduplizieren, Reihenfolge erhalten


@mcp.tool(
    name="heritage_cross_search",
    annotations={
        "title": "Quellenübergreifende Kulturerbe-Suche (SIK-ISEA + SNM + NB)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def heritage_cross_search(
    params: CrossSearchInput, ctx: Context = None
) -> ResultEnvelope | str:
    """Durchsucht SIK-ISEA, SNM und NB gleichzeitig nach einem Begriff.

    Fächert auf drei Upstreams auf (i. d. R. > 2 s). Sofern der Client einen
    Progress-Token gesendet hat, wird nach jeder abgeschlossenen Quelle
    `ctx.report_progress()` gemeldet; fehlgeschlagene Quellen werden zusätzlich
    über `ctx.warning()` als strukturierte Warnung signalisiert (SDK-003),
    statt nur als Text im Ergebnis zu erscheinen.

    Args:
        params (CrossSearchInput):
            - query (str): Suchbegriff
            - sources (list[str]): ['sik_isea', 'snm', 'nb'] (Standard: alle)
            - limit_per_source (int): Max. Ergebnisse je Quelle (Standard: 5)
            - response_format: 'markdown' (Standard) oder 'json'
        ctx (Context): Vom MCP-SDK injiziert (Progress/Logging); bei direkten
            Aufrufen ohne Request `None`.

    Returns:
        ResultEnvelope | str: Aggregierte Ergebnisse aus allen gewählten Quellen.
    """
    n = params.limit_per_source
    q = params.query

    async def _sik_isea() -> dict:
        try:
            resp = await _fetch_with_retry(
                lambda: _http_get(
                    f"{CKAN_API}/datastore_search",
                    params={"resource_id": SIKART_RESOURCE_ID, "q": q, "limit": n},
                )
            )
            records, _ = _sikart_records(resp.json())
            return {
                "source": "SIK-ISEA",
                "label": "Künstler·innen",
                "license": SOURCE_SIKART.license,
                "url": SOURCE_SIKART.url,
                "items": records,
            }
        except ExpectedUpstreamError as e:
            return {
                "source": "SIK-ISEA",
                "license": SOURCE_SIKART.license,
                "url": SOURCE_SIKART.url,
                "error": str(e),
            }

    async def _snm() -> dict:
        try:
            resp = await _fetch_with_retry(
                lambda: _http_get(
                    f"{CKAN_API}/package_search",
                    params={"q": f"{q} organization:{SNM_ORG}", "rows": n},
                )
            )
            pkgs = _ckan_result(resp.json(), "package_search", "results")["results"]
            return {
                "source": "SNM",
                "label": "Museumsdatensätze",
                "license": SOURCE_SNM.license,
                "url": SOURCE_SNM.url,
                "items": pkgs,
            }
        except ExpectedUpstreamError as e:
            return {
                "source": "SNM",
                "license": SOURCE_SNM.license,
                "url": SOURCE_SNM.url,
                "error": str(e),
            }

    async def _nb() -> dict:
        # Ueber SRU und nicht ueber OAI-PMH. Die Quersuche ist per Definition
        # ein Suchbegriff ohne Sammlung — genau der Fall, fuer den SRU da ist.
        #
        # Vorher stand hier `ListRecords` ohne `set`, und die Quelle antwortete
        # mit `badArgument: The request is missing required set argument`. Jede
        # Quersuche mit dem Standard-`sources` trug damit einen NB-Fehlerblock.
        # Selbst mit `set` waere es eine Filterung ueber die erste Seite eines
        # Sets geblieben — 100 Records aus Millionen, in einer Reihenfolge, die
        # niemand waehlt: ein stiller Negativbefund statt eines lauten Fehlers.
        try:
            records, total = await _sru_suche(q, n)
            if not records:
                records, total = await _sru_suche(q, n, relation=" all ")
            return {
                "source": "NB",
                "label": "Publikationen",
                "license": SOURCE_NB.license,
                "url": SOURCE_NB.url,
                "items": records[:n],
                "total": total,
            }
        except ExpectedUpstreamError as e:
            return {
                "source": "NB",
                "license": SOURCE_NB.license,
                "url": SOURCE_NB.url,
                "error": str(e),
            }

    task_map = {"sik_isea": _sik_isea, "snm": _snm, "nb": _nb}
    source_map = {"sik_isea": SOURCE_SIKART, "snm": SOURCE_SNM, "nb": SOURCE_NB}
    keys = [s for s in params.sources if s in task_map]
    used_sources = [source_map[s] for s in keys]

    # Fan-out mit Progress je abgeschlossener Quelle (SDK-003). as_completed
    # erlaubt inkrementelle Fortschrittsmeldungen; die Ergebnisreihenfolge wird
    # anschliessend wieder auf die angeforderte Quellenreihenfolge normalisiert.
    async def _run(key: str) -> tuple[str, dict]:
        return key, await task_map[key]()

    pending = [asyncio.create_task(_run(k)) for k in keys]
    collected: dict[str, dict] = {}
    for done, fut in enumerate(asyncio.as_completed(pending), start=1):
        key, res = await fut
        collected[key] = res
        if ctx is not None:
            label = res.get("source", key)
            status = "Fehler" if "error" in res else f"{len(res.get('items', []))} Treffer"
            await ctx.report_progress(progress=done, total=len(keys), message=f"{label}: {status}")
            if "error" in res:
                await ctx.warning(f"Quelle '{label}' fehlgeschlagen: {res['error']}")

    results = [collected[k] for k in keys]

    if params.response_format == ResponseFormat.JSON:
        return ResultEnvelope(
            source=used_sources,
            count=sum(len(r.get("items", [])) for r in results),
            results=list(results),
        )

    lines = [f"# Kulturerbe-Suche: *{q}*\n"]
    lines.append(f"Quellen: {', '.join(params.sources)}  ·  Max. {n} Ergebnisse/Quelle\n")
    lines.append("---\n")

    for res in results:
        src = res.get("source", "?")
        label = res.get("label", "Einträge")

        if "error" in res:
            lines.append(f"## {src}\n⚠️ Fehler: {res['error']}\n")
            continue

        items = res.get("items", [])
        lines.append(f"## {src} — {label} ({len(items)})\n")

        if not items:
            lines.append("*Keine Treffer*\n")
            continue

        for item in items:
            if src == "SIK-ISEA":
                full = _artist_full_name(item)
                span = _artist_lifespan(item)
                canton = _artist_canton(item)
                dating = f" ({span})" if span else ""
                ctxt = f" · {canton}" if canton else ""
                lines.append(f"- `[{src}]` **{full}**{dating}{ctxt}")

            elif src == "SNM":
                title = _normalize_ckan_title(item.get("title"))
                lines.append(f"- `[{src}]` {title}")

            elif src == "NB":
                title = item.get("title") or "Ohne Titel"
                if isinstance(title, list):
                    title = title[0]
                creator = item.get("creator", "")
                if isinstance(creator, list):
                    creator = creator[0]
                date = item.get("date", "")
                auth = f" — {creator}" if creator else ""
                yr = f" ({date})" if date else ""
                lines.append(f"- `[{src}]` **{title}**{auth}{yr}")

        lines.append("")

    return "\n".join(lines) + _attribution(used_sources)


# ══════════════════════════════════════════════════════════════════════════════
#  MODUL 5 — GEDÄCHTNISINSTITUTIONEN (föderierte Fassade: Memobase + Dodis)
# ══════════════════════════════════════════════════════════════════════════════
# Architektur-Entscheid (Live-Probe 2026-07-19, siehe README «Architektur-Entscheid»):
# Von den vier evaluierten Gedächtnisinstitutionen sind nur zwei sauber und ohne
# Auth maschinell zugänglich:
#   · Memobase  → Linked-Open-Data-API (JSON-LD/Hydra, RiC-O-Ontologie), Suche via
#                 ``GET /?q=…&size=&offset=`` (Accept: application/ld+json),
#                 Einzelrecord via ``GET /record/<id>``.
#   · Dodis     → JSON-REST (Solr-Backend), Suche via ``POST /api/solr/query``,
#                 Einzelobjekt via ``GET /api/solr/full/<id>``; stabile Permalinks
#                 ``dodis.ch/<id>`` (Dokument), ``/P<id>`` Person, ``/G<id>`` Organisation.
# Bundesarchiv (eIAM + reCAPTCHA) und Landesmuseum (keine öffentliche API) sind
# bewusst NICHT angebunden; ``list_heritage_collections`` weist ihren Status offen aus.
#
# Statt vier Tool-Familien (Budget!) eine föderierte Fassade mit drei Tools. Jedes
# Ergebnis trägt Quelle, Permalink und Lizenz — und zwar getrennt für Metadaten und
# Digitalisat, weil beide bei diesen Quellen auseinanderfallen (der kritische Punkt).
# Es werden ausschliesslich Metadaten + Links geliefert; urheberrechtlich geschützte
# Volltexte (z. B. Dodis-Transkriptionen) werden NICHT reproduziert.


class HeritageCollection(StrEnum):
    """Zielsammlung der föderierten Suche."""

    MEMOBASE = "memobase"
    DODIS = "dodis"
    ALL = "all"


class HeritageItemCollection(StrEnum):
    """Zielsammlung für den Einzelabruf (kein ``all``)."""

    MEMOBASE = "memobase"
    DODIS = "dodis"


_HERITAGE_SOURCE = {
    HeritageCollection.MEMOBASE: SOURCE_MEMOBASE,
    HeritageCollection.DODIS: SOURCE_DODIS,
}


# ─────────────── Kleine, quellenneutrale Helfer ────────────────────────────────
def _as_list(x) -> list:
    """None → [], Skalar → [x], Liste → Liste (für die multi-valued LOD-Felder)."""
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _first(x):
    """Erstes Element einer Liste bzw. den Wert selbst (JSON-LD-Felder sind mal Liste, mal Skalar)."""
    if isinstance(x, list):
        return x[0] if x else None
    return x


_YEAR_RE = re.compile(r"\d{4}")


def _date_passes(date_str, date_from: str | None, date_to: str | None) -> bool:
    """Best-effort Datumsfilter (clientseitig).

    Beide Quellen liefern uneinheitliche Datumsformate (Memobase ISO bzw.
    ISO-Range, Dodis ``D.M.YYYY``). Wir extrahieren daher nur die Jahreszahl(en)
    und prüfen Überlappung mit dem angefragten Fenster. Undatierte Objekte werden
    NICHT ausgeschlossen (lieber ein falsch-positiver Treffer als ein verlorener).
    """
    if not date_from and not date_to:
        return True
    years = [int(y) for y in _YEAR_RE.findall(str(date_str or ""))]
    if not years:
        return True
    lo, hi = min(years), max(years)
    if date_from and hi < int(date_from[:4]):
        return False
    if date_to and lo > int(date_to[:4]):
        return False
    return True


def _post_filter(items: list[dict], date_from, date_to, media_type) -> list[dict]:
    """Wendet die clientseitigen Filter (Datum, Medientyp) auf normalisierte Treffer an."""
    out = items
    if date_from or date_to:
        out = [i for i in out if _date_passes(i.get("date"), date_from, date_to)]
    if media_type:
        mt = media_type.lower()
        out = [i for i in out if mt in str(i.get("type") or "").lower()]
    return out


# ─────────────── Memobase (Linked Open Data / Hydra) ───────────────────────────
def _memobase_rights(rec: dict) -> tuple[str | None, str | None]:
    """Extrahiert die Nutzungsrechte des Digitalisats (rightsstatements.org).

    Der kritische Punkt: die Metadaten sind offen, das Digitalisat trägt eigene
    Rechte. Diese stecken in ``hasInstantiation[].isOrWasRegulatedBy`` mit
    ``type == 'usage'`` (z. B. «In Copyright (InC)» + ``sameAs``-Vokabular-URL).
    """
    for inst in _as_list(rec.get("hasInstantiation")):
        for rule in _as_list(inst.get("isOrWasRegulatedBy")):
            if rule.get("type") == "usage":
                return rule.get("name"), rule.get("sameAs")
    return None, None


def _memobase_local_id(curie_or_id: str) -> str:
    """``mbr:snp-007-…`` → ``snp-007-…`` (CURIE-Präfix entfernen)."""
    cid = str(curie_or_id or "")
    return cid.split("mbr:", 1)[-1] if cid.startswith("mbr:") else cid


def _memobase_norm(rec: dict) -> dict:
    """Normalisiert einen rico:Record auf das föderierte Treffer-Schema."""
    local = _memobase_local_id(rec.get("@id", ""))
    rights_label, rights_url = _memobase_rights(rec)
    created = rec.get("created")
    date = created.get("normalizedDateValue") if isinstance(created, dict) else None
    return {
        "collection": "memobase",
        "id": local,
        "title": _first(rec.get("title")) or "(ohne Titel)",
        "type": rec.get("type"),
        "date": date,
        "permalink": f"https://memobase.ch/de/document/{local}" if local else SOURCE_MEMOBASE.url,
        "source": SOURCE_MEMOBASE.name,
        "license_metadata": "offen (Linked Open Data)",
        "license_item": rights_label or "je Rechteinhaber (siehe Permalink)",
        "rights_url": rights_url,
    }


async def _search_memobase(q: str, limit: int, offset: int) -> tuple[list[dict], int]:
    """Volltextsuche in Memobase (``GET /?q=…``); gibt (Treffer, Gesamtzahl) zurück."""
    resp = await _fetch_with_retry(
        lambda: _http_get(
            f"{MEMOBASE_API}/",
            params={"q": q, "size": limit, "offset": offset},
            headers={"Accept": "application/ld+json"},
        )
    )
    data = resp.json()
    members = data.get("hydra:member", [])
    total = data.get("hydra:totalItems", len(members))
    return [_memobase_norm(m) for m in members], total


# ─────────────── Dodis (JSON-REST / Solr) ──────────────────────────────────────
def _dodis_norm(hit: dict) -> dict:
    """Normalisiert einen Dodis-Solr-Treffer (Dokument/Person/Organisation)."""
    hid = str(hit.get("id", ""))
    start = hit.get("startDate")
    end = hit.get("endDate")
    if start and end and end != start:
        date = f"{start}–{end}"
    else:
        date = start or end
    return {
        "collection": "dodis",
        "id": hid,
        "title": hit.get("name") or hit.get("title") or "(ohne Titel)",
        "type": hit.get("type"),
        "date": date,
        "permalink": f"https://dodis.ch/{hid}" if hid else SOURCE_DODIS.url,
        "source": SOURCE_DODIS.name,
        "license_metadata": "offen (Zitierpflicht Dodis)",
        "license_item": "je Dokument (siehe Permalink)",
        "rights_url": None,
    }


async def _search_dodis(q: str, limit: int, offset: int) -> tuple[list[dict], int]:
    """Volltextsuche in Dodis (``POST /api/solr/query``); Gesamtzahl liefert die API nicht (→ -1)."""
    resp = await _fetch_with_retry(
        lambda: _http_post(
            f"{DODIS_API}/solr/query",
            json_body={"query": q, "start": offset, "rows": limit},
            headers={"Accept": "application/json"},
        )
    )
    data = resp.json()
    # Dodis' Solr-Fassade antwortet in zwei Formen: als nackte Trefferliste und
    # als Objekt mit `results`. Beides ist gültig — `data.get("results", [])`
    # war aber der stille Rest: Ein Objekt OHNE `results` (Fehlerseite mit
    # HTTP 200, umgebaute Antwort) wurde zu null Treffern, und das liest sich
    # wie «Dodis kennt dazu nichts» (FID-006).
    if isinstance(data, list):
        hits = data
    elif isinstance(data, dict) and "results" in data:
        hits = data["results"]
    else:
        raise UpstreamSchemaError(
            "Dodis `solr/query`: Antwort ist weder eine Trefferliste noch ein "
            "Objekt mit `results`. Vorhanden: "
            f"{sorted(data) if isinstance(data, dict) else type(data).__name__}. "
            "Das ist keine Leermenge — die Struktur der Quelle hat sich geändert."
        )
    return [_dodis_norm(h) for h in hits], -1


# ─────────────── Suche (föderierte Fassade) ────────────────────────────────────
_HERITAGE_SEARCH_FN = {
    HeritageCollection.MEMOBASE: _search_memobase,
    HeritageCollection.DODIS: _search_dodis,
}


class HeritageSearchInput(BaseModel):
    """Input für die quellenübergreifende Suche in den Gedächtnisinstitutionen."""

    model_config = ConfigDict(str_strip_whitespace=True, validate_assignment=True, extra="forbid")

    query: str = Field(
        ...,
        min_length=2,
        max_length=200,
        description="Suchbegriff (z. B. 'Volksschule Zürich', 'Escher', 'Landesstreik')",
    )
    collection: HeritageCollection = Field(
        default=HeritageCollection.ALL,
        description="Quelle: 'memobase', 'dodis' oder 'all' (beide, Standard)",
    )
    date_from: str | None = Field(
        default=None,
        description="Nur ab diesem Jahr (YYYY oder YYYY-MM-DD, clientseitig)",
        pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$",
    )
    date_to: str | None = Field(
        default=None,
        description="Nur bis zu diesem Jahr (YYYY oder YYYY-MM-DD, clientseitig)",
        pattern=r"^\d{4}(-\d{2}(-\d{2})?)?$",
    )
    media_type: str | None = Field(
        default=None,
        max_length=40,
        description=(
            "Medientyp-/Objekttyp-Filter (clientseitig, Teilstring). Memobase: "
            "'Foto', 'Ton', 'Video', 'Text'. Dodis: 'Document', 'Person', 'Organization'."
        ),
    )
    limit: int = Field(
        default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max. Treffer pro Quelle"
    )
    offset: int = Field(default=0, ge=0, description="Paginierungs-Offset (pro Quelle)")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


@mcp.tool(
    name="search_heritage",
    annotations={
        "title": "Schweizer Gedächtnisinstitutionen durchsuchen (Memobase + Dodis)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def search_heritage(params: HeritageSearchInput, ctx: Context = None) -> ResultEnvelope | str:
    """Durchsucht Schweizer Gedächtnisinstitutionen (Memobase, Dodis) föderiert.

    Föderierte Fassade über zwei Quellen mit offenen, standardisierten
    Schnittstellen: **Memobase** (audiovisuelles Kulturerbe, Linked-Open-Data-API)
    und **Dodis** (Diplomatische Dokumente der Schweiz, JSON-REST/Solr). Bei
    ``collection='all'`` wird parallel gesucht; fällt eine Quelle aus, liefern die
    übrigen trotzdem (die Fehlerquelle wird im ``meta.errors`` und — sofern ein
    Progress-Token vorliegt — via ``ctx.warning`` gemeldet).

    Jeder Treffer trägt **Quelle, Permalink und Lizenz**, wobei Metadaten- und
    Digitalisat-Lizenz getrennt ausgewiesen werden (sie fallen bei diesen Quellen
    auseinander). Es werden nur Metadaten und Links geliefert — keine geschützten
    Volltexte.

    ``date_from``/``date_to``/``media_type`` werden **clientseitig** auf die je
    Quelle abgerufene Seite angewandt (die Upstreams bieten hierfür keine
    verlässlichen Serverfilter); die Trefferzahl kann dadurch kleiner als ``limit``
    sein — ggf. ``offset`` erhöhen.

    Args:
        params (HeritageSearchInput):
            - query (str):        Suchbegriff
            - collection:         'memobase' | 'dodis' | 'all'
            - date_from/date_to:  Jahr-Filter (clientseitig)
            - media_type (str):   Typ-Filter (clientseitig)
            - limit/offset:       Paginierung pro Quelle
            - response_format:    'markdown' oder 'json'
        ctx (Context): vom MCP-SDK injiziert (Progress/Warnungen); bei direktem
            Aufruf ``None``.

    Returns:
        ResultEnvelope | str: Aggregierte, normalisierte Treffer inkl. Provenienz.
    """
    if params.collection == HeritageCollection.ALL:
        keys = [HeritageCollection.MEMOBASE, HeritageCollection.DODIS]
    else:
        keys = [params.collection]
    used_sources = [_HERITAGE_SOURCE[k] for k in keys]

    async def _run(
        key: HeritageCollection,
    ) -> tuple[HeritageCollection, list[dict], int, str | None]:
        try:
            items, total = await _HERITAGE_SEARCH_FN[key](params.query, params.limit, params.offset)
            return key, items, total, None
        except ExpectedUpstreamError as e:
            return key, [], 0, _handle_error(e)

    pending = [asyncio.create_task(_run(k)) for k in keys]
    collected: dict[HeritageCollection, tuple[list[dict], int, str | None]] = {}
    for done, fut in enumerate(asyncio.as_completed(pending), start=1):
        key, items, total, error = await fut
        collected[key] = (items, total, error)
        if ctx is not None:
            src = _HERITAGE_SOURCE[key].name
            await ctx.report_progress(
                progress=done,
                total=len(keys),
                message=f"{src}: {'Fehler' if error else f'{len(items)} Treffer'}",
            )
            if error:
                await ctx.warning(f"Quelle '{src}' fehlgeschlagen: {error}")

    # Ergebnisreihenfolge auf die angeforderte Quellenreihenfolge normalisieren
    per_source_counts: dict[str, int] = {}
    errors: dict[str, str] = {}
    combined: list[dict] = []
    known_total = 0
    for key in keys:
        items, total, error = collected[key]
        if error:
            errors[key.value] = error
            continue
        filtered = _post_filter(items, params.date_from, params.date_to, params.media_type)
        per_source_counts[key.value] = len(filtered)
        if total and total > 0:
            known_total += total
        combined.extend(filtered)

    filters_applied = [
        f
        for f, on in (
            ("date_from", params.date_from),
            ("date_to", params.date_to),
            ("media_type", params.media_type),
        )
        if on
    ]
    meta = {
        "per_source": per_source_counts,
        "clientside_filters": filters_applied,
        "errors": errors,
    }

    if not combined and errors and len(errors) == len(keys):
        # Alle angefragten Quellen sind ausgefallen → als Fehler melden (isError).
        _raise_tool_error(ValueError("Alle angefragten Quellen sind derzeit nicht erreichbar."))

    if params.response_format == ResponseFormat.JSON:
        return ResultEnvelope(
            source=used_sources,
            count=len(combined),
            total=known_total or None,
            offset=params.offset,
            has_more=any(len(collected[k][0]) >= params.limit for k in keys if not collected[k][2]),
            results=combined,
            match_type="exact" if combined else "none",
            meta=meta,
        )

    lines = [f"# Gedächtnisinstitutionen — Suche: *{params.query}*\n"]
    scope = (
        "Memobase + Dodis"
        if params.collection == HeritageCollection.ALL
        else params.collection.value
    )
    lines.append(f"**Quelle(n):** {scope}")
    if filters_applied:
        crit = []
        if params.date_from or params.date_to:
            crit.append(f"Zeitraum {params.date_from or '…'}–{params.date_to or '…'}")
        if params.media_type:
            crit.append(f"Typ *{params.media_type}*")
        lines.append("**Filter (clientseitig):** " + " · ".join(crit))
    lines.append(f"\nGefunden: {len(combined)} Treffer\n")
    for key in keys:
        if key.value in errors:
            lines.append(f"> ⚠️ *{_HERITAGE_SOURCE[key].name}: {errors[key.value]}*")
    lines.append("---\n")

    if not combined:
        lines.append("*Keine Treffer für die angegebenen Kriterien.*")
        return "\n".join(lines) + _attribution(used_sources)

    for item in combined:
        tag = item["collection"]
        meta_bits = []
        if item.get("type"):
            meta_bits.append(str(item["type"]))
        if item.get("date"):
            meta_bits.append(str(item["date"]))
        suffix = f"  ·  {' · '.join(meta_bits)}" if meta_bits else ""
        lines.append(f"## `[{tag}]` {item['title']}{suffix}")
        lines.append(f"**Permalink:** {item['permalink']}")
        lic = f"**Lizenz:** Metadaten: {item['license_metadata']} · Digitalisat: {item['license_item']}"
        if item.get("rights_url"):
            lic += f" (<{item['rights_url']}>)"
        lines.append(lic)
        lines.append("")

    return "\n".join(lines) + _attribution(used_sources)


# ─────────────── Einzelabruf ───────────────────────────────────────────────────
class HeritageItemInput(BaseModel):
    """Input für den Einzelabruf eines Objekts."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    collection: HeritageItemCollection = Field(
        ...,
        description="Quelle des Objekts: 'memobase' oder 'dodis'",
    )
    item_id: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description=(
            "Objekt-ID aus search_heritage. Memobase: Record-ID (z. B. "
            "'snp-007-213072_03'). Dodis: numerische Dokument-ID (z. B. '44755') "
            "oder Entität ('P17363' Person, 'G12' Organisation)."
        ),
    )
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


# Dodis-Felder, die urheberrechtlich geschützten Volltext enthalten könnten und
# daher NIE ausgegeben werden (nur Metadaten + Links, kein Volltext-Reprint).
_DODIS_FULLTEXT_FIELDS: Final = frozenset(
    {
        "doc_att_file_content",
        "doc_att_xmlTranscription_ids",
    }
)


def _dodis_item_markdown(rec: dict) -> list[str]:
    """Kuratierte, mehrsprachige Metadaten-Ansicht eines Dodis-Objekts (kein Volltext).

    Bewusst eine Whitelist: geschützte Volltext-/Transkriptionsfelder
    (``_DODIS_FULLTEXT_FIELDS``) werden nie gerendert. Das Regest (``doc_summary``)
    ist die zitierfähige Zusammenfassung (Metadatum) und wird gekürzt gezeigt.
    """

    def loc(base: str):
        return (
            _first(rec.get(f"{base}_de")) or _first(rec.get(f"{base}_en")) or _first(rec.get(base))
        )

    hid = str(rec.get("id", ""))
    typ = _first(rec.get("doc_type_names_de")) or rec.get("type") or "Objekt"
    title = (
        rec.get("doc_title")
        or rec.get("prs_name_de")
        or rec.get("org_name_de")
        or rec.get("name")
        or f"Dodis {hid}"
    )
    lines = [f"# {title}\n", f"**Typ:** {typ}  ·  **Dodis-ID:** `{hid}`"]

    date = rec.get("doc_date_s") or rec.get("doc_dateRange")
    if not date and (rec.get("prs_life_dateStart_s") or rec.get("prs_life_dateEnd_s")):
        date = f"{rec.get('prs_life_dateStart_s', '?')}–{rec.get('prs_life_dateEnd_s', '?')}"
    if date:
        lines.append(f"**Datum:** {date}")
    if rec.get("doc_langCode_s"):
        lines.append(f"**Sprache:** {rec['doc_langCode_s']}")
    if rec.get("doc_comment"):
        lines.append(f"**Signatur / Fundort:** {rec['doc_comment']}")

    summary = rec.get("doc_summary") or ""
    if summary:
        short = summary[:600] + "…" if len(summary) > 600 else summary
        lines.append(f"\n**Regest (Zusammenfassung):** {short}")

    persons = _as_list(rec.get("doc_prs_names_de"))
    if persons:
        lines.append(f"\n**Beteiligte Personen:** {', '.join(persons[:12])}")
    places = _as_list(rec.get("doc_geo_names_de"))
    if places:
        lines.append(f"**Orte:** {', '.join(str(p) for p in places[:12] if p)}")
    tags = _as_list(rec.get("doc_tag_d_names_de"))
    if tags:
        lines.append(f"**Themen:** {', '.join(tags[:12])}")

    lines.append(f"\n**Permalink:** https://dodis.ch/{hid}")
    lines.append(
        "**Volltext:** Transkription (TEI-XML) und PDF sind über den Permalink "
        "abrufbar. Rechte je Dokument prüfen — hier werden nur Metadaten geliefert."
    )
    lines.append("\n**Lizenz:** Metadaten: offen (Zitierpflicht Dodis) · Dokument: je Dokument.")
    return lines


def _memobase_item_markdown(rec: dict) -> list[str]:
    """Metadaten-Ansicht eines Memobase-Records inkl. getrennter Rechteangabe."""
    local = _memobase_local_id(rec.get("@id", ""))
    title = _first(rec.get("title")) or "(ohne Titel)"
    lines = [f"# {title}\n", f"**Typ:** {rec.get('type') or '—'}  ·  **Record-ID:** `{local}`"]

    created = rec.get("created")
    if isinstance(created, dict) and created.get("normalizedDateValue"):
        lines.append(f"**Datum:** {created['normalizedDateValue']}")
    abstract = _first(rec.get("abstract")) or _first(rec.get("descriptiveNote"))
    if abstract:
        text = re.sub(r"<[^>]+>", "", str(abstract)).strip()
        if text:
            lines.append(f"\n**Beschreibung:** {text[:600] + '…' if len(text) > 600 else text}")
    holder = _first(rec.get("hasOrHadHolder"))
    if isinstance(holder, dict):
        holder = holder.get("name") or _first(holder.get("nameDe"))
    if holder:
        lines.append(f"**Bestandshalter:** {holder}")

    cou = _as_list(rec.get("conditionsOfUse"))
    if cou:
        lines.append(f"**Nutzungsbedingungen:** {'; '.join(str(c) for c in cou[:3])}")

    rights_label, rights_url = _memobase_rights(rec)
    lines.append(f"\n**Permalink:** https://memobase.ch/de/document/{local}")
    same = _as_list(rec.get("sameAs"))
    if same:
        lines.append(f"**Original-Katalog:** {same[0]}")
    item_lic = rights_label or "je Rechteinhaber (siehe Permalink)"
    lic = f"\n**Lizenz:** Metadaten: offen (Linked Open Data) · Digitalisat: {item_lic}"
    if rights_url:
        lic += f" (<{rights_url}>)"
    lines.append(lic)
    return lines


@mcp.tool(
    name="get_heritage_item",
    annotations={
        "title": "Objekt-Details aus einer Gedächtnisinstitution abrufen",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
@mask_unexpected_errors
async def get_heritage_item(params: HeritageItemInput) -> ResultEnvelope | str:
    """Ruft die vollständigen Metadaten eines Objekts aus Memobase oder Dodis ab.

    Liefert Metadaten, Permalink und Lizenz (Metadaten- und Digitalisat-/Dokument-
    recht getrennt). Geschützte Volltexte (Dodis-Transkriptionen) werden **nicht**
    reproduziert — dafür verweist die Antwort auf den Permalink.

    Args:
        params (HeritageItemInput):
            - collection: 'memobase' oder 'dodis'
            - item_id (str): Objekt-ID aus search_heritage
            - response_format: 'markdown' oder 'json'

    Returns:
        ResultEnvelope | str: Objekt-Metadaten inkl. Provenienz und Lizenz.
    """
    try:
        if params.collection == HeritageItemCollection.MEMOBASE:
            local = _memobase_local_id(params.item_id)
            resp = await _fetch_with_retry(
                lambda: _http_get(
                    f"{MEMOBASE_API}/record/{local}",
                    headers={"Accept": "application/ld+json"},
                )
            )
            rec = resp.json()
            if not rec or not rec.get("@id"):
                return f"Kein Memobase-Record gefunden für ID `{params.item_id}`."
            if params.response_format == ResponseFormat.JSON:
                return ResultEnvelope(source=SOURCE_MEMOBASE, count=1, total=1, results=[rec])
            return "\n".join(_memobase_item_markdown(rec)) + _attribution(SOURCE_MEMOBASE)

        # Dodis
        resp = await _fetch_with_retry(
            lambda: _http_get(
                f"{DODIS_API}/solr/full/{params.item_id}",
                headers={"Accept": "application/json"},
            )
        )
        rec = resp.json()
        if not rec or not rec.get("id"):
            return f"Kein Dodis-Objekt gefunden für ID `{params.item_id}`."
        if params.response_format == ResponseFormat.JSON:
            # geschützte Volltextfelder aus dem strukturierten Output entfernen
            safe = {k: v for k, v in rec.items() if k not in _DODIS_FULLTEXT_FIELDS}
            return ResultEnvelope(source=SOURCE_DODIS, count=1, total=1, results=[safe])
        return "\n".join(_dodis_item_markdown(rec)) + _attribution(SOURCE_DODIS)

    except ExpectedUpstreamError as e:
        _raise_tool_error(e)


# ─────────────── Discovery ─────────────────────────────────────────────────────
class HeritageCollectionsInput(BaseModel):
    """Input für das Discovery-Tool."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN)


# Statisches Ergebnis der Live-Probe (2026-07-19). Angebunden sind nur Quellen mit
# offener, No-Auth-Schnittstelle; die geprüften, aber nicht angebundenen Quellen
# werden mit Grund offen ausgewiesen (Ehrlichkeit statt Scraping/Session-Emulation).
_HERITAGE_COLLECTIONS: Final = [
    {
        "id": "memobase",
        "name": "Memoriav / Memobase",
        "status": "active",
        "protocol": "Linked Open Data API (JSON-LD, Hydra, RiC-O)",
        "auth": "keine",
        "content": "Audiovisuelles Kulturerbe (Foto, Ton, Video, Text) aus Schweizer Institutionen",
        "license_metadata": "offen (Linked Open Data)",
        "license_digitisate": "je Rechteinhaber (rightsstatements.org, teils «onsite»)",
        "url": "https://memobase.ch",
    },
    {
        "id": "dodis",
        "name": "Diplomatische Dokumente der Schweiz (Dodis)",
        "status": "active",
        "protocol": "JSON-REST (Solr) · stabile Permalinks · TEI/PDF",
        "auth": "keine",
        "content": "Diplomatische Dokumente, Personen, Organisationen (19.–20. Jh.)",
        "license_metadata": "offen (Zitierpflicht)",
        "license_digitisate": "je Dokument (Volltext via Permalink)",
        "url": "https://dodis.ch",
    },
    {
        "id": "bar",
        "name": "Schweizerisches Bundesarchiv",
        "status": "not_connected",
        "protocol": "CMI-AIS (JSON-REST, proprietär)",
        "auth": "eIAM-Login + Google reCAPTCHA → nicht maschinell zugänglich",
        "content": "Bestände, Verzeichnungseinheiten, Digitalisate",
        "license_metadata": "n/a (zugangsgesperrt)",
        "license_digitisate": "je Bestand / Schutzfristen",
        "url": "https://www.recherche.bar.admin.ch",
    },
    {
        "id": "landesmuseum",
        "name": "Schweizerisches Landesmuseum (Sammlung online)",
        "status": "not_connected",
        "protocol": "keine öffentliche API (nur interne Ajax/HTML)",
        "auth": "keine — aber keine maschinenlesbare Schnittstelle",
        "content": "Objektsammlung (Sammlung Online)",
        "license_metadata": "n/a",
        "license_digitisate": "je Objekt",
        "url": "https://sammlung.nationalmuseum.ch",
    },
]


@mcp.tool(
    name="list_heritage_collections",
    annotations={
        "title": "Verfügbare Gedächtnisinstitutionen auflisten (Discovery)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@mask_unexpected_errors
async def list_heritage_collections(
    params: HeritageCollectionsInput | None = None,
) -> ResultEnvelope | str:
    """Listet die Gedächtnisinstitutionen der föderierten Fassade und ihren Status auf.

    Discovery-Tool für ``search_heritage`` / ``get_heritage_item``: welche
    ``collection``-Werte gibt es, welches Protokoll, welche Auth, welche Lizenz
    (Metadaten vs. Digitalisat)? Auch die geprüften, aber bewusst nicht
    angebundenen Quellen (Bundesarchiv, Landesmuseum) werden mit Grund ausgewiesen.

    Args:
        params (HeritageCollectionsInput | None):
            - response_format: 'markdown' (Standard) oder 'json'

    Returns:
        ResultEnvelope | str: Sammlungen mit Status, Protokoll, Auth und Lizenzen.
    """
    params = params or HeritageCollectionsInput()

    if params.response_format == ResponseFormat.JSON:
        return ResultEnvelope(
            source=[SOURCE_MEMOBASE, SOURCE_DODIS],
            count=len(_HERITAGE_COLLECTIONS),
            results=list(_HERITAGE_COLLECTIONS),
            meta={"usable_collections": ["memobase", "dodis"]},
        )

    lines = ["# Schweizer Gedächtnisinstitutionen — Verfügbarkeit\n"]
    lines.append(
        "Föderierte Suche über `search_heritage` (collection = `memobase` | `dodis` | `all`).\n"
    )
    active = [c for c in _HERITAGE_COLLECTIONS if c["status"] == "active"]
    other = [c for c in _HERITAGE_COLLECTIONS if c["status"] != "active"]

    lines.append("## ✅ Angebunden\n")
    for c in active:
        lines.append(f"### {c['name']}  (`{c['id']}`)")
        lines.append(f"- **Inhalt:** {c['content']}")
        lines.append(f"- **Protokoll:** {c['protocol']}")
        lines.append(f"- **Auth:** {c['auth']}")
        lines.append(f"- **Lizenz Metadaten:** {c['license_metadata']}")
        lines.append(f"- **Lizenz Digitalisate:** {c['license_digitisate']}")
        lines.append(f"- **Web:** {c['url']}\n")

    lines.append("## ⚠️ Geprüft, aber nicht angebunden\n")
    for c in other:
        lines.append(f"### {c['name']}  (`{c['id']}`)")
        lines.append(f"- **Grund:** {c['auth']}")
        lines.append(f"- **Protokoll:** {c['protocol']}")
        lines.append(f"- **Web:** {c['url']}\n")

    return "\n".join(lines) + _attribution([SOURCE_MEMOBASE, SOURCE_DODIS])


# ══════════════════════════════════════════════════════════════════════════════
#  RESOURCES
# ══════════════════════════════════════════════════════════════════════════════


@mcp.resource("heritage://sik-isea/overview")
async def sik_isea_overview() -> str:
    """Übersicht SIK-ISEA: Datenquelle, Umfang und verfügbare Tools."""
    return """# SIK-ISEA / SIKART — Schweizer Künstler·innen

## Was ist SIKART?
SIKART (Lexikon zur Kunst in der Schweiz) ist das Online-Nachschlagewerk des
Schweizerischen Instituts für Kunstwissenschaft (SIK-ISEA). Der hier genutzte
Datensatz umfasst rund 17'000 Einträge mit den biografischen Grunddaten zu
historischen und zeitgenössischen Kunstschaffenden.

## Verfügbare Daten
- Name, SIKART-ID
- Lebensdaten (Datum und Ort von Geburt und Tod, Kanton oder Land im Ort)
- Kurzbiografie (`VITAZEILE`, enthält oft die Berufsbezeichnung)
- Verknüpfungen: SIKART-Eintrag, GND, HLS, Wikidata

## API-Zugang
- Quelle:        opendata.swiss — Datensatz «kuenstlernamen-aus-sikart-lexikon-zur-kunst-in-der-schweiz»
- Endpoint:      https://ckan.opendata.swiss/api/3/action/datastore_search
- Format:        JSON (CKAN DataStore)
- Authentifizierung: Keine (Open Data)
- Lizenz:        CC BY (opendata.swiss Nutzungsbedingungen)

## Verfügbare MCP-Tools
| Tool                      | Funktion                                  |
|---------------------------|-------------------------------------------|
| `heritage_search_artists` | Künstler·innen suchen (Name, Ort/Kanton)  |
| `heritage_get_artist`     | Detaildaten zu einer Künstler·in (ID)     |
| `heritage_cross_search`   | Suche über alle drei Quellen              |

## Demo-Abfragen
- «Suche Künstler·innen mit Geburtsort Basel»
- «Zeige mir Einträge zu Ferdinand Hodler»
- «Finde Schweizer Bildhauer·innen»
"""


@mcp.resource("heritage://nb/collections")
async def nb_collections_overview() -> str:
    """Statische Übersicht der Nationalbibliothek-Sammlungen und ihrer zwei Zugänge."""
    return """# Schweizerische Nationalbibliothek (NB) — Sammlungsübersicht

Die Quelle hat **zwei** Zugänge, und sie können Verschiedenes. Beide laufen
auf Ex Libris Alma, beide ohne Authentifizierung, beide auf derselben Domain.

## SRU — Suche
- URL:        https://helveticat.nb.admin.ch/view/sru/41SNL_51_INST
- Protokoll:  SRU 1.2 (CQL), `recordSchema=dc`
- Kann:       serverseitige Volltextsuche über den Gesamtbestand, mit Trefferzahl
- Kann nicht: nach OAI-Set filtern — die Sammlungen unten gibt es hier nicht
- Grenze:     `maximumRecords` ist serverseitig bei 50 gedeckelt, lautlos

## OAI-PMH — Sammlungen und Einzelabruf
- URL:        https://helveticat.nb.admin.ch/view/oai/41SNL_51_INST/request
- Protokoll:  OAI-PMH 2.0
- Kann:       eine Sammlung seitenweise ausliefern, Einzelabruf über `GetRecord`
- Kann nicht: Volltextsuche — `ListRecords` verlangt ein `set`

**Metadatenformat:** `marc21` für 66 der 68 Sets; `oai_dc` nur für `RFN`,
`oai_qdc` nur für `RFN2`, `mods` und `etdms` für keines (gemessen 20.09.2026
über alle 68 Sets). `ListMetadataFormats` nennt alle fünf — es beschreibt, was
Alma kann, nicht was dieses Haus publiziert.

## Bekannte OAI-Sets
| Set         | Inhalt                                           |
|-------------|--------------------------------------------------|
| swissbook   | Das Schweizer Buch (Schweizerische Nationalbibliografie) |
| xsichler    | Sammlung zur Geschichte der Erziehung und Bildung |
| xrara       | Seltene Bücher (Helvetica Rara)                  |
| xdigicoll   | Alle digitalisierten Bücher                      |
| xmundart    | Sammlung zu Patois und Dialekten                 |
| xsgg        | Publikationen der Schweiz. Gesellschaft für Geschichte |
| xlivcar     | Auf Nutzeranfrage digitalisierte Bücher          |

Die jeweils aktuelle Liste liefert `heritage_list_nb_collections` (OAI-PMH ListSets).

## Verfügbare MCP-Tools
| Tool                          | Funktion                                  |
|-------------------------------|-------------------------------------------|
| `heritage_search_helveticat`  | Suche in der Nationalbibliografie         |
| `heritage_list_nb_collections`| Alle verfügbaren OAI-Sets auflisten       |
| `heritage_get_publication`    | Vollständige Metadaten einer Publikation  |

## Wichtiger Hinweis zu OAI-PMH
OAI-PMH unterstützt keine Volltextsuche. Die effektivsten Filter sind
Datum (`from_date`/`until_date`) und Sammlung (`set_spec`).
Für komplexe Suchen: https://www.helveticat.ch

## Nutzungsrechte
- Metadaten: Frei verwendbar (kommerziell und nicht-kommerziell)
- Digitalisate: Individuelle Lizenzprüfung erforderlich
"""


# ══════════════════════════════════════════════════════════════════════════════
#  PROMPTS
# ══════════════════════════════════════════════════════════════════════════════


@mcp.prompt()
def heritage_research_artist(
    artist_name: str,
    context: str = "allgemein",
) -> str:
    """Strukturierter Recherche-Prompt zu einer Schweizer Künstler·in.

    Args:
        artist_name: Name der zu recherchierenden Künstler·in
        context: Forschungskontext (z. B. 'Unterricht Sek I', 'Ausstellung', 'Monografie')
    """
    return f"""Führe eine strukturierte Recherche zu **{artist_name}** durch.
Kontext: {context}

## Schritt 1 — Basisrecherche SIK-ISEA
Rufe `heritage_search_artists` auf (query="{artist_name}").
Falls mehrere Treffer: `heritage_get_artist` für den relevantesten Eintrag.

## Schritt 2 — Quellenübergreifende Suche
Rufe `heritage_cross_search` auf (query="{artist_name}", sources=["sik_isea","snm","nb"]).
Notiere alle Treffer aus SNM und NB.

## Schritt 3 — Vertiefung
- Für interessante NB-Einträge: `heritage_get_publication` aufrufen
- Falls SNM-Treffer: `heritage_search_museum_datasets` für Sammlungsdetails

## Gewünschte Ausgabe
1. **Biografie**: Lebensdaten, Herkunft, Ausbildung, Kanton
2. **Künstlerisches Werk**: Technik, Epoche, wichtige Werke
3. **Museale Präsenz**: SNM-Sammlungen
4. **Bibliografie**: Relevante Publikationen aus Helveticat
5. **Relevanz für Kontext**: {context}

Antworte auf Deutsch, präzise und quellenbasiert. Zitiere SIK-IDs und OAI-Identifier."""


@mcp.prompt()
def heritage_find_educational_resources(
    topic: str,
    school_level: str = "Sekundarstufe I",
) -> str:
    """Prompt zur Suche nach Bildungsressourcen aus Schweizer Kulturerbe-Quellen.

    Args:
        topic: Thema für den Unterricht (z. B. 'Mittelalter', 'Schweizer Kunst', 'Migration')
        school_level: Schulstufe (z. B. 'Primarstufe', 'Sekundarstufe I', 'Gymnasium')
    """
    return f"""Suche Bildungsressourcen zum Thema **{topic}** für die **{school_level}**.

## Suchstrategie

1. **Überblick** — `heritage_cross_search` (query="{topic}", limit_per_source=5)
   → Verschaffe dir einen Überblick über alle drei Quellen

2. **Fachliteratur** — `heritage_search_helveticat` (query="{topic}", from_date="2000-01-01")
   → Neuere Publikationen bevorzugen

3. **Anschauungsmaterial** — `heritage_search_museum_datasets` (query="{topic}")
   → Museumsobjekte als didaktische Primärquellen

4. **Kunstbezug** — Falls relevant: `heritage_search_artists` (technique oder period passend zu "{topic}")

## Auswahlkriterien
- Altersgerecht für **{school_level}**
- Bezug zum Schweizer Lehrplan 21 / Bildungsplan Gymnasien
- Open Access oder über Schulbibliotheken zugänglich
- Schweizer Perspektive / lokaler Bezug bevorzugt

## Ausgabeformat
Strukturiere die Antwort nach:
1. 📚 Empfohlene Publikationen (mit NB-OAI-Identifikatoren)
2. 🏛️ Museumsobjekte als Unterrichtsmaterial (mit SNM-Ressourcen-Links)
3. 🎨 Künstlerische Beispiele (falls themenrelevant)
4. 🔗 Weiterführende Online-Ressourcen (Open Access)

Antworte auf Deutsch."""


# ══════════════════════════════════════════════════════════════════════════════
#  HEALTH-ENDPOINT (nur im HTTP-Transport sichtbar)
# ══════════════════════════════════════════════════════════════════════════════


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):
    """Liveness-Probe für Render / Kubernetes / Cloud Run."""
    from starlette.responses import JSONResponse

    return JSONResponse({"status": "ok", "service": "swiss-cultural-heritage-mcp"})


# ══════════════════════════════════════════════════════════════════════════════
#  HTTP-APP (Streamable HTTP) — CORS (SDK-004)
# ══════════════════════════════════════════════════════════════════════════════

DEFAULT_HTTP_PORT: Final[int] = settings.port


def cors_origins_from_env() -> list[str]:
    """Liest die erlaubten CORS-Origins aus ``MCP_CORS_ORIGINS`` (komma-separiert).

    Default ist eine leere Liste — also keine Cross-Origin-Freigabe. Browser-Zugriff
    erfordert das explizite Setzen der erlaubten Origins (kein Wildcard in Produktion).
    """
    return [o.strip() for o in settings.cors_origins.split(",") if o.strip()]


def inbound_allowed_hosts_from_env() -> list[str]:
    """Liest ``MCP_INBOUND_ALLOWED_HOSTS`` (komma-separiert)."""
    return [h.strip() for h in settings.inbound_allowed_hosts.split(",") if h.strip()]


def build_transport_security(host: str, port: int):
    """Host/Origin-Allow-List für den HTTP-Transport (SEC-005, eingehend).

    Unter mcp 2.x ist das ein per-App-Kwarg, und ihn *weglassen* ist nicht
    neutral: das SDK leitet aus dem ``host``-Argument der App einen Default ab und
    aktiviert bei loopback-artigem Wert automatisch ``127.0.0.1:*``. Da ``host``
    selbst auf ``127.0.0.1`` defaultet, traf das jeden Container mit
    ``MCP_HOST=0.0.0.0`` — jede Anfrage unter einem echten Hostnamen bekam
    HTTP 421. Vor der Migration ging ``host`` an den ``FastMCP``-Konstruktor, wo
    dieselbe Logik den echten Bind sah und den Schutz korrekt ausliess.

    Rückgabe ``None``, wenn keine Allow-List ableitbar ist — Nicht-Loopback-Bind
    ohne ``MCP_INBOUND_ALLOWED_HOSTS``. Eine geratene Liste reproduziert genau
    dieses 421, der Aufrufer warnt stattdessen.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    loopback = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    allowed = inbound_allowed_hosts_from_env()
    if allowed:
        # Loopback bleibt für Container-Health-Checks und Debugging erreichbar.
        hosts = set(allowed) | loopback
    elif host in ("127.0.0.1", "localhost", "::1"):
        hosts = loopback | {f"{host}:{port}"}
    else:
        return None

    # Konfigurierte CORS-Origins müssen auch die Transport-Prüfung passieren,
    # sonst weist der Server genau die Browser-Clients ab, die CORS erlaubt.
    # ``*`` ist hier nicht ausdrückbar (Origins werden literal verglichen).
    origins = {o for o in cors_origins_from_env() if o != "*"}
    origins |= {f"http://{h}" for h in hosts}
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=sorted(hosts),
        allowed_origins=sorted(origins),
    )


# Die Header, nach denen Spec 2026-07-28 eine Streamable-HTTP-Anfrage routet —
# in der Schreibweise des SDK (`mcp.shared.inbound`). Ein Browser darf einen
# nicht safelisteten Header gar nicht erst senden, wenn der Server ihn nicht in
# `Access-Control-Allow-Headers` nennt: ohne sie stirbt jede Cross-Origin-
# Anfrage am Preflight, vor dem ersten MCP-Byte. stdio- und Python-Clients
# kennen keinen Preflight und merken davon nichts — deshalb fiel es nicht auf.
#
# `Mcp-Param-*` fehlt bewusst: CORS kennt keinen Praefix-Wildcard, und kein
# Tool-Schema dieses Servers traegt eine `x-mcp-header`-Annotation.
CORS_ROUTING_HEADERS = ["Mcp-Method", "Mcp-Name", "Mcp-Protocol-Version"]


def build_http_app(
    cors_origins: list[str] | None = None,
    host: str = "127.0.0.1",
    port: int = 8000,
):
    """Baut die Streamable-HTTP-Starlette-App inkl. CORS-Middleware (SDK-004).

    ``Mcp-Session-Id`` wird via ``expose_headers`` freigegeben, damit Browser-Clients
    die Session-ID über mehrere Requests hinweg lesen und mitsenden können — ohne das
    bricht die Session-Kontinuität im Browser. ``allow_origins`` ist eine explizite
    Allow-List (kein ``*`` in Produktion), konfigurierbar über ``MCP_CORS_ORIGINS``.

    ``host`` muss die Adresse sein, an die uvicorn tatsächlich bindet — siehe
    :func:`build_transport_security`.
    """
    import logging

    from starlette.middleware.cors import CORSMiddleware

    security = build_transport_security(host, port)
    if security is None:
        logging.getLogger("swiss_cultural_heritage_mcp").warning(
            "DNS-Rebinding-Schutz ist AUS: Bind auf %s ist nicht Loopback und "
            "MCP_INBOUND_ALLOWED_HOSTS ist leer. Setze die Variable auf die "
            "Hostnamen, unter denen dieser Server erreichbar ist, damit Host und "
            "Origin geprüft werden.",
            host,
        )
    app = mcp.streamable_http_app(transport_security=security, host=host)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or [],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Mcp-Session-Id", "Content-Type", *CORS_ROUTING_HEADERS],
        expose_headers=["Mcp-Session-Id"],
    )
    return app


# ══════════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    # ARCH-004: Transport/Host/Port kommen aus Settings (MCP_TRANSPORT/MCP_HOST/
    # MCP_PORT); `--http` bleibt als bequemes CLI-Alias erhalten.
    if settings.transport == "http" or "--http" in sys.argv:
        import uvicorn

        # SEC-016: loopback-Default; der Container setzt MCP_HOST=0.0.0.0 explizit.
        # Der Bind geht an uvicorn *und* in die App: unter mcp 2.x leitet das SDK
        # seine Host-Allow-List aus dem App-Argument ab, weglassen hiess also
        # HTTP 421 auf jede echte Anfrage.
        app = build_http_app(cors_origins_from_env(), settings.host, settings.port)
        uvicorn.run(
            app,
            host=settings.host,
            port=settings.port,
            log_level=mcp.settings.log_level.lower(),
        )
    else:
        mcp.run()
