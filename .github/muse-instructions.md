# Environment File Handling

- Treat `.env` as sensitive. Never print, log, copy into responses, or commit any value from it.
- For `.env` inventory or comparison, emit variable names and counts only. Do not inspect values in command output.
- Do not change `.env` unless the current user explicitly asks for an edit. When asked, preserve every pre-existing value and append only requested missing keys.
- Do not copy credentials from `.env` into `.env.example`, source code, tests, documentation, issue comments, or commits.
- Keep `.env` ignored by Git; do not stage it or create secret-bearing backups.
- Use obvious placeholders or empty values in `.env.example`; explain which values require manual completion.
