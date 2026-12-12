"""Assign new website-form leads in HubSpot to Timur and create a reminder task.

Replaces the HubSpot workflow "Auto-assign owner: contact without owner -> Timur",
which stopped when the Sales Hub Pro trial ended (2 Dec 2026).
Runs from GitHub Actions. Needs secret HUBSPOT_TOKEN (private app with
crm.objects.contacts.read + crm.objects.contacts.write).
"""
import json, os, re, sys, time, urllib.request, urllib.error

TOKEN = os.environ.get("HUBSPOT_TOKEN")
OWNER_ID = os.environ.get("OWNER_ID", "94193688")
LOOKBACK_HOURS = int(os.environ.get("LOOKBACK_HOURS", "72"))
DRY_RUN = os.environ.get("DRY_RUN") == "1"
API = "https://api.hubapi.com"


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code} {method} {path}: {e.read()[:500]!r}", file=sys.stderr)
        raise


def is_bot(p):
    name = (p.get("firstname") or "").strip()
    email = (p.get("email") or "").lower()
    local = email.split("@")[0]
    if email.endswith("@example.com"):
        return "test address"
    if re.fullmatch(r"[A-Za-z]{12,}", name) and sum(c.isupper() for c in name[1:]) >= 3:
        return "random-letter name"
    if email.endswith("@gmail.com") and local.count(".") >= 3:
        return "dotted gmail"
    if "newsletter-form" in (p.get("recent_conversion_event_name") or ""):
        return "newsletter signup, not a quote"
    return None


def main():
    if not TOKEN:
        sys.exit("HUBSPOT_TOKEN is not set")
    since = str(int((time.time() - LOOKBACK_HOURS * 3600) * 1000))
    body = {
        "filterGroups": [
            # website forms
            {"filters": [
                {"propertyName": "num_conversion_events", "operator": "GTE", "value": "1"},
                {"propertyName": "hubspot_owner_id", "operator": "NOT_HAS_PROPERTY"},
                {"propertyName": "recent_conversion_date", "operator": "GTE", "value": since},
                {"propertyName": "lifecyclestage", "operator": "NEQ", "value": "other"},
            ]},
            # website chat (custom "Webchat" integration)
            {"filters": [
                {"propertyName": "hs_object_source_detail_1", "operator": "EQ", "value": "Webchat"},
                {"propertyName": "hubspot_owner_id", "operator": "NOT_HAS_PROPERTY"},
                {"propertyName": "createdate", "operator": "GTE", "value": since},
                {"propertyName": "lifecyclestage", "operator": "NEQ", "value": "other"},
            ]},
        ],
        "properties": ["firstname", "lastname", "email", "company", "hs_object_source_detail_1",
                       "recent_conversion_event_name", "recent_conversion_date"],
        "limit": 100,
    }
    res = call("POST", "/crm/v3/objects/contacts/search", body).get("results", [])
    print(f"{len(res)} unowned form/chat contact(s) in last {LOOKBACK_HOURS}h")
    for c in res:
        p, cid = c["properties"], c["id"]
        why = is_bot(p)
        if why:
            print(f"skip {cid}: {why}")
            continue
        name = " ".join(x for x in [p.get("firstname"), p.get("lastname")] if x) or p.get("email")
        form = (p.get("recent_conversion_event_name") or "").split(":")[0][:80]
        if not form and p.get("hs_object_source_detail_1") == "Webchat":
            form = "Website chat"
        print(f"assign {cid} ({form})")
        if DRY_RUN:
            continue
        call("PATCH", f"/crm/v3/objects/contacts/{cid}", {"properties": {"hubspot_owner_id": OWNER_ID}})
        now = int(time.time() * 1000)
        call("POST", "/crm/v3/objects/tasks", {
            "properties": {
                "hs_task_subject": f"New website lead: {name}"[:250],
                "hs_task_body": f"Form: {form}. Company: {p.get('company') or '-'}. "
                                f"Reply within 1 business day (via HubSpot).",
                "hs_task_status": "NOT_STARTED",
                "hs_task_priority": "HIGH",
                "hs_task_type": "EMAIL",
                "hs_timestamp": str(now + 3600 * 1000),
                "hs_task_reminders": str(now + 60 * 1000),
                "hubspot_owner_id": OWNER_ID,
            },
            "associations": [{"to": {"id": cid}, "types": [
                {"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 204}]}],
        })


if __name__ == "__main__":
    main()
