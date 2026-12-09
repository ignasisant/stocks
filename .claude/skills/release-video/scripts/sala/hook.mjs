// Opt-in Claude Code hook: updates sala/status.json with what each agent is doing.
// Copied from canal-curiosidades/sala/hook.mjs. Privacy change: it records the agent name and a
// fixed state label only. Prompt text, commands, file paths and tool inputs are never read or stored.
// Usage (from a settings.json you edit yourself, see README.md): node sala/hook.mjs <Event>
// Manual: node sala/hook.mjs set <agent> <working|idle> "fixed label"
import fs from 'fs'; import path from 'path'; import { fileURLToPath } from 'url';
const file = path.join(path.dirname(fileURLToPath(import.meta.url)), 'status.json');
// Roster ids drawn by index.html; any other agent_type is shown as the main session.
const KNOWN = (process.env.SALA_AGENTS || 'showrunner,investigador,guionista,productor-voz,director-animacion,editor-render,community-seo').split(',');
const load = () => { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return { agents: {}, log: [] }; } };
function set(agent, state, msg) {
  const s = load(); s.agents ||= {}; s.log ||= [];
  const prev = s.agents[agent];
  s.agents[agent] = { state, msg: msg ?? (state === 'idle' ? '' : prev?.msg || ''), ts: Date.now() };
  if (msg && (!prev || prev.msg !== msg || prev.state !== state)) s.log.unshift({ ts: Date.now(), agent, msg: `${state === 'idle' ? '✔ ' : ''}${msg}` });
  s.log = s.log.slice(0, 60);
  fs.writeFileSync(file, JSON.stringify(s));
}
try {
  const [, , ev, a1, a2, a3] = process.argv;
  if (ev === 'set') { set(a1, a2, a3); process.exit(0); }
  let raw = ''; try { raw = fs.readFileSync(0, 'utf8'); } catch { }
  const j = raw ? JSON.parse(raw) : {};
  const who = KNOWN.includes(j.agent_type) ? j.agent_type : 'showrunner';
  switch (ev) {
    case 'SubagentStart': set(who, 'working', 'Working'); break;
    case 'SubagentStop': set(who, 'idle', 'Done'); break;
    case 'UserPromptSubmit': set('showrunner', 'working', 'Working'); break;
    case 'Stop': set('showrunner', 'idle'); break;
    case 'PreToolUse': if (j.tool_name !== 'Agent') set(who, 'working', 'Working'); break;
  }
} catch { }
process.exit(0);
