# Supabase-Sicherheit und Inbetriebnahme

Die Web-App verwendet Supabase Auth mit E-Mail/Passwort. Routen, Probe-Ergebnisse und Provider-Keys sind pro angemeldetem Konto getrennt. Der Edge Function Gateway verlangt ein JWT; zusätzlich validiert `probe-runner` den Token serverseitig. Der öffentliche Anon-/Publishable-Key ist nur Projektkennung und wird nie als Benutzeridentität behandelt.

## Ersteinrichtung

1. In Supabase E-Mail/Passwort-Anmeldung aktivieren und die Bestätigungs-/Redirect-URLs für die App setzen. Die Registrierung ist möglich; jedes Konto erhält nur Zugriff auf seine eigenen Daten.
2. In `webapp/.env.local` die Projektwerte eintragen. Diese Datei nicht committen:

   ```dotenv
   VITE_SUPABASE_URL=https://<project-ref>.supabase.co
   VITE_SUPABASE_ANON_KEY=<publishable-or-anon-key>
   ```

   Der `service_role`-Key gehört niemals in `VITE_*`, Browsercode oder Git.
3. Einmalig einen zufälligen 32-Byte Vault-Key erzeugen und als Edge Function Secret hinterlegen:

   ```bash
   supabase secrets set FRH_VAULT_KEK="$(openssl rand -base64 32 | tr -d '\n')"
   ```

   Den erzeugten Wert sicher speichern. Bei späteren Deployments denselben Wert weiterverwenden; ein Austausch ohne kontrollierte Migration macht vorhandene Ciphertexte unlesbar.
4. Migrationen anwenden und Function deployen:

   ```bash
   supabase link --project-ref <project-ref>
   supabase db push
   supabase functions deploy probe-runner
   ```
5. Frontend starten oder deployen. Anmeldung, Katalog-Laden, Schlüssel-Speichern und Health-Checks laufen erst mit einer bestätigten Supabase-Session.

## Auswirkungen auf vorhandene Daten

Die neue Vorwärtsmigration entfernt alte anonyme Lese-/Schreibrechte und richtet Owner-Isolation ein. Vorhandene Routen und Probe-Ergebnisse ohne zuordenbare Benutzer-ID bleiben privat und erscheinen nicht in neuen Konten; der Katalog kann pro Konto erneut geladen werden. Alte Vault-Ciphertexte werden gelöscht, weil sie mit einem bekannten Fallback-Key erzeugt worden sein können. Provider-Keys müssen danach erneut eingegeben werden.

## Bereits bereitgestellte verwundbare Version

Falls `probe-runner` zuvor öffentlich bereitgestellt war, behandle den damaligen Supabase-Service-Role-Key als kompromittiert: rotiere die Projekt-Keys in Supabase, bevor oder während du die abgesicherte Function erneut bereitstellst. Eine bloße Codeänderung widerruft einen zuvor offengelegten Key nicht.

## Prüfung

Die Edge-Function-Tests können lokal mit Deno ausgeführt werden:

```bash
cd webapp/supabase
deno test --frozen functions/probe-runner/security_test.ts
deno check --frozen functions/probe-runner/index.ts
```

Beide Befehle verwenden das eingecheckte `deno.lock` ohne Abhängigkeits-Updates.
