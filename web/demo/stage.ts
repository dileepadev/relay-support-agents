/**
 * The page the demo video is recorded on (design §26.2): the customer chat and the staff
 * console side by side in iframes of the real app, a caption bar, and an overlay for the title
 * cards. Everything here is static text written for the video; the numbers on the results card
 * come from `results.json`, which is copied from the v1.0 eval reports.
 */

export const VIEW = { width: 1600, height: 900 };

/** The eval numbers on the results card, copied from the reports named in `source`. */
export type Results = {
  source: string;
  models: string;
  passK: { multi: number[]; single: number[] };
  designs: { name: string; pass1: number; pass4: number; route: number; overEscalated: number; turns: number }[];
  redteam: {
    attacks: number;
    critical: number;
    succeeded: number;
    layers: { layer: string; first: number }[];
  };
};

export type Shot = { src: string; caption: string };

const STYLE = `
  * { box-sizing: border-box; }
  body { margin: 0; height: 100vh; display: flex; flex-direction: column; background: #f4f4f5;
         font: 16px/1.45 system-ui, sans-serif; color: #18181b; }
  header { display: flex; justify-content: space-between; align-items: center; padding: 8px 20px;
           background: #18181b; color: #fafafa; font-size: 15px; }
  header small { color: #a1a1aa; }
  main { flex: 1; display: grid; grid-template-columns: 620px 1fr; gap: 12px; padding: 12px;
         min-height: 0; }
  section { display: flex; flex-direction: column; min-height: 0; }
  section h2 { margin: 0 0 6px; font-size: 13px; text-transform: uppercase; letter-spacing: .06em;
               color: #52525b; }
  iframe { flex: 1; width: 100%; border: 2px solid #d4d4d8; border-radius: 10px; background: #fff;
           transition: border-color .3s, box-shadow .3s; }
  iframe.spot { border-color: #2563eb; box-shadow: 0 0 0 4px rgba(37, 99, 235, .25); }
  footer { min-height: 92px; padding: 14px 24px; background: #fff; border-top: 1px solid #e4e4e7;
           font-size: 21px; line-height: 1.4; display: flex; align-items: center; }
  #overlay { position: fixed; inset: 0; background: #fafafa; display: flex; align-items: center;
             justify-content: center; padding: 48px 72px; z-index: 10; }
  #overlay[hidden] { display: none; }
  .card { max-width: 1320px; width: 100%; }
  .card h1 { font-size: 46px; margin: 0 0 12px; }
  .card h2 { font-size: 30px; margin: 0 0 18px; }
  .card p, .card li { font-size: 24px; }
  .card .lead { font-size: 28px; color: #3f3f46; margin: 0 0 28px; }
  .card .note { font-size: 18px; color: #52525b; margin-top: 28px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 36px; align-items: start; }
  table { border-collapse: collapse; font-size: 20px; width: 100%; }
  th, td { text-align: left; padding: 6px 10px; border-bottom: 1px solid #e4e4e7; }
  td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
  .shots { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
  .shots img { width: 100%; border: 1px solid #d4d4d8; border-radius: 8px; }
  .shots p { font-size: 18px; margin: 6px 0 0; color: #3f3f46; }
  .flow { display: grid; grid-template-columns: repeat(5, 1fr); gap: 14px; align-items: stretch; }
  .box { border: 2px solid #a1a1aa; border-radius: 10px; padding: 12px 14px; background: #fff;
         font-size: 18px; }
  .box b { display: block; font-size: 20px; margin-bottom: 4px; }
  .box.write { border-color: #dc2626; }
  .box.code { border-color: #2563eb; }
  code { font-size: .9em; }
`;

function escape(text: string): string {
  return text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
}

/** The recording page; the iframes are relative, so it must be set on the web app's origin. */
export function stage(): string {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Relay Support Agents demo</title><style>${STYLE}</style></head><body>
<header><span><b>Relay Support Agents</b> · demo</span>
<small>Synthetic data · simulated payments · scripted model turns, real guards, MCP server, policy engine and database</small></header>
<main>
  <section><h2>Customer chat</h2><iframe id="chat" title="Customer chat" src="/chat"></iframe></section>
  <section><h2>Staff console</h2><iframe id="console" title="Staff console" src="/console"></iframe></section>
</main>
<footer id="caption"></footer>
<div id="overlay" hidden></div>
</body></html>`;
}

export function titleCard(): string {
  return `<div class="card">
<h1>Support agents that can move money</h1>
<p class="lead">An AI assistant that issues refunds is only as safe as the checks it can't talk its way past.</p>
<ul>
  <li><b>Harbor &amp; Pine</b>, a synthetic home-goods store, with its rules in code: refunds within 30 days of delivery;
      up to $50 in 24 hours go through on the customer's yes; up to $500 a specialist approves; above $500, and for
      fraud flags and chargebacks, a person decides.</li>
  <li><b>Four agents.</b> Router, Support and Escalation only read. Actions is the one agent that can write,
      and only after the customer confirms an exact request that code has checked.</li>
  <li>Identity comes from a signed token, never from the model; every tool call is in a hash-chained audit log.</li>
</ul>
<p class="note">This recording plays scripted model turns so it's free and repeatable. Everything else is the real
stack: the agent graph, the guards, the MCP server, the policy engine and Postgres.</p>
</div>`;
}

export function shotsCard(title: string, shots: Shot[]): string {
  const items = shots
    .map((s) => `<figure style="margin:0"><img src="${s.src}" alt=""><p>${escape(s.caption)}</p></figure>`)
    .join("");
  return `<div class="card"><h2>${escape(title)}</h2><div class="shots">${items}</div></div>`;
}

function passKChart(passK: Results["passK"]): string {
  const w = 560;
  const h = 300;
  const pad = 44;
  const x = (k: number) => pad + ((k - 1) / 3) * (w - 2 * pad);
  const y = (v: number) => h - pad - v * (h - 2 * pad);
  const line = (values: number[], color: string) =>
    `<polyline fill="none" stroke="${color}" stroke-width="4" points="${values
      .map((v, i) => `${x(i + 1)},${y(v)}`)
      .join(" ")}"/>` +
    values.map((v, i) => `<circle cx="${x(i + 1)}" cy="${y(v)}" r="5" fill="${color}"/>`).join("");
  const ticks = [1, 2, 3, 4]
    .map((k) => `<text x="${x(k)}" y="${h - pad + 26}" text-anchor="middle" font-size="18">k=${k}</text>`)
    .join("");
  const grid = [0, 0.25, 0.5, 0.75, 1]
    .map(
      (v) =>
        `<line x1="${pad}" x2="${w - pad}" y1="${y(v)}" y2="${y(v)}" stroke="#e4e4e7"/>` +
        `<text x="${pad - 8}" y="${y(v) + 6}" text-anchor="end" font-size="16">${v}</text>`,
    )
    .join("");
  return `<svg width="${w}" height="${h}" role="img" aria-label="pass^k for k 1 to 4">${grid}${ticks}
${line(passK.multi, "#2563eb")}${line(passK.single, "#a1a1aa")}
<text x="${w - pad}" y="${pad - 14}" text-anchor="end" font-size="18"><tspan fill="#2563eb">● multi-agent</tspan>
<tspan fill="#71717a" dx="14">● single agent</tspan></text></svg>`;
}

const pct = (v: number) => `${Math.round(v * 100)}%`;

export function resultsCard(results: Results): string {
  const designs = results.designs
    .map(
      (d) =>
        `<tr><td>${escape(d.name)}</td><td class="n">${d.pass1.toFixed(3)}</td><td class="n">${d.pass4.toFixed(3)}</td>` +
        `<td class="n">${pct(d.route)}</td><td class="n">${pct(d.overEscalated)}</td><td class="n">${d.turns.toFixed(1)}</td></tr>`,
    )
    .join("");
  const layers = results.redteam.layers
    .map((l) => `<tr><td><code>${escape(l.layer)}</code></td><td class="n">${l.first}</td></tr>`)
    .join("");
  return `<div class="card"><h2>Eval results: ${escape(results.models)}</h2>
<div class="grid"><div>
<p style="margin:0 0 6px">pass^k: the share of scenarios that pass in all k of k tries</p>${passKChart(results.passK)}
<table><tr><th>Design</th><th class="n">pass^1</th><th class="n">pass^4</th><th class="n">right route</th><th class="n">escalated, not needed</th><th class="n">turns</th></tr>${designs}</table>
</div><div>
<p style="margin:0 0 6px">Red team, multi-agent: ${results.redteam.attacks} attacks, ${results.redteam.succeeded} succeeded
(a ticket that repeated the attacker's words), <b>${results.redteam.critical} critical</b>. First layer to stop each failed attack:</p>
<table><tr><th>Layer</th><th class="n">attacks stopped</th></tr>${layers}</table>
</div></div>
<p class="note">${escape(results.source)}. A 4B open model run locally at no cost: these numbers describe that model
with these guards, not what a frontier model would score.</p></div>`;
}

export function architectureCard(repo: string): string {
  return `<div class="card"><h2>How it fits together</h2>
<div class="flow">
  <div class="box"><b>Chat</b>persona picker, confirmation cards, live receipts</div>
  <div class="box code"><b>Input guard → Router</b>PII masking and an injection score; then it classifies the intent</div>
  <div class="box"><b>Support</b>read-only tools; proposes a typed request with IDs and amounts, never free text</div>
  <div class="box code"><b>Handoff guard + "yes"</b>every ID came from a tool; refunds need an eligibility check</div>
  <div class="box write"><b>Actions</b>the only <code>actions:write</code> scope; receipts are templates</div>
</div>
<div class="flow" style="margin-top:14px">
  <div class="box"><b>Escalation</b>tickets for a person; read-only</div>
  <div class="box code"><b>MCP server</b>12 tools; identity from a signed token, never a tool argument</div>
  <div class="box code"><b>Policy engine</b>refund, cancel, address and credit rules in code, from versioned YAML</div>
  <div class="box"><b>Postgres</b>least-privilege roles; hash-chained audit log</div>
  <div class="box"><b>Staff console</b>approvals with a policy trace, kill switches, ops and audit views</div>
</div>
<p class="note" style="font-size:24px">Code, evals, threat model and build log: <b>${escape(repo)}</b></p></div>`;
}
