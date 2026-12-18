# Private Updater

Updates für eigene Integrationen und Dashboard-Karten aus **privaten** GitHub-Repositories, so wie HACS sie für öffentliche Repos liefert. Jedes ausgewählte Repo wird zu einer `update`-Entität und erscheint unter *Einstellungen → Updates*, mit Release-Notes und „Installieren“-Button.

## Was als Repo erkannt wird

Angeboten werden eigene Repos mit einer `hacs.json` im Wurzelverzeichnis und

| Aufbau | Art | Installiert nach |
|---|---|---|
| genau ein Ordner `custom_components/<domain>/` | Integration | `/config/custom_components/<domain>/` |
| ein Ordner `dist/` | Karte | `/config/www/private_updater/<repo>/` |

**Version:** das neueste GitHub-Release (Tag `v1.2.0` → Version `1.2.0`). Hat ein Repo keine Releases, gilt der letzte Commit auf dem Standard-Branch (kurzer SHA, z. B. `3e7e974`); jeder andere Commit zählt dann als Update.

**Installierte Version:** Bei Integrationen mit Releases liest der Updater die `version` aus der `manifest.json` auf der Platte. Damit erkennt er auch Versionen, die per Hand oder über HACS installiert wurden. In allen anderen Fällen merkt er sich, was er selbst installiert hat. Vorher steht die Entität auf „unbekannt“.

GitHub wird alle 3 Stunden abgefragt.

## Einrichtung

1. Auf GitHub unter *Settings → Developer settings → Fine-grained tokens* ein Token anlegen:
   - *Repository access*: die gewünschten Repos (oder alle eigenen)
   - *Permissions*: **Contents** und **Metadata**, jeweils *Read-only*
2. Diesen Updater einmalig von Hand installieren: `custom_components/private_updater` nach `/config/custom_components/` kopieren und Home Assistant neu starten. Danach kann er sich selbst aktualisieren, wenn sein eigenes Repo ausgewählt ist.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → Private Updater*, Token eingeben und Repos auswählen. Die Auswahl lässt sich später in den Optionen ändern.

## Installieren und Neustart

- **Integrationen:** Nach der Installation erscheint unter *Einstellungen → Reparaturen* der Hinweis „Neustart für … nötig“. Über „Reparieren“ startet Home Assistant nach einer Bestätigung neu; ein Neustart erledigt alle offenen Hinweise auf einmal. Die neue Version läuft erst nach einem Neustart.
- **Karten:** Die Datei liegt danach unter `/local/private_updater/<repo>/<datei>.js`. Einmalig unter *Einstellungen → Dashboards → Ressourcen* als JavaScript-Modul eintragen, z. B. `/local/private_updater/ha-demo-card/demo-card.js`. Nach einem Update setzt der Updater an dieser Ressource `?v=<Version>`, damit der Browser die neue Datei statt der gecachten lädt (nur im Storage-Modus, andere Ressourcen bleiben unberührt); danach reicht ein Neuladen des Browsers. Gab es `/config/www` vorher noch nicht, ist nach der ersten Karten-Installation einmal ein Neustart nötig, denn Home Assistant stellt `/local/` nur bereit, wenn der Ordner beim Start existiert.

Der Ordner wird beim Installieren komplett ersetzt. Dateien, die nur lokal existieren, sind danach weg. Bricht der Download ab, bleibt die alte Version unverändert.

## Umstieg von HACS

Integrationen, die bisher über HACS kamen, erkennt der Updater an der `manifest.json` sofort. Damit sie nicht doppelt als Update auftauchen, das Repo danach aus HACS entfernen. HACS kann dabei die installierten Dateien löschen. Deshalb danach über die Update-Entität des Updaters erneut installieren und neu starten.

Bei Karten ändert sich die Ressourcen-URL von `/hacsfiles/<repo>/…` auf `/local/private_updater/<repo>/…`. Also einmal über die Update-Entität installieren und dann die Ressource umstellen.

## Grenzen

- Keine Auswahl älterer Versionen und kein Backup vor dem Installieren
- Add-ons werden nicht unterstützt. Die laufen über den Add-on-Store.
- Repos mit mehreren Integrationen in `custom_components/` werden nicht angeboten.

## Entwicklung

```bash
pip install -r requirements_test.txt
pytest
```

Die reine Logik (Repo-Erkennung, Versionen, sicheres Entpacken) liegt ohne HA-Abhängigkeiten in `engine.py`.
