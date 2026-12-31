# Environment File Handling

- Treat `.env` as sensitive. Never print, log, copy into responses, or commit any value from it.
- For `.env` inventory or comparison, emit variable names and counts only. Do not inspect values in command output.
- When the user asks to add environment variables, edit `.env` directly, preserve every pre-existing value, and append only requested missing keys.
- Do not copy credentials from `.env` into source code, tests, documentation, issue comments, or commits.
- Keep `.env` ignored by Git; do not stage it or create secret-bearing backups.
- Do not create or restore `.env.example`; document variable names and safe defaults without storing credentials.
