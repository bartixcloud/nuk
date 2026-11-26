# nuk-Konsole: Snapshot aus nuk, nukview als Dashboard und MCP App (Design)

Status: von Jona freigegeben, 2026-11-26 (Ansatz A, Repo bartixcloud, privat). Vorbedingung ist eine
Auth-Schicht in bartixcloud (siehe Abhängigkeiten).

## Anlass

nuk wurde als Kommandozeilenwerkzeug gebaut, benutzt wird es aber überwiegend von Agenten (vor allem
Claude), und zusammen mit seinen Facilities ist es eine eigene, abgespeckte Supabase: nuk orchestriert,
die Facilities liefern Ingress, Auth, Daten und Logging. Der Zustand dieser Plattform ist heute über
CLI-Ausgaben, JSON-Dateien auf dem Host, GitHub-Actions-Logs, Traefik-Dashboard, vmui/Grafana und
Spiegel verstreut. Jona will ihn gebündelt und übersichtlich sehen, als Dashboard, das in Claude als
MCP App läuft. Vorbild ist Supabase Studio: eine Konsole pro Org.

## Was Jona sehen will (seine Worte, geordnet)

- was deployt ist, auf welchem Tag, aus welchem Repo
- was mit den Secrets ist
- die Logs
- den Zustand der Runner

nukview soll dafür einbezogen und ausgebaut werden.

## Ziele

- Ein Dashboard pro Org, das die Plattform in einer Ansicht zeigt: Deployments, Converge und
  Vertrauen, Facilities, Routen, Datenbanken, Secrets, Logs, Runner.
- Dasselbe Dashboard rendert als MCP App in Claude Desktop und claude.ai und als Webseite im Browser.
- Jedes Panel ist zugleich ein Lese-Tool mit strukturierter Ausgabe, das ein Agent ohne UI benutzen
  kann (Claude Code rendert keine MCP Apps und bekommt dieselben Daten als Text/JSON).
- Die Daten, für die man Rechte auf dem Host braucht, erzeugt nuk selbst, bereinigt, als Snapshot.
  Der öffentlich erreichbare Teil sieht nur diesen Snapshot und die Lese-APIs der Facilities.
- Version 1 läuft auf ekd-akd. Der Vertrag ist von Anfang an für mehrere Hosts ausgelegt, damit
  astrocloud in Phase 2 ohne Vertragsbruch dazukommt.

## Nicht-Ziele (Version 1)

- Keine schreibenden Aktionen (apply, rollback, delete, db purge, Secrets ändern). Das
  Vertrauensmodell von nuk bleibt unverändert: geschrieben wird über signierte Tags und CI.
  Spätere Schreibwege laufen, wie in der nukview-Roadmap (Phase 3) schon festgehalten, über GitHub
  (PR oder `workflow_dispatch`), nie über Rechte aus dem Web.
- astrocloud (Phase 2, siehe unten).
- Soll/Ist gegen git (Spiegel), Metriken, Storage, Realtime: Supabase-Panels ohne Gegenstück bleiben
  draußen.
- Ein Tag pro App: per CI deployte Apps haben keinen; v1 zeigt Commit, Digest und App-Version.

## Anti-Ziele (wäre ein Fehlschlag, auch wenn es funktioniert)

- Ein Secret-Wert verlässt den Host, in irgendeiner Form (auch gekürzt, gehasht oder im Log).
- Der öffentlich erreichbare Container bekommt den Docker-Socket, `/etc/nuklaut`, `/opt/nuklaut/secrets`
  oder sonst Root-äquivalente Rechte.
- Die Konsole implementiert nuk-Logik (Render, Drift, Health) ein zweites Mal statt sie von nuk zu
  beziehen. Das ist genau das Problem, das `status.py` als Port von `nuk.ts` schon einmal lösen musste.
- Ein Fehler in der Konsole beeinflusst Deploys. Sie ist reiner Leser; fällt sie aus, läuft alles weiter.
- Das Dashboard zeigt „alles grün“, wenn eine Quelle nicht erreichbar ist. Fehlende Quellen werden
  sichtbar markiert, nie stillschweigend weggelassen (fail closed, never silent).

## Ausgangslage

### nuk (v2.14.1, `bartixcloud/nuk`)

- Maschinenlesbar heute: `nuk status --json` (`__init__.py:1107`, Felder in `status.py`),
  `/var/lib/nuk/converge-status.json` (`records.py:135`), `/var/lib/nuk/releases/<name>.jsonl`.
- Lücken: kein Container-Zustand im JSON, kein `kind`/`provides`/`health`/`placement` pro App,
  Facility-Health nur indirekt als `converge.sources.*.manifests[].result` plus `converge.logging`.
- `nuk status --json` hat Konsumenten (Spiegel, nukview-Typen). Es bleibt kompatibel.

### nukview (v0.3.0, `astrojones/nukview`)

- SvelteKit + adapter-node, 484 Zeilen, eine Seite, letzter Commit 2026-10-17.
- Liest selbst `/opt/nuklaut:ro`. Die Datenschicht (`src/lib/server/nuk.ts`) ist inzwischen in nuk
  portiert und wird ersetzt, nicht ausgebaut.
- Sicherheitsbefund: der Mount `/opt/nuklaut:ro` enthält `/opt/nuklaut/secrets/` (`<app>.env`,
  `<app>-db.env`, Modus 0600). Der Kommentar in `docker-compose.yml` („Secrets … NOT mounted“) stimmt
  nicht; geschützt sind die Dateien nur durch Dateirechte. Der neue Aufbau entfernt diesen Mount.
- Deployt sich selbst über die eigene App-CI (`build-images.yml` → `deploy-nuklaut.yml`, `nuk-apply`)
  nach `nuk.astrojones.de`; letzter erfolgreicher Deploy 2026-07-08, seitdem keine Build- oder
  Deploy-Läufe. Ob der Container noch läuft, ist auf dem Host nicht geprüft. Er läuft als `USER node`
  (uid 1000); ob das mit dem Eigentümer der 0600-Secret-Dateien zusammenfällt, ist ebenfalls ungeprüft.
- Image: `ghcr.io/astrojones/nukview/nukview`, Repo privat.

### ekd-akd (Ziel von Version 1)

- Ein Host `akd-controller`, Rolle `all-in-one`, nuk 2.14.0, eine Source, Converge alle 5 min.
- Facilities: ingress (Traefik), auth (Authentik als Deployment `oauth`), nuklaut-data (pgvector,
  Redis), logging (VictoriaLogs Betrieb + Audit, Alloy, logs-mcp, täglicher Abdeckungs-Check
  `/var/lib/logging/abdeckung.json`), opencode.
- Apps: akd-digital, leitstand (über infra); akd-gw, oauth, path2ai, akd-moodle-validator, coyo-mcp
  (über App-CI, in Spiegel „unverwaltet“).
- Runner: 2 persistente Runner auf der Box, Label `akd`.
- Auth-Muster für MCP-Dienste: `ekd-akd/akd-auth` v0.1.0 (FastMCP `OIDCProxy` gegen Authentik,
  Claude-Redirects, verschlüsselte Ablage, Gruppen-Prüfung, fail-closed), umgesetzt nach dem
  Auth-Vertrag in `ekd-akd/oauth`. Noch nicht auf main eines Konsumenten: akd-gw pinnt
  `fastmcp>=3.0,<4` ohne akd-auth; die Umstellung läuft in den `*-wt-akd-auth`-Worktrees. akd-auth ist
  privat und wird als git-Abhängigkeit mit Token und BuildKit-Secret bezogen.

## Ansätze

| | Ansatz | Abwägung |
|---|---|---|
| **A (gewählt)** | nuk erzeugt einen bereinigten Snapshot auf dem Host; nukview liest nur Snapshot und Facility-APIs und bietet `/mcp` plus Browser-UI | Rechte bleiben in nuk, der öffentliche Teil sieht nur bereinigte Daten, eine UI, Tools für Agenten. Kostet eine nuk-Änderung; Snapshot ist bis zu einer Minute alt. |
| B | nukview bekommt zusätzlich `docker.sock` und `/var/lib/nuk` | Am schnellsten, aber ein öffentlich erreichbarer Container mit Docker-Socket ist Root auf dem Host, und nuk-Logik wird erneut in TypeScript nachgebaut. |
| C | `nuk mcp` als Python-Daemon pro Host, nukview daneben | Widerspricht „No daemon“, zwei UIs, keine hostübergreifende Sicht. |

Jona hat A gewählt, weil die Rechte in nuk bleiben und nukview ausgebaut statt ersetzt wird.

## Entwurf

### Überblick

```
Host (Rechte)                              nukview-Facility (keine Host-Rechte)          Clients
─────────────                              ────────────────────────────────────          ───────
nuk snapshot ──► /var/lib/nuk/snapshot/ ─ro─► Snapshot-Leser ─┐
  (Timer 60 s,     snapshot.json             Log-Adapter ─────┼─► Tools (pydantic) ─► /mcp ──► Claude Desktop / claude.ai (MCP App)
   Ende Converge)                            Runner-Adapter ──┤                    │           Claude Code (Text)
                                             Facility-APIs ───┘                    └─► /api ──► Browser (dieselbe UI)
```

### Teil 1: `nuk snapshot` (in `bartixcloud/nuk`)

Neuer Befehl `nuk snapshot`, läuft als root auf dem Host. Er schreibt atomar (temp + rename)
`/var/lib/nuk/snapshot/snapshot.json` (Verzeichnis 0755, Datei 0644). Ein Verzeichnis statt einer
Datei, weil ein Bind-Mount einer einzelnen Datei nach `rename` am alten Inode hängen bleibt.

Aufgerufen wird er (Entscheidung von mir, ∵ Container-Zustand ändert sich zwischen Converge-Läufen):

- am Ende jedes `nuk converge` (auf allen Exit-Pfaden, wie `converge-status.json`),
- von einem eigenen `nuk-snapshot.timer` alle 60 s.

Den Timer liefert das Infra-Repo aus, wie heute `nuk-converge.timer` (`infra/host/systemd/`,
installiert von `host/vorbereiten.sh`). nuk liefert keine systemd-Units (meine Entscheidung,
∵ bestehende Arbeitsteilung; ohne Timer bleibt der Snapshot über den Converge-Lauf trotzdem aktuell).
Das Upgrade der Box auf die nuk-Version mit `nuk snapshot` ist ein manueller Host-Schritt
(Pin in `vorbereiten.sh`).

Der Vertrag ist ein pydantic-Modell in nuk (`apiVersion: nuk/v1`, `kind: Snapshot`), aus dem ein
JSON-Schema erzeugt und eingecheckt wird. Die Konsole importiert die Modelle aus nuk (git-Tag als
Abhängigkeit), statt sie nachzubauen. Unbekannte Felder werden toleriert, damit Versionsabstand
zwischen Hosts nicht bricht.

Inhalt (Felder sind Vorgaben, Namen darf der Builder schärfen):

```yaml
apiVersion: nuk/v1
kind: Snapshot
generatedAt: <iso>
nukVersion: 2.15.0
host: {name, role, tenant, privateIp}
converge:            # aus converge-status.json übernommen, unverändert in der Bedeutung
  appliedAt, reapWarnings[], logging{healthy, detail}, error
  sources: {<src>: {result, error, tag, commit, verify, apply[], manifests[], rendered[], refusedRoutes[]}}
apps:                # eine Zeile pro Verzeichnis unter deployments/, Facilities eingeschlossen
  - name, kind: Deployment|Facility, managedBy: source:<src>|ci   # ci = nicht aus einer Source
    source{repo, branch, unsigned}, commit, commitUrl, version, imageDigest
    placement{role, host}, provides[], health{containers[], healthy, detail}
    containers[{service, colour, state, health, image, imageDigest, startedAt, restarts}]
    ingress[{host, service, port, path, auth, router, rendered: bool}]
    drift: in-sync|drift|unknown
    databases{postgres, redis, driver, scratch, attachTo[]}
    releases[{repo, branch, commit, imageDigest, appliedAt}]   # die letzten 20, wie releases/*.jsonl
    secrets: [SecretRef]
databases:           # aus `nuk db ls`
  - {app, kinds[], state: deployed|retained}
errors: [str]        # was der Snapshot nicht erheben konnte, pro Quelle benannt
```

`managedBy` ermittelt nuk aus `converge-status.sources.*.manifests[].name`; was dort nicht
vorkommt, ist per CI deployt.

**Secrets, nie Werte.** `SecretRef` beschreibt jede Secret-Quelle einer App:

```yaml
- kind: secretRef | sopsFile | db           # db = <app>-db.env, von nuk erzeugt
  path: /opt/nuklaut/secrets/akd-digital.env   # auch /etc/nuklaut/secrets/* (install.secretVars) und tree-relative sops-Pfade
  present: true
  mtime: <iso>
  mode: "0600"
  owner: deploy
  keys: [DATABASE_URL, SMTP_HOST, ...]      # nur Namen
  ageKeyPresent: true                       # nur bei sopsFile: /etc/nuklaut/age.d/<tenant>.key vorhanden
  injectedInto: [app, worker]               # Services, die nuk tatsächlich verdrahtet
```

`injectedInto` berechnet nuk mit derselben Logik wie beim Rendern von `compose.override.yml`
(`envFrom` geht nur an Ingress-Services, DB-URLs nach `attachTo`/`attachAll`), nicht aus dem Manifest
abgelesen.

Schlüsselnamen liest nuk aus Env-Dateien zeilenweise bis zum ersten `=`. Bei sops-Dateien stehen die
Namen im Klartext und die Werte verschlüsselt; nuk entschlüsselt dafür nichts. Ein Test stellt sicher,
dass im Snapshot kein Wert aus einer Fixture-Secret-Datei vorkommt (Werte mit markanten Mustern in die
Fixtures legen und den serialisierten Snapshot danach durchsuchen).

`nuk status --json` bleibt in Form und Bedeutung unverändert. Ob es intern aus derselben Erhebung
gespeist wird, entscheidet der Builder.

### Teil 2: nukview wird die Konsole (Repo zieht von `astrojones/nukview` nach `bartixcloud/nukview`, privat)

**Stack.** Das Backend wird Python mit FastMCP 4.x; die Untergrenze legt die Auth-Schicht fest. Die
Ansichten bleiben Svelte 5. Das ist meine Entscheidung, aus drei Gründen:

1. FastMCP unterstützt MCP Apps (`fastmcp.apps.AppConfig`, `ui://`-Ressourcen) und strukturierte
   Tool-Ausgabe.
2. Die Auth-Schicht für MCP-Dienste ist FastMCP: heute `akd-auth`, künftig ihr Kern in bartixcloud.
3. Der Snapshot-Vertrag ist ein pydantic-Modell aus nuk und wird direkt importiert.

SvelteKit/adapter-node und `src/lib/server/nuk.ts` entfallen.

**Tools.** Jedes Panel ist ein Tool mit pydantic-Rückgabe, für Modell und App sichtbar. Alle
verweisen auf dieselbe UI-Ressource `ui://nukview/console.html`. Die Benennung ist meine Entscheidung:
englisch, wie die nuk-Befehle; UI-Texte deutsch, wie die ekd-akd-Artefakte.

| Tool | Liefert | Quelle |
|---|---|---|
| `overview` | Ampel je Bereich, Zahl der Apps/Facilities, letzter Converge, Fehler je Quelle | Snapshot + Adapter |
| `deployments(name?)` | Apps mit Repo, Source-Tag, Commit, Digest, Version, Host, Container, `managedBy` | Snapshot |
| `releases(name)` | Release-Historie einer App | Snapshot |
| `converge` | pro Source: Tag, signiert/`UNVERIFIED`, Ergebnis, abgelehnte Manifeste und Routen, Reap-Warnungen | Snapshot |
| `facilities` | Facilities mit `provides`, Health, Image-Versionen, eigene UI-Links (Traefik, vmui, Authentik) | Snapshot |
| `routes` | Host → App/Service, Auth-Gate, gerendert ja/nein, Probe; Routen ohne Gate hervorgehoben | Snapshot + HTTPS-Probe der Konsole |
| `databases` | pro App Postgres/Redis, Treiber, scratch, verwaiste (retained) DBs | Snapshot |
| `secrets(app?)` | `SecretRef`s pro App, fehlende oder alte Dateien hervorgehoben | Snapshot |
| `logs(service?, query?, since="1h", limit=200)` | Logzeilen; Voreinstellung: Fehler der letzten Stunde | Log-Adapter |
| `log_coverage` | Abdeckung: liefert jeder Container Logs, Verlustzähler, Plattenlimits | `abdeckung.json` |
| `runners` | Runner mit online/offline, belegt, Labels | Runner-Adapter |

Daneben gibt es App-Tools (`visibility: ["app"]`) für Nachladen und Blättern, z. B. `logs_page`.
`visibility` ist keine Sicherheitsgrenze; jedes Tool liest nur, und die Authentifizierung gilt für
alle gleich.

**UI.** Eine Svelte-SPA mit Reitern pro Panel, gebaut als eine einzige HTML-Datei (Inline-JS/CSS,
damit die Standard-CSP der MCP Apps ohne `resourceDomains` reicht). Die SPA spricht über eine kleine
Transportschicht:

- in der MCP App: `@modelcontextprotocol/ext-apps` (Tool-Ergebnis empfangen, weitere Tools aufrufen),
- im Browser: `fetch('/api/<tool>')`, das dieselben Python-Funktionen als JSON ausliefert.

Kein direkter Netzwerkzugriff aus dem iframe (`connectDomains` leer).

**Adapter** (alle Lesen, alle mit Zeitlimit, Fehler werden als Quelle-nicht-erreichbar zurückgegeben):

- *Log-Adapter:* Schnittstelle `LogBackend` mit `query(service, query, since, limit)`.
  - v1: VictoriaLogs (LogsQL, `/select/logsql/query`), nur die Betriebsinstanz mit pseudonymisierten
    Daten. Die Audit-Instanz bleibt draußen (meine Entscheidung, ∵ 90 Tage Rohdaten, Zugriff gehört
    enger gefasst als das Dashboard).
  - Phase 2: Loki (LogQL).
  - Netz: die Konsole tritt *nicht* `logging-store` bei. Dieses Netz hat keine Authentifizierung und
    trägt auch `victorialogs-audit` (Delete-API nur über `deleteAuthKey`), den Alloy-Admin-Port und
    Traefik. Stattdessen bekommt die Logging-Facility einen kleinen Lese-Proxy (nginx) in einem neuen
    Netz `logs-read`, der nur `GET /select/logsql/*` an die Betriebsinstanz durchlässt (meine
    Entscheidung, ∵ sonst schützt allein der Code der Konsole die Audit-Daten). Das ändert die
    Logging-Compose in `ekd-akd/infra`.
- *Abdeckung:* `/var/lib/logging/abdeckung.json` read-only gemountet.
- *Runner-Adapter:* GitHub-API `GET /orgs/{org}/actions/runners` (Status, busy, Labels), gecacht 30 s.
  Ein „letzter Job“ pro Runner entfällt in v1: `runner_name` steht nur in `/runs/{id}/jobs`, das
  wären Aufrufe pro Run über alle Org-Repos. Token: eine eigene, nur lesende GitHub-App
  `akd-konsole` (Org-Berechtigung „Self-hosted runners: read“), Schlüssel sops-verschlüsselt in
  `ekd-akd/infra` (meine Entscheidung, ∵ der Schlüssel von `akd-leitstand` soll nicht in einen
  zweiten Dienst wandern). Die App legt Jona an.
- *Probe:* HTTPS-HEAD je Ingress-Host, wie `nuk status --probe`, aus der Konsole heraus.

**Was die Konsole mountet:** `/var/lib/nuk/snapshot/` (ro) und `/var/lib/logging/abdeckung.json` (ro).
Sonst nichts vom Host. Kein `/opt/nuklaut`, kein Docker-Socket.

**Zugriff und Audit.** Die Konsole ist eine administrative Oberfläche im Sinne des Auth-Vertrags
(meine Einordnung). Zugelassen ist nur die Gruppe `akd-admins`, auf beiden Kanälen. `/api` prüft den
Gruppen-Claim selbst und verlässt sich nicht allein auf Forward-Auth. `/mcp` braucht eine
konfigurierte Gruppe (fail-closed). Jeder Tool-Aufruf und jeder `/api`-Aufruf wird mit Identität,
Tool, Parametern und Ergebnis-Status als Audit-Ereignis per OTLP an die Audit-Instanz geschrieben.

### Teil 3: Deployment als Facility (in `ekd-akd/infra`)

`facilities/nukview.yml` als `kind: Facility`, Placement `all-in-one`, `health.containers: [nukview]`.
Es stellt nichts bereit (`provides` leer).

Host `konsole.test.a-kd.net`, mehrere Ingress-Einträge auf denselben Service (nuk nimmt einen
`path` pro Eintrag, Reihenfolge über `priority`):

- Ohne Forward-Auth, Authentifizierung per Bearer-Token durch den FastMCP-`OIDCProxy` (über die
  Auth-Schicht aus bartixcloud, mit Claude-Redirects): `/mcp` und alle Pfade, die der Proxy selbst bedient, also `/.well-known/*`,
  `/authorize`, `/token`, `/register`, `/consent` und der Callback. Die genaue Liste ergibt sich aus
  der eingesetzten FastMCP-Version und wird im Test gegen die Routen des Proxys geprüft.
- Mit `auth: oauth` (Authentik Forward-Auth), niedrigere Priorität: der Rest (`/`, `/api`).

In `ekd-akd/oauth` braucht das nach Vertrag V6 zwei Provider: einen `forward_single`-Proxy-Provider
für den Browser (der domainweite `forward_domain`-Provider kann eine einzelne Subdomain nicht auf eine
Gruppe beschränken) und einen OAuth2-Provider für `/mcp`, dazu Einträge in `roles.yaml` und
`outpost.yaml`.

Voraussetzung: Die Auth-Schicht aus bartixcloud (siehe Abhängigkeiten) ist fertig und in mindestens
einem Dienst auf main im Einsatz. Bis dahin baut die Konsole nicht auf einem ungetesteten Pfad auf.

Image: `ghcr.io/bartixcloud/nukview` (privat), Tag gepinnt im Facility-Manifest. Facilities werden über
Tags ausgerollt, nicht über `latest`. Die Box braucht ein Lese-Token für die Packages von bartixcloud
(siehe Entscheidungen von Jona).

### Fehlerverhalten

- Snapshot fehlt oder ist älter als 3 Minuten: Banner „Snapshot veraltet seit …“, alle Panels aus dem
  Snapshot grau statt grün.
- Ein Adapter scheitert: nur sein Panel zeigt den Fehler mit Grund. `overview` führt die Quelle als
  nicht erreichbar.
- Keine Authentifizierung konfiguriert: Start verweigert (die Auth-Schicht ist fail-closed).

## Phase 2: astrocloud (nicht Teil von Version 1)

Der Vertrag trägt `host`, `role` und `tenant`, damit die Konsole mehrere Snapshots zusammenführen
kann. Vor astrocloud nötig:

1. nuk-Upgrade von 2.11 auf eine Version mit `nuk snapshot`.
2. Ein Transportweg für die Snapshots der VMs (Pull über das private Netz oder Push an die Konsole).
3. Authelia ist aktiviert, nach den Aktivierungsbedingungen in
   `platform/docs/superpowers/specs/2026-09-16-authelia-auth-facility-design.md` §9. Bis dahin blockt
   `auth: oauth` dort. Die Auth-Schicht muss Authelias feste Clients ohne DCR unterstützen.
4. Ein Loki-Adapter.
5. runner-broker als zweite Runner-Quelle.

## Dem Builder überlassen

- Genaue Feldnamen im Snapshot, solange die Bedeutung oben erhalten bleibt.
- Ob `nuk status --json` intern auf die Snapshot-Erhebung umgestellt wird.
- Aufteilung der Svelte-Komponenten, Gestaltung der Reiter, Paging der Logs.
- Cache-Zeiten der Adapter innerhalb der genannten Größenordnung.
- Teststrategie, mit zwei Pflichttests: kein Secret-Wert im Snapshot; die Konsole startet nicht ohne
  Auth.

## Entscheidungen von Jona

- **Repo:** nukview zieht nach bartixcloud, privat (2026-11-23).
  - Image: `ghcr.io/bartixcloud/nukview`, privat.
  - Folge: Die ekd-akd-Box braucht ein Lese-Token für die Packages von bartixcloud. Es ist das erste
    private bartixcloud-Artefakt, das ekd-akd bezieht; nuk und runner-broker sind öffentlich.
- **Auth zuerst klären** (Jonas Vermutung, von der Bestandsaufnahme gestützt):
  - bartixcloud kann nicht von `ekd-akd/akd-auth` abhängen, das wäre die falsche Richtung (die
    Plattform-Org hinge vom Tenant ab).
  - astrocloud hat heute kein funktionierendes Auth: Authentik ist entfernt, Authelia geplant, aber
    zurückgestellt (`platform/docs/superpowers/specs/2026-09-16-authelia-auth-facility-design.md`).
  - Die Konsole baut deshalb auf einer Auth-Lösung auf, die in bartixcloud lebt; siehe Abhängigkeiten.

## Abhängigkeiten

Die Konsole setzt voraus, dass bartixcloud eine IdP-neutrale Auth-Schicht für MCP-Dienste hat
(OIDC-Proxy für Claude-Connectors, Gruppen-Prüfung, fail-closed). Sie muss mit Authentik (ekd-akd)
und Authelia (astrocloud, nur statische Clients ohne DCR) funktionieren. Wie sie aussieht, ist ein
eigenes Design.

## Schritt 0 vor dem Bau

Das alte Deployment auf `nuk.astrojones.de` wird vor dem ersten Push geprüft und nach Jonas OK
stillgelegt (eigene Session). Gründe: Der alte Container mountet `/opt/nuklaut` samt `secrets/`, und
die alte App-CI in `astrojones/nukview` würde sonst automatisch ausrollen. Nach dem Umzug nach
bartixcloud wird das alte Repo archiviert, damit seine Workflows nicht mehr laufen.

## Entscheidungen von mir, zur Prüfung

- Python/FastMCP-Backend, Svelte bleibt für die Ansichten
- Snapshot-Timer liefert das Infra-Repo aus, nicht nuk
- Audit-Instanz bleibt draußen; Logs über einen Lese-Proxy statt über `logging-store`
- eigene GitHub-App `akd-konsole` für die Runner; „letzter Job“ entfällt in v1
- nur `akd-admins`; jeder Aufruf wird auditiert
- Tool-Namen englisch, UI-Texte deutsch
