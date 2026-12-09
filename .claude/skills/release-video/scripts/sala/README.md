# sala — live view of what the agents do (opt-in, off by default)

Copied from canal-curiosidades `sala/` (2026-12-05). Nothing here is wired: no `settings.json` was
touched and no hook is active until you add one.

Privacy: `hook.mjs` stores the agent name and a fixed label (`Working` / `Done`) in `status.json`
(git-ignored). It does not read or save prompts, commands, file paths or tool inputs. `server.mjs`
listens on 127.0.0.1 only.

Use it for a session:
1. `node .claude/skills/release-video/scripts/sala/server.mjs` then open http://127.0.0.1:4173
2. To feed it, add hooks yourself (user or project `settings.json`, or `settings.local.json`) for
   `SubagentStart`, `SubagentStop`, `UserPromptSubmit`, `Stop`, `PreToolUse`, each running
   `node <repo>/.claude/skills/release-video/scripts/sala/hook.mjs <Event>`. Remove them to turn it off.
3. Without hooks, drive it by hand: `node .../hook.mjs set investigador working "Working"`.

The drawn roster is the canal one (showrunner, investigador, guionista, productor-voz,
director-animacion, editor-render, community-seo). Other agent types show as the main session.
Set `SALA_AGENTS` (comma-separated ids) and edit `AG` in `index.html` to match this project's agents.
