// Cloudflare Worker (cron every 15 min): assign new website form/chat leads in HubSpot
// to Timur and create a reminder task. Port of scripts/assign_form_leads.py,
// because GitHub Actions schedules never fired for this repo (Dec 2026).
const OWNER_ID = "94193688";
const LOOKBACK_HOURS = 72;

async function hs(env, method, path, body) {
  const r = await fetch("https://api.hubapi.com" + path, {
    method,
    headers: { Authorization: `Bearer ${env.HUBSPOT_TOKEN}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const t = await r.text();
  if (!r.ok) throw new Error(`HTTP ${r.status} ${method} ${path}: ${t.slice(0, 300)}`);
  return t ? JSON.parse(t) : {};
}

function isBot(p) {
  const name = (p.firstname || "").trim();
  const email = (p.email || "").toLowerCase();
  const local = email.split("@")[0];
  if (email.endsWith("@example.com")) return "test address";
  if (/^[A-Za-z]{12,}$/.test(name) && [...name.slice(1)].filter(c => c >= "A" && c <= "Z").length >= 3)
    return "random-letter name";
  if (email.endsWith("@gmail.com") && (local.match(/\./g) || []).length >= 3) return "dotted gmail";
  if ((p.recent_conversion_event_name || "").includes("newsletter-form")) return "newsletter signup";
  return null;
}

async function run(env) {
  const since = String(Date.now() - LOOKBACK_HOURS * 3600 * 1000);
  const common = [
    { propertyName: "hubspot_owner_id", operator: "NOT_HAS_PROPERTY" },
    { propertyName: "lifecyclestage", operator: "NEQ", value: "other" },
  ];
  const res = await hs(env, "POST", "/crm/v3/objects/contacts/search", {
    filterGroups: [
      { filters: [{ propertyName: "num_conversion_events", operator: "GTE", value: "1" },
                  { propertyName: "recent_conversion_date", operator: "GTE", value: since }, ...common] },
      { filters: [{ propertyName: "hs_object_source_detail_1", operator: "EQ", value: "Webchat" },
                  { propertyName: "createdate", operator: "GTE", value: since }, ...common] },
    ],
    properties: ["firstname", "lastname", "email", "company", "hs_object_source_detail_1",
                 "recent_conversion_event_name"],
    limit: 100,
  });
  const log = [`${(res.results || []).length} unowned form/chat contact(s)`];
  for (const c of res.results || []) {
    const p = c.properties, why = isBot(p);
    if (why) { log.push(`skip ${c.id}: ${why}`); continue; }
    const name = [p.firstname, p.lastname].filter(Boolean).join(" ") || p.email;
    let form = (p.recent_conversion_event_name || "").split(":")[0].slice(0, 80);
    if (!form && p.hs_object_source_detail_1 === "Webchat") form = "Website chat";
    await hs(env, "PATCH", `/crm/v3/objects/contacts/${c.id}`, { properties: { hubspot_owner_id: OWNER_ID } });
    const now = Date.now();
    await hs(env, "POST", "/crm/v3/objects/tasks", {
      properties: {
        hs_task_subject: `New website lead: ${name}`.slice(0, 250),
        hs_task_body: `Form: ${form}. Company: ${p.company || "-"}. Reply within 1 business day (via HubSpot).`,
        hs_task_status: "NOT_STARTED", hs_task_priority: "HIGH", hs_task_type: "EMAIL",
        hs_timestamp: String(now + 3600e3), hs_task_reminders: String(now + 60e3),
        hubspot_owner_id: OWNER_ID,
      },
      associations: [{ to: { id: c.id }, types: [{ associationCategory: "HUBSPOT_DEFINED", associationTypeId: 204 }] }],
    });
    log.push(`assign ${c.id} (${form})`);
  }
  console.log(log.join("\n"));
  return log.join("\n");
}

export default {
  async scheduled(event, env, ctx) { ctx.waitUntil(run(env)); },
  async fetch(req, env) {
    // Manual dry check: GET /?key=<RUN_KEY> runs once and returns the log.
    const key = new URL(req.url).searchParams.get("key");
    if (!env.RUN_KEY || key !== env.RUN_KEY) return new Response("ok");
    return new Response(await run(env));
  },
};
