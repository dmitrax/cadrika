# CLAUDE.md — cadrika

Project: cadrika

Public rules of the engine. A clone may carry private instructions in `CLAUDE.local.md`; that
file is ignored by git and never committed.

## Rules
- macOS and Debian from the first line; Windows is kept ready by CI. Everything OS-specific
  (paths, autostart, opening files, hardware encoders, secrets) lives in one module; no library
  that exists on one OS only.
- The engine is brand-neutral: no personal names, no company or product names. Brand and voice
  come from configuration, never from code.
- File, directory, branch and tag names are ASCII, always. Code, comments, documentation and
  commit messages are in English. Text in another language lives only in the data files that
  `tools/guard.py` lists.
- Every render is derived from the project's edit decision list. Nothing edits output files in
  place; source media is never modified.
- Whatever the viewer sees is confirmed by a human: who is who, which clips, covers, texts,
  publishing. Agents propose, a person approves.
- Logic in Python, not shell.
- Python via uv; dependencies pinned.
- Dependencies loaded into the process carry permissive licences only. GPL programs run as
  separate processes. No model weights under a noncommercial licence.
- Commit messages follow Conventional Commits.

## Checks
- `tools/guard.py` runs from the git hooks. Never skip it with `--no-verify`.
- A new rule in the guard comes with a test where the guard must refuse.
- The guard passes only the kinds of files it lists. A new kind, or a single file in
  `LISTED_FILES`, is added only with the owner's word.
- Test data is synthetic. Recordings of real people are never used in this repository.

## Do not
- Never push without the owner's explicit word.
- Never commit anything made with the engine or for it: recordings, video, images, covers,
  texts, subtitles, transcripts, project files, personal data. The repository holds code and its
  documentation only; projects and their output live outside it.
- Never stop processes by pattern (`pkill -f …`) — only the PIDs this session started.
