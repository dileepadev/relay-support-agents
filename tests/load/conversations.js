// Load test (#54, design §19): concurrent chat conversations against the agent API.
//
// The model is played from the demo scripts (LLM_MODE=scripted), so this measures our own
// servers and database, not a model provider, and costs nothing. Each iteration starts a
// conversation as a demo persona and sends one message: the Router, then Support with two MCP
// tool calls, then the confirmation card, streamed over SSE. Nothing is written to the store,
// because no card is confirmed. Run it with `make load-test`.
import http from "k6/http";
import { check, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";

const API = __ENV.API_URL || "http://127.0.0.1:8200";
const MESSAGES = {
  "C-101": "Please refund the blanket.",
  "C-104": "My lamp arrived broken.",
};
const PERSONAS = Object.keys(MESSAGES);
const JSON_HEADERS = { "Content-Type": "application/json" };

export const options = {
  scenarios: {
    conversations: {
      executor: "constant-vus",
      vus: Number(__ENV.VUS || 100),
      duration: __ENV.DURATION || "2m",
    },
  },
  thresholds: { turn_failed: ["rate<0.01"] },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

const startTime = new Trend("start_duration", true);
const turnTime = new Trend("turn_duration", true);
const firstByte = new Trend("turn_first_byte", true);
const failed = new Rate("turn_failed");

export default function () {
  const persona = PERSONAS[(__VU + __ITER) % PERSONAS.length];
  const started = http.post(`${API}/v1/conversations`, JSON.stringify({ persona }), {
    headers: JSON_HEADERS,
    tags: { step: "start" },
  });
  startTime.add(started.timings.duration);
  if (!check(started, { "conversation started": (r) => r.status === 200 })) {
    failed.add(true);
    sleep(1);
    return;
  }
  const { conversation_id: id, session_token: token } = started.json();
  const turn = http.post(
    `${API}/v1/conversations/${id}/messages`,
    JSON.stringify({ text: MESSAGES[persona] }),
    {
      headers: { ...JSON_HEADERS, Accept: "text/event-stream", Authorization: `Bearer ${token}` },
      timeout: "120s",
      tags: { step: "turn" },
    },
  );
  turnTime.add(turn.timings.duration);
  firstByte.add(turn.timings.waiting);
  const body = turn.body || "";
  const ok = check(turn, {
    "turn streamed": (r) => r.status === 200,
    "card shown": () => body.includes("event: confirmation_required"),
    "turn done": () => body.includes("event: done"),
    "no error event": () => !body.includes("event: error"),
  });
  failed.add(!ok);
  sleep(1 + Math.random() * 2); // a customer reading the reply
}
