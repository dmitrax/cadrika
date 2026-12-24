# cadrika

A media engine for macOS and Debian: it turns a raw recording into a finished package — the
full version, vertical clips, subtitles, chapters, a cover and a description. It runs on its
own from the command line and under AI agents. Agents propose, a person approves.

**Status:** groundwork. There is no engine code here yet.

## Licence

Source-available, not open source: [PolyForm Strict 1.0.0](LICENSE). You may read the code and
run it for noncommercial purposes. You may not use it commercially, change it or distribute it.
The licence text decides; this paragraph only summarises it.

## Contributions

Issues and outside pull requests are closed for now. Security problems can be reported privately
on the repository's Security tab.

## Working on a clone

Needs `git`, [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```
uv run --no-project --python 3.14 tools/setup_clone.py --no-private-words
uv run --no-project --python 3.14 -m unittest discover -s tests
```

The first command turns on the hooks in `.githooks/`. They run `tools/guard.py`, which passes
only code and its documentation. It refuses media, texts and project files made with the engine,
as well as Cyrillic, absolute home paths, large files and secrets.
