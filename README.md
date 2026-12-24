# EnkelPC

En enkel, trygg og norsk Windows-assistent for både vanlige brukere og deg som vil ha en enklere PC-hverdag.

## Kjør på Windows 11 (Python 3.11)

1. Opprett eller aktiver et virtuelt miljø i mappen:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```
2. *(Valgfritt)* Kopier `.env.example` til `.env` og legg inn `GEMINI_API_KEY`.
   EnkelPC fungerer også rett ut av boksen **uten** API-nøkkel (lokal modus).
3. Start appen:
   ```powershell
   .\.venv\Scripts\python.exe main.py
   ```

## Sikkerhetsprinsipper
- **Fast godkjent liste:** Ingen frie shell-kommandoer.
- **Total sperre mot fjernstyring:** AnyDesk, TeamViewer, QuickSupport, Hurtighjelp m.fl. blokkeres både på URL-, app- og installasjonsnivå.
- **100 % lokal lenkesjekk:** Sender aldri nettverksforespørsler til ukjente lenker.
- **Bekreftelse først:** Installasjoner, strømhandlinger, Wi-Fi-bytte, skjermbilder og filutdrag krever alltid tydelig brukerbekreftelse.
