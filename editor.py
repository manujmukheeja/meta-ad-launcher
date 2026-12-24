"""Bulk editor: downloads an ad account and posts the edits made in the editor grid."""
from launcher import IG_VIDEO_NOT_ON_FACEBOOK, ZERO_DECIMAL
from meta_api import MetaError

EDGES = {"campaign": "campaigns", "adset": "adsets", "ad": "ads"}
FIELDS = {
    "campaign": "id,name,status,effective_status,objective,daily_budget,lifetime_budget,"
                "bid_strategy,spend_cap,start_time,stop_time,buying_type,special_ad_categories,"
                "budget_remaining,created_time,updated_time",
    "adset": "id,name,status,effective_status,campaign_id,daily_budget,lifetime_budget,"
             "bid_strategy,bid_amount,bid_constraints,optimization_goal,billing_event,"
             "start_time,end_time,targeting,destination_type,promoted_object,attribution_spec,"
             "daily_min_spend_target,daily_spend_cap,lifetime_min_spend_target,"
             "lifetime_spend_cap,budget_remaining,learning_stage_info,created_time,updated_time",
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
    "campaign": {"name", "status", "daily_budget", "lifetime_budget", "spend_cap",
                 "bid_strategy", "start_time", "stop_time"},
    "adset": {"name", "status", "daily_budget", "lifetime_budget", "bid_amount", "bid_strategy",
              "bid_constraints", "start_time", "end_time", "targeting",
              "daily_min_spend_target", "daily_spend_cap", "lifetime_min_spend_target",
              "lifetime_spend_cap"},
    # copy: new text/link/button for the ad's creative. creative_id: switch to another creative.
    "ad": {"name", "status", "copy", "creative_id"},
}
MONEY = {"daily_budget", "lifetime_budget", "spend_cap", "bid_amount", "daily_min_spend_target",
         "daily_spend_cap", "lifetime_min_spend_target", "lifetime_spend_cap"}
STATUSES = {"ACTIVE", "PAUSED", "ARCHIVED", "DELETED"}
BID_STRATEGIES = {"LOWEST_COST_WITHOUT_CAP", "LOWEST_COST_WITH_BID_CAP", "COST_CAP",
                  "LOWEST_COST_WITH_MIN_ROAS"}
# Text options: option 1 is the plain key, then primary_text_2 ... primary_text_5 and so on.
TEXT_SPEC = {"primary_text": ("bodies", "message", "message"),
             "headline": ("titles", "name", "title"),
             "description": ("descriptions", "description", "link_description")}
TEXT_KEYS = {f: [f] + [f"{f}_{n}" for n in range(2, 6)] for f in TEXT_SPEC}
COPY_KEYS = {"link", "cta", "url_tags", "identity"} | {k for ks in TEXT_KEYS.values() for k in ks}
IDENTITIES = {"1", "2", "3"}  # branded_content ad_format: 1 both accounts, 2 first only, 3 dynamic
CTAS = {"INSTALL_MOBILE_APP", "USE_APP", "PLAY_GAME", "SHOP_NOW", "ORDER_NOW", "BUY_NOW",
        "LEARN_MORE", "SIGN_UP", "DOWNLOAD", "BOOK_TRAVEL", "GET_OFFER", "SUBSCRIBE",
        "CONTACT_US", "APPLY_NOW", "GET_QUOTE", "WATCH_MORE", "SEE_MENU", "NO_BUTTON"}
CREATIVE_FIELDS = ("id,name,object_story_spec,asset_feed_spec,url_tags,object_story_id,"
                   "effective_object_story_id,source_instagram_media_id,object_type,"
                   "degrees_of_freedom_spec,thumbnail_url,instagram_permalink_url,object_id,"
                   "call_to_action_type,link_url")
# Partnership fields. Read separately, so an account where one isn't readable still loads.
PARTNER_FIELDS = ["branded_content", "instagram_branded_content,facebook_branded_content",
                  "effective_instagram_media_id"]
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
        return "Status must be Active, Paused, Archived or Deleted"
    for key in MONEY & set(fields):
        if fields[key] in (None, "") and key in ("daily_min_spend_target", "daily_spend_cap",
                                                  "lifetime_min_spend_target",
                                                  "lifetime_spend_cap", "spend_cap"):
            continue  # blank removes the limit
        try:
            if float(fields[key]) <= 0:
                return f"{key.replace('_', ' ').capitalize()} must be above 0"
        except (TypeError, ValueError):
            return f"{key.replace('_', ' ').capitalize()} must be a number"
    if "bid_strategy" in fields and fields["bid_strategy"] not in BID_STRATEGIES:
        return "Unknown bid strategy"
    roas = (fields.get("bid_constraints") or {}).get("roas_average_floor")
    if "bid_constraints" in fields and not (isinstance(roas, int) and roas > 0):
        return "Minimum ROAS must be above 0"
    copy = fields.get("copy")
    if copy is not None:
        if not isinstance(copy, dict) or not copy or set(copy) - COPY_KEYS:
            return "Ad text change is malformed"
        if "cta" in copy and copy["cta"] not in CTAS:
            return "Unknown call to action button"
        if "link" in copy and not str(copy["link"]).startswith(("http://", "https://")):
            return "Link must start with https://"
        if any(k in copy and not str(copy[k]).strip() for k in ("primary_text", "link")):
            return "Primary text and link can't be empty"
        for f, keys in TEXT_KEYS.items():
            limit = 1024 if f == "primary_text" else 255
            if any(len(str(copy.get(k) or "")) > limit for k in keys):
                return f"{f.replace('_', ' ').capitalize()} options can be at most {limit} characters"
        if "identity" in copy and str(copy["identity"]) not in IDENTITIES:
            return "Identity must be dynamic, both accounts or first account only"
    if "creative_id" in fields and not str(fields["creative_id"]).isdigit():
        return "Creative ID must be a number"
    t = fields.get("targeting")
    if t is not None:
        if not isinstance(t, dict):
            return "Targeting is malformed"
        if not 13 <= int(t.get("age_min", 18)) <= int(t.get("age_max", 65)) <= 65:
            return "Ages must be within 13 to 65"
        if not (t.get("geo_locations") or {}):
            return "Targeting needs at least one location"
        if set(t.get("genders") or []) - {1, 2}:
            return "Genders must be all, men or women"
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
                    _update(client, account_id, change, currency, result)
                else:
                    result["new_id"] = _copy(client, change)
                result["ok"] = True
            except MetaError as e:
                result["error"] = str(e)
            state["results"][key] = result
            save(state)
        state["fresh"] = refresh(client, [c for c in changes
                                          if state["results"].get(c["key"], {}).get("ok")])
        state["status"] = "finished"
    except Exception as e:
        state["status"], state["error"] = "stopped", str(e)
    save(state)
    return state


def _update(client, account_id, change, currency, result):
    fields = dict(change["fields"])
    copy, creative_id = fields.pop("copy", None), fields.pop("creative_id", None)
    if copy:
        creative_id = edit_creative(client, account_id, change["id"], copy)
        result["creative_id"] = creative_id
    if creative_id:
        fields["creative"] = {"creative_id": str(creative_id)}
    if fields:
        client.post(change["id"], _fields(fields, currency))


def refresh(client, changes):
    """Meta's current copy of everything just changed, so the grid shows what Meta saved."""
    out = {}
    for level in EDGES:
        ids = sorted({c["id"] for c in changes if c["level"] == level and c["op"] == "update"})
        for start in range(0, len(ids), 50):
            try:
                res = client.get("", ids=",".join(ids[start:start + 50]), fields=FIELDS[level])
                out.update({i: {"level": level, "row": row} for i, row in res.items()
                            if isinstance(row, dict) and row.get("id")})
            except MetaError:
                pass  # the edit itself worked; a later download shows it
    return out


# ---- Ad text and links: creatives can't be changed, so a changed copy is made ----

def creatives(client, account_id, ad_ids):
    """The text, link and button of each ad, and whether the editor can change them."""
    found = {}
    ids = sorted({str(i) for i in ad_ids if str(i).isdigit()})
    for start in range(0, len(ids), 50):
        res = client.get("", ids=",".join(ids[start:start + 50]),
                         fields=f"account_id,creative{{{CREATIVE_FIELDS}}}")
        for ad_id, ad in res.items():
            if ad.get("account_id") == account_id and (ad.get("creative") or {}).get("id"):
                found[ad_id] = ad["creative"]
    extra = partner_fields(client, [c["id"] for c in found.values()])
    return {ad_id: read_copy({**c, **extra.get(c["id"], {})}) for ad_id, c in found.items()}


def partner_fields(client, creative_ids):
    """Partnership settings of each creative: identity, sponsor and the creator's post."""
    out = {}
    ids = sorted(set(creative_ids))
    for fields in PARTNER_FIELDS:
        for start in range(0, len(ids), 50):
            try:
                res = client.get("", ids=",".join(ids[start:start + 50]), fields=fields)
            except MetaError:
                continue  # not readable here; the rest still loads
            for cid, row in res.items():
                if isinstance(row, dict):
                    out.setdefault(cid, {}).update({k: v for k, v in row.items() if k != "id" and v})
    return out


def _first(items, key):
    items = items or []
    return (items[0] or {}).get(key, "") if items else ""


def read_copy(c):
    oss, afs = c.get("object_story_spec") or {}, c.get("asset_feed_spec")
    out = {"creative_id": c.get("id"), "creative_name": c.get("name", ""),
           "url_tags": c.get("url_tags", ""), "thumbnail": c.get("thumbnail_url", ""),
           "permalink": c.get("instagram_permalink_url", ""), "editable": True, "note": "",
           "partnership": is_partnership(c),
           "identity": str((c.get("branded_content") or {}).get("ad_format") or "")}
    for keys in TEXT_KEYS.values():
        out.update({k: "" for k in keys})
    if afs:
        out.update(kind="asset_feed",
                   link=_first(afs.get("link_urls"), "website_url"),
                   cta=(afs.get("call_to_action_types") or [""])[0])
        for f, (key, _, _) in TEXT_SPEC.items():
            for k, item in zip(TEXT_KEYS[f], afs.get(key) or []):
                out[k] = (item or {}).get("text", "")
    elif oss.get("link_data") or oss.get("video_data"):
        d = oss.get("link_data") or oss["video_data"]
        cta = d.get("call_to_action") or {}
        video = "video_data" in oss
        out.update(kind="video" if video else "link",
                   primary_text=d.get("message", ""),
                   headline=d.get("title" if video else "name", ""),
                   description=d.get("link_description" if video else "description", ""),
                   link=(cta.get("value") or {}).get("link") or d.get("link", ""),
                   cta=cta.get("type", ""))
        if oss.get("link_data", {}).get("child_attachments"):
            out.update(editable=False, note="Carousel ads can't be edited here yet.")
    else:
        out.update(kind="post", primary_text="", headline="", description="", link="", cta="",
                   editable=False,
                   note="This partnership ad runs the creator's post, so its text can't be "
                        "changed. Its identity and URL parameters can." if out["partnership"] else
                        "This ad uses an existing post, so its text can't be changed. Only the "
                        "URL parameters can.")
    if out["partnership"] and not out["identity"]:
        out["note"] = (out["note"] + " Meta didn't say which identity it uses.").strip()
    return out


def is_partnership(c):
    return bool(c.get("branded_content") or c.get("instagram_branded_content")
                or c.get("facebook_branded_content"))


def _clean_media(d):
    """Meta returns both a picture URL and its hash; sending both back is refused."""
    if d.get("image_hash"):
        d.pop("picture", None)
        d.pop("image_url", None)
    return d


def _to_text_feed(oss):
    """A one-text link or video creative as an asset feed, which can hold up to 5 of each
    text. Returns the trimmed story spec and the feed."""
    video = "video_data" in oss
    d = oss["video_data" if video else "link_data"]
    cta = d.get("call_to_action") or {}
    value = cta.get("value") or {}
    link = value.get("link") or d.get("link")
    if not link:
        raise MetaError("This ad has no link, so it can't take several text options")
    link_url = {"website_url": link}
    if value.get("app_link"):
        link_url["deeplink_url"] = value["app_link"]
    afs = {"ad_formats": ["SINGLE_VIDEO" if video else "SINGLE_IMAGE"],
           "optimization_type": "DEGREES_OF_FREEDOM", "link_urls": [link_url],
           "call_to_action_types": [cta.get("type") or "LEARN_MORE"]}
    if video:
        item = {"video_id": d["video_id"]}
        if d.get("image_hash"):
            item["thumbnail_hash"] = d["image_hash"]
        elif d.get("image_url"):
            item["thumbnail_url"] = d["image_url"]
        afs["videos"] = [item]
    elif d.get("image_hash"):
        afs["images"] = [{"hash": d["image_hash"]}]
    else:
        raise MetaError("This ad's image can't be reused for several text options")
    for f, (key, link_field, video_field) in TEXT_SPEC.items():
        text = d.get(video_field if video else link_field)
        if text:
            afs[key] = [{"text": text}]
    story = {k: oss[k] for k in ("page_id", "instagram_user_id", "instagram_actor_id")
             if oss.get(k)}
    return story, afs


def build_creative(c, copy):
    """A new creative: the old one with the changed text, link, button or URL parameters."""
    oss = json_copy(c.get("object_story_spec"))
    afs = json_copy(c.get("asset_feed_spec"))
    info = read_copy(c)
    if "identity" in copy and not info["partnership"]:
        raise MetaError("Identity only applies to partnership ads")
    if set(copy) - {"url_tags", "identity"} and not info["editable"]:
        raise MetaError(info["note"])
    out = {"name": (c.get("name") or "Creative")[:90] + " (edited)"}
    if info["partnership"]:
        # Keep the creator and brand settings, so the copy stays a partnership ad.
        for key in ("facebook_branded_content", "instagram_branded_content"):
            if c.get(key):
                out[key] = json_copy(c[key])
        branded = json_copy(c.get("branded_content")) or {}
        if "identity" in copy:
            branded["ad_format"] = int(copy["identity"])
        if branded:
            out["branded_content"] = branded
        if not oss and not afs:
            return _creator_post(c, out, copy)
    if oss and not afs and (oss.get("link_data") or oss.get("video_data")) and any(
            str(copy.get(k) or "").strip() for keys in TEXT_KEYS.values() for k in keys[1:]):
        # Adding a 2nd text option to a one-text ad: it becomes a text-options creative.
        oss, afs = _to_text_feed(oss)
    if afs:
        def first(key, field, value):
            items = afs.setdefault(key, [{}])
            items[0] = {**(items[0] if items else {}), field: value}
        if "link" in copy:
            first("link_urls", "website_url", copy["link"])
        for f, (key, _, _) in TEXT_SPEC.items():
            if not any(k in copy for k in TEXT_KEYS[f]):
                continue
            items = list(afs.get(key) or [])
            items += [{}] * (5 - len(items))
            for n, k in enumerate(TEXT_KEYS[f]):
                if k in copy:
                    items[n] = {**(items[n] or {}), "text": str(copy[k]).strip()}
            kept, seen = [], set()
            for item in items:
                text = (item or {}).get("text", "").strip()
                if text and text not in seen:
                    seen.add(text)
                    kept.append(item)
            if kept:
                afs[key] = kept
            else:
                afs.pop(key, None)
        if "cta" in copy:
            afs["call_to_action_types"] = [copy["cta"]]
        for img in afs.get("images") or []:
            if img.get("hash"):
                img.pop("url", None)
        for vid in afs.get("videos") or []:
            if vid.get("thumbnail_hash"):
                vid.pop("thumbnail_url", None)
        out["asset_feed_spec"] = afs
    if oss:
        if oss.get("link_data") or oss.get("video_data"):
            video = "video_data" in oss
            d = _clean_media(oss["video_data" if video else "link_data"])
            names = {"primary_text": "message", "headline": "title" if video else "name",
                     "description": "link_description" if video else "description"}
            for k, field in names.items():
                if k in copy:
                    d[field] = copy[k]
            cta = d.get("call_to_action")
            if "cta" in copy:
                if copy["cta"] == "NO_BUTTON":
                    d.pop("call_to_action", None)
                else:
                    cta = d["call_to_action"] = {**(cta or {}), "type": copy["cta"]}
            if "link" in copy:
                if not video:
                    d["link"] = copy["link"]
                if d.get("call_to_action"):
                    d["call_to_action"]["value"] = {**(d["call_to_action"].get("value") or {}),
                                                    "link": copy["link"]}
        out["object_story_spec"] = oss
    elif c.get("object_story_id") or c.get("effective_object_story_id"):
        out["object_story_id"] = c.get("object_story_id") or c["effective_object_story_id"]
    if c.get("source_instagram_media_id") and not oss:
        out["source_instagram_media_id"] = c["source_instagram_media_id"]
        out.pop("object_story_id", None)
    for key in ("degrees_of_freedom_spec",):
        if c.get(key):
            out[key] = c[key]
    out["url_tags"] = copy.get("url_tags", c.get("url_tags", ""))
    if not out["url_tags"]:
        out.pop("url_tags")
    return out


def _creator_post(c, out, copy):
    """A partnership ad running the creator's own post: rebuilt from that post."""
    media = c.get("source_instagram_media_id") or c.get("effective_instagram_media_id")
    if media:
        out["source_instagram_media_id"] = media
    elif not (out.get("branded_content") or {}).get("instagram_boost_post_access_token"):
        raise MetaError("Meta didn't say which creator post this ad runs, so it can't be "
                        "rebuilt here. Change it in Ads Manager")
    if c.get("object_id"):
        out["object_id"] = c["object_id"]
    if c.get("call_to_action_type") and c.get("link_url"):
        out["call_to_action"] = {"type": c["call_to_action_type"],
                                 "value": {"link": c["link_url"]}}
    tags = copy.get("url_tags", c.get("url_tags", ""))
    if tags:
        out["url_tags"] = tags
    return out


def json_copy(value):
    import json
    return json.loads(json.dumps(value)) if value else value


def edit_creative(client, account_id, ad_id, copy):
    """Makes the changed creative and returns its ID. The ad then switches to it, which sends
    the ad to review again."""
    ad = client.get(ad_id, fields=f"creative{{{CREATIVE_FIELDS}}}")
    c = ad.get("creative") or {}
    if not c.get("id"):
        raise MetaError("Couldn't read this ad's creative")
    c.update(partner_fields(client, [c["id"]]).get(c["id"], {}))
    payload = build_creative(c, copy)
    account = f"act_{account_id}"
    try:
        return client.post(f"{account}/adcreatives", payload)["id"]
    except MetaError as e:
        media = payload.get("source_instagram_media_id")
        if e.subcode != IG_VIDEO_NOT_ON_FACEBOOK or not media:
            raise
    # Same fix as at launch: Meta wants the creator's Instagram video copied to Facebook first.
    client.upload_partnership_video(account, media, None)
    return client.post(f"{account}/adcreatives", payload)["id"]


def _fields(fields, currency):
    out = dict(fields)
    for key in MONEY & set(out):
        if out[key] in (None, ""):
            # Meta's ways of removing a limit: the largest value for spend_cap, 0 otherwise.
            out[key] = 922337203685478 if key == "spend_cap" else 0
            continue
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
