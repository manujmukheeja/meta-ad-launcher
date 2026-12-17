"""Bulk editor: downloads an ad account and posts the edits made in the editor grid."""
from launcher import ZERO_DECIMAL
from meta_api import MetaError

EDGES = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
FIELDS = {
    "campaign": "id,name,status,effective_status,objective,daily_budget,lifetime_budget,"
                "bid_strategy,spend_cap,start_time,stop_time",
    "adset": "id,name,status,effective_status,campaign_id,daily_budget,lifetime_budget,"
             "bid_strategy,bid_amount,optimization_goal,billing_event,start_time,end_time,"
             "targeting",
    "ad": "id,name,status,effective_status,campaign_id,adset_id,"
          "creative{id,name,thumbnail_url},issues_info",
}
# Delivery states to download. "live" is what is delivering or about to; "all" adds paused.
# Archived and deleted objects are always left out.
LIVE = {
    "campaign": ["ACTIVE", "IN_PROCESS", "WITH_ISSUES"],
    "adset": ["ACTIVE", "IN_PROCESS", "WITH_ISSUES"],
    "ad": ["ACTIVE", "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED", "IN_PROCESS", "WITH_ISSUES"],
}
SHOWN = {
    "campaign": ["ACTIVE", "PAUSED", "IN_PROCESS", "WITH_ISSUES"],
    "adset": ["ACTIVE", "PAUSED", "CAMPAIGN_PAUSED", "IN_PROCESS", "WITH_ISSUES"],
    "ad": ["ACTIVE", "PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED", "PENDING_REVIEW",
           "DISAPPROVED", "PREAPPROVED", "PENDING_BILLING_INFO", "IN_PROCESS", "WITH_ISSUES"],
}
EDITABLE = {
    "campaign": {"name", "status", "daily_budget", "lifetime_budget", "spend_cap"},
    "adset": {"name", "status", "daily_budget", "lifetime_budget", "bid_amount", "end_time",
              "targeting"},
    "ad": {"name", "status"},
}
MONEY = {"daily_budget", "lifetime_budget", "spend_cap", "bid_amount"}
STATUSES = {"ACTIVE", "PAUSED", "ARCHIVED"}
DATE_PRESETS = {"today", "yesterday", "last_7d", "last_14d", "last_30d", "this_month",
                "last_month", "maximum"}
COPY_ID = {"campaign": "copied_campaign_id", "adset": "copied_adset_id", "ad": "copied_ad_id"}


def factor(currency):
    return 1 if currency in ZERO_DECIMAL else 100


def _results(actions, *types):
    for row in actions or []:
        if row.get("action_type") in types:
            return float(row.get("value", 0))
    return 0


def download(client, account, preset="last_7d", scope="live", name="", progress=None):
    """Everything the grid shows: objects at three levels plus their numbers for the period.
    scope "live" keeps only delivering objects; name keeps only campaigns containing it."""
    if preset not in DATE_PRESETS:
        raise ValueError("Unknown date range")
    if scope not in ("live", "all"):
        raise ValueError("Unknown download scope")
    say = progress or (lambda text: None)
    statuses = LIVE if scope == "live" else SHOWN
    name = (name or "").strip()
    info = client.get(account, fields="name,currency,timezone_name")
    out = {"account": info, "factor": factor(info["currency"]), "preset": preset,
           "scope": scope, "name": name}
    for level, edge in EDGES.items():
        params = {"fields": FIELDS[level], "effective_status": statuses[level]}
        if name:
            field = "name" if level == "campaign" else "campaign.name"
            params["filtering"] = [{"field": field, "operator": "CONTAIN", "value": name}]
        out[edge] = client.get_all(f"{account}/{edge}", page_size=500,
                                   on_page=lambda n, e=edge: say(f"Downloading {e}: {n:,}"),
                                   **params)
    out["insights"], out["insights_error"] = {}, None
    try:
        for level in EDGES:
            if not out[EDGES[level]]:
                continue
            say(f"Downloading numbers for {EDGES[level]}")
            rows = _insights(client, account, level, preset, statuses[level], name)
            wanted = {r["id"] for r in out[EDGES[level]]}
            for r in rows:
                if r[f"{level}_id"] not in wanted:
                    continue
                acts = r.get("actions")
                out["insights"][r[f"{level}_id"]] = {
                    "spend": float(r.get("spend", 0)),
                    "impressions": int(r.get("impressions", 0)),
                    "clicks": int(r.get("clicks", 0)),
                    "installs": _results(acts, "mobile_app_install", "omni_app_install"),
                    "purchases": _results(acts, "omni_purchase", "purchase",
                                          "offsite_conversion.fb_pixel_purchase"),
                    "leads": _results(acts, "lead", "onsite_conversion.lead_grouped"),
                }
    except MetaError as e:  # numbers are nice to have; the objects still load
        out["insights_error"] = str(e)
    return out


def _insights(client, account, level, preset, statuses, name):
    fields = f"{level}_id,spend,impressions,clicks,actions"
    filters = [{"field": f"{level}.effective_status", "operator": "IN", "value": statuses}]
    if name:
        filters.append({"field": "campaign.name", "operator": "CONTAIN", "value": name})
    try:
        return client.get_all(f"{account}/insights", page_size=500, level=level,
                              date_preset=preset, fields=fields, filtering=filters)
    except MetaError:
        # Some accounts refuse the status filter; fall back to the name filter alone.
        return client.get_all(f"{account}/insights", page_size=500, level=level,
                              date_preset=preset, fields=fields, filtering=filters[1:])


def check(change):
    """Returns the problem with one change, or None. Same rules the page checks first."""
    level, op = change.get("level"), change.get("op")
    if level not in EDGES or not str(change.get("id", "")).isdigit():
        return "Unknown object"
    if op == "copy":
        to = change.get("to")
        if to is not None and not str(to).isdigit():
            return "Unknown destination"
        return None
    if op != "update":
        return "Unknown change"
    fields = change.get("fields") or {}
    if not fields:
        return "Nothing to change"
    extra = set(fields) - EDITABLE[level]
    if extra:
        return f"{', '.join(sorted(extra))} can't be edited here"
    if "name" in fields and not str(fields["name"]).strip():
        return "Name can't be empty"
    if "status" in fields and fields["status"] not in STATUSES:
        return "Status must be Active, Paused or Archived"
    for key in MONEY & set(fields):
        try:
            if float(fields[key]) <= 0:
                return f"{key.replace('_', ' ').capitalize()} must be above 0"
        except (TypeError, ValueError):
            return f"{key.replace('_', ' ').capitalize()} must be a number"
    t = fields.get("targeting")
    if t is not None:
        if not isinstance(t, dict):
            return "Targeting is malformed"
        if not 13 <= int(t.get("age_min", 18)) <= int(t.get("age_max", 65)) <= 65:
            return "Ages must be within 13 to 65"
    return None


def owned(client, account_id, ids):
    """Checks every object belongs to the chosen ad account before anything is changed."""
    ids = sorted({str(i) for i in ids})
    for start in range(0, len(ids), 50):
        chunk = ids[start:start + 50]
        res = client.get("", ids=",".join(chunk), fields="account_id")
        for i in chunk:
            if (res.get(i) or {}).get("account_id") != account_id:
                raise MetaError(f"Object {i} is not in the chosen ad account")


def apply(client, account_id, currency, changes, state, save):
    """Posts each change in order. Failed changes keep their error; the rest carry on."""
    state["status"], state["error"] = "running", None
    state["total"] = len(changes)
    state.setdefault("results", {})
    save(state)
    try:
        problems = {c.get("key"): check(c) for c in changes}
        targets = [c["id"] for c in changes if not problems[c.get("key")]] + \
                  [c["to"] for c in changes if c.get("to") and not problems[c.get("key")]]
        owned(client, account_id, targets)
        for change in changes:
            key = change["key"]
            if state["results"].get(key, {}).get("ok"):
                continue
            result = {"ok": False}
            try:
                if problems[key]:
                    raise MetaError(problems[key])
                if change["op"] == "update":
                    client.post(change["id"], _fields(change["fields"], currency))
                else:
                    result["new_id"] = _copy(client, change)
                result["ok"] = True
            except MetaError as e:
                result["error"] = str(e)
            state["results"][key] = result
            save(state)
        state["status"] = "finished"
    except Exception as e:
        state["status"], state["error"] = "stopped", str(e)
    save(state)
    return state


def _fields(fields, currency):
    out = dict(fields)
    for key in MONEY & set(out):
        out[key] = int(round(float(out[key]) * factor(currency)))
    if "name" in out:
        out["name"] = out["name"].strip()
    return out


def _copy(client, change):
    """Duplicates a campaign or ad set with everything under it, or one ad. Copies are paused."""
    level = change["level"]
    params = {"status_option": "PAUSED",
              "rename_options": {"rename_strategy": "ONLY_TOP_LEVEL_RENAME",
                                 "rename_suffix": change.get("suffix") or " - Copy"}}
    if level != "ad":
        params["deep_copy"] = True
    if change.get("to"):
        params["campaign_id" if level == "adset" else "adset_id"] = change["to"]
    res = client.post(f"{change['id']}/copies", params)
    return res.get(COPY_ID[level]) or res.get("id")
