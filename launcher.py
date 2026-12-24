"""Turns a launch spec from the UI into campaigns, ad sets, creatives and ads."""
import datetime
import os

from meta_api import MetaError

# Currencies whose Meta budgets are in whole units rather than hundredths.
ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}

# objective -> (allowed optimization goals, needs pixel, conversion events)
OBJECTIVES = {
    "OUTCOME_SALES": (["OFFSITE_CONVERSIONS"], True,
                      ["PURCHASE", "ADD_TO_CART", "INITIATED_CHECKOUT"]),
    "OUTCOME_LEADS": (["OFFSITE_CONVERSIONS"], True, ["LEAD", "COMPLETE_REGISTRATION"]),
    "OUTCOME_TRAFFIC": (["LINK_CLICKS", "LANDING_PAGE_VIEWS"], False, []),
    "OUTCOME_AWARENESS": (["REACH"], False, []),
    "OUTCOME_ENGAGEMENT": (["THRUPLAY"], False, []),
    "OUTCOME_APP_PROMOTION": (["APP_INSTALLS", "OFFSITE_CONVERSIONS", "VALUE"], False,
                              ["PURCHASE", "ADD_TO_CART", "INITIATED_CHECKOUT",
                               "COMPLETE_REGISTRATION", "START_TRIAL", "SUBSCRIBE"]),
}
APP_OBJECTIVES = {"OUTCOME_APP_PROMOTION", "APP_INSTALLS"}  # second one: older campaigns

# "image" and "video" are older names for "creative", still accepted from CSV files.
AD_TYPES = {"creative", "image", "video", "partnership_code", "partnership_post",
            "partnership_new"}
# How a partnership ad shows the two accounts (Meta's branded_content ad_format):
# 3 = dynamic identity (Meta picks per person), 1 = both accounts, 2 = first account only.
IDENTITIES = {"3", "1", "2"}
DEFAULT_IDENTITY = "3"
FILE_TYPES = {"creative", "image", "video", "partnership_new"}
VIDEO_EXT = {".mp4", ".mov", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}

# Size slot -> the placements its file is shown in. "square" (1:1) is the fallback for every
# placement no other file covers, so it has no list of its own.
PLACEMENTS = {
    "feed": {"publisher_platforms": ["facebook", "instagram"],
             "facebook_positions": ["feed", "marketplace", "video_feeds"],
             "instagram_positions": ["stream", "explore", "explore_home", "profile_feed"]},
    "reel": {"publisher_platforms": ["facebook", "instagram"],
             "facebook_positions": ["facebook_reels"], "instagram_positions": ["reels"]},
    "story": {"publisher_platforms": ["facebook", "instagram"],
              "facebook_positions": ["story"], "instagram_positions": ["story"]},
    "landscape": {"publisher_platforms": ["facebook", "audience_network"],
                  "facebook_positions": ["right_hand_column", "search"],
                  "audience_network_positions": ["classic"]},
}
SLOTS = {"square", "feed", "reel", "story", "vertical", "landscape"}  # vertical = reel + story

# Meta takes up to 5 of each text; option 1 is the plain field, then field_2 ... field_5.
TEXT_OPTIONS = 5
TEXT_FIELDS = {"primary_text": ("bodies", 2200), "headline": ("titles", 255),
               "description": ("descriptions", 255)}


def text_keys(field):
    return [field] + [f"{field}_{n}" for n in range(2, TEXT_OPTIONS + 1)]


def texts(ad, field):
    """The ad's filled-in options for one text field, in order, without repeats."""
    out = []
    for key in text_keys(field):
        value = str(ad.get(key) or "").strip()
        if value and value not in out:
            out.append(value)
    return out


def has_text_options(ad):
    return any(len(texts(ad, f)) > 1 for f in TEXT_FIELDS)


def first_text_only(ad):
    """A copy of the ad with only the first option of each text."""
    out = dict(ad)
    for field in TEXT_FIELDS:
        options = texts(ad, field)
        for key in text_keys(field):
            out.pop(key, None)
        if options:
            out[field] = options[0]
    return out


def slots_of(asset):
    return ["reel", "story"] if asset.get("slot") == "vertical" else [asset.get("slot")]


def ad_assets(ad):
    """The files of an ad. Older single-file ads count as one 1:1 file."""
    if ad.get("assets"):
        return ad["assets"]
    if ad.get("file_id"):
        return [{"file_id": ad["file_id"], "file_name": ad.get("file_name"), "slot": "square"}]
    return []


def _ext(name):
    return os.path.splitext(name or "")[1].lower()


def store_os(url):
    """Which phone OS an app store link is for, or None if it is not a store link."""
    url = str(url or "")
    if url.startswith(("https://apps.apple.com/", "https://itunes.apple.com/",
                       "http://itunes.apple.com/", "http://apps.apple.com/")):
        return "iOS"
    if url.startswith(("https://play.google.com/", "http://play.google.com/")):
        return "Android"
    return None


def validate(spec, cfg, targets=None):
    """Returns a list of problems; empty means the spec can be sent.
    targets: the existing ad sets being added to (see lookup_adsets), else None."""
    errors = []
    if not cfg.get("AD_ACCOUNT_ID") or not cfg.get("PAGE_ID"):
        errors.append("Choose an ad account, and set PAGE_ID in the settings")
    if spec.get("mode") == "existing":
        if not targets:
            return errors + ["Pick at least one existing ad set"]
        for t in targets:
            if t["objective"] in APP_OBJECTIVES and not t["app"]:
                errors.append(f"Ad set '{t['name']}' has no app store link to send people to")
        needs_url = any(t["objective"] not in APP_OBJECTIVES for t in targets)
    else:
        errors += _validate_new(spec, cfg)
        needs_url = spec.get("campaign", {}).get("objective") != "OUTCOME_APP_PROMOTION"
    return errors + _validate_ads(spec.get("ads", []), cfg, needs_url)


def _validate_new(spec, cfg):
    errors = []
    c, a = spec.get("campaign", {}), spec.get("adset", {})
    if not c.get("name", "").strip():
        errors.append("Campaign name is required")
    objective = c.get("objective")
    if objective not in OBJECTIVES:
        return errors + ["Choose a campaign objective"]
    goals, needs_pixel, events = OBJECTIVES[objective]
    if a.get("optimization_goal") not in goals:
        errors.append("That optimization goal does not fit the objective")
    if needs_pixel:
        if not (a.get("pixel_id") or cfg.get("PIXEL_ID")):
            errors.append("A Pixel ID is required for sales and leads campaigns")
        if a.get("event") not in events:
            errors.append("Choose a conversion event")
    if objective == "OUTCOME_APP_PROMOTION":
        if not str(c.get("application_id", "")).strip().isdigit():
            errors.append("Enter the app ID (numbers only)")
        if not store_os(c.get("object_store_url")):
            errors.append("Enter the App Store or Google Play link of the app")
        goal = a.get("optimization_goal")
        if goal != "APP_INSTALLS" and a.get("event") not in events:
            errors.append("Choose the app event to optimize for")
        if goal == "VALUE" and a.get("event") != "PURCHASE":
            errors.append("Value optimization uses the PURCHASE event")
    try:
        if float(c.get("daily_budget") or 0) <= 0:
            errors.append("Daily budget must be above 0")
        age_min, age_max = int(a.get("age_min", 18)), int(a.get("age_max", 65))
        if not 13 <= age_min <= age_max <= 65:
            errors.append("Age range must be within 13 to 65")
        elif a.get("advantage_audience") and (age_min > 25 or age_max < 65):
            errors.append("With Advantage+ audience on, minimum age can be at most 25 and "
                          "maximum age must be 65. Turn it off to target a narrower range")
    except ValueError:
        errors.append("Budget and ages must be numbers")
    if not a.get("countries"):
        errors.append("Enter at least one country code")
    return errors


def _validate_ads(ads, cfg, needs_url):
    errors = []
    if not ads:
        errors.append("Add at least one ad")

    ids = [ad.get("id") for ad in ads]
    if len(set(ids)) != len(ids):
        errors.append("Ad rows must have unique ids")
    for i, ad in enumerate(ads, 1):
        label = f"Ad {i} ({ad.get('name') or 'unnamed'})"
        kind = ad.get("type")
        if not ad.get("name", "").strip():
            errors.append(f"{label}: name is required")
        if kind not in AD_TYPES:
            errors.append(f"{label}: unknown ad type")
            continue
        if needs_url and not str(ad.get("url", "")).startswith("https://"):
            errors.append(f"{label}: website URL must start with https://")
        if kind in FILE_TYPES:
            errors += [f"{label}: {e}" for e in _asset_problems(ad_assets(ad))]
            feed = has_text_options(ad) or len(ad_assets(ad)) > 1
            for field, (_, limit) in TEXT_FIELDS.items():
                if field == "primary_text":
                    limit = 1024 if feed else 2200  # Meta's limits with and without options
                for n, value in enumerate(texts(ad, field), 1):
                    if len(value) > limit:
                        errors.append(f"{label}: {field.replace('_', ' ')} {n} is longer than "
                                      f"{limit} characters")
        if kind == "partnership_code" and not ad.get("ad_code", "").strip():
            errors.append(f"{label}: paste the creator's partnership ad code")
        if kind == "partnership_post" and not ad.get("ig_media_id", "").strip().isdigit():
            errors.append(f"{label}: Instagram media ID must be a number")
        if kind == "partnership_new" and not ad.get("creator_username", "").strip():
            errors.append(f"{label}: enter the creator's Instagram username")
        if kind.startswith("partnership") and \
                str(ad.get("identity") or DEFAULT_IDENTITY) not in IDENTITIES:
            errors.append(f"{label}: choose how the partnership identity is shown")
        if kind.startswith("partnership") and not cfg.get("IG_USER_ID"):
            errors.append(f"{label}: partnership ads need IG_USER_ID in the .env file")
    return errors


def _asset_problems(assets):
    if not assets:
        return ["add at least one image or video"]
    exts = [_ext(a.get("file_name")) for a in assets]
    if any(e not in IMAGE_EXT | VIDEO_EXT or not a.get("file_id") for e, a in zip(exts, assets)):
        return ["files must be .jpg, .png, .mp4, .mov or .m4v"]
    if len({e in VIDEO_EXT for e in exts}) > 1:
        return ["use only images or only videos in one ad (Meta can't mix them across "
                "sizes). Make the static and video versions separate ads"]
    problems = []
    taken = []
    for a in assets:
        if a.get("slot") not in SLOTS:
            problems.append(f"choose a size for {a.get('file_name')}")
        taken += slots_of(a)
    for slot in sorted({s for s in taken if taken.count(s) > 1}):
        problems.append(f"two files are set as {slot}; keep one")
    return problems


def campaign_payload(spec, currency):
    c = spec["campaign"]
    out = {"name": c["name"].strip(), "objective": c["objective"], "status": "PAUSED",
           "special_ad_categories": [c["special_category"]] if c.get("special_category") else []}
    if c.get("budget_level") == "campaign":
        out["daily_budget"] = _minor(c["daily_budget"], currency)
        out["bid_strategy"] = "LOWEST_COST_WITHOUT_CAP"
    else:
        out["is_adset_budget_sharing_enabled"] = False
    if c["objective"] == "OUTCOME_APP_PROMOTION" and c.get("skadnetwork") \
            and store_os(c["object_store_url"]) == "iOS":
        out["is_skadnetwork_attribution"] = True
        out["promoted_object"] = _app(c)
    return out


def _app(c):
    return {"application_id": str(c["application_id"]).strip(),
            "object_store_url": c["object_store_url"].strip()}


def _minor(amount, currency):
    return int(round(float(amount) * (1 if currency in ZERO_DECIMAL else 100)))


def adset_payload(spec, cfg, campaign_id, name, currency):
    c, a = spec["campaign"], spec["adset"]
    targeting = {
        "geo_locations": {"countries": [x.strip().upper() for x in a["countries"] if x.strip()]},
        "age_min": int(a.get("age_min", 18)),
        "targeting_automation": {"advantage_audience": 1 if a.get("advantage_audience") else 0},
    }
    if not a.get("advantage_audience"):
        targeting["age_max"] = int(a.get("age_max", 65))
    if a.get("gender") in (1, 2, "1", "2"):
        targeting["genders"] = [int(a["gender"])]
    out = {"name": name, "campaign_id": campaign_id, "status": "PAUSED",
           "billing_event": "IMPRESSIONS", "optimization_goal": a["optimization_goal"],
           "targeting": targeting}
    if c.get("budget_level") != "campaign":
        out["daily_budget"] = _minor(c["daily_budget"], currency)
        out["bid_strategy"] = "LOWEST_COST_WITHOUT_CAP"
    if OBJECTIVES[c["objective"]][1]:
        out["promoted_object"] = {"pixel_id": a.get("pixel_id") or cfg["PIXEL_ID"],
                                  "custom_event_type": a["event"]}
    if c["objective"] in ("OUTCOME_SALES", "OUTCOME_LEADS", "OUTCOME_TRAFFIC"):
        out["destination_type"] = "WEBSITE"
    if c["objective"] == "OUTCOME_APP_PROMOTION":
        out["destination_type"] = "APP"
        out["promoted_object"] = _app(c)
        if a["optimization_goal"] != "APP_INSTALLS":
            out["promoted_object"]["custom_event_type"] = a["event"]
        targeting["user_os"] = [store_os(c["object_store_url"])]
        targeting["device_platforms"] = ["mobile"]
    if a.get("start_time"):
        out["start_time"] = _with_offset(a["start_time"])
    if a.get("end_time"):
        out["end_time"] = _with_offset(a["end_time"])
    if a.get("dsa_name"):
        out["dsa_beneficiary"] = out["dsa_payor"] = a["dsa_name"]
    return out


def _with_offset(local):
    """'2027-01-05T09:00' as typed in the browser -> ISO 8601 with this Mac's UTC offset."""
    return datetime.datetime.fromisoformat(local).astimezone().isoformat()


def creative_payload(ad, cfg, media, app=None):
    """media holds what was uploaded or looked up: image_hash, video_id, thumb_url, creator_id.
    app is set for app promotion ads: the ad then links to the app's store page."""
    kind, page, ig = ad["type"], cfg["PAGE_ID"], cfg.get("IG_USER_ID")
    link = app["object_store_url"] if app else ad["url"]
    cta = {"type": ad.get("cta") or ("INSTALL_MOBILE_APP" if app else "LEARN_MORE"),
           "value": {"link": link}}
    if app and ad.get("app_link"):
        cta["value"]["app_link"] = ad["app_link"].strip()
    out = {"name": ad["name"].strip()}
    if ad.get("url_tags"):
        out["url_tags"] = ad["url_tags"].lstrip("?")

    if kind in ("partnership_code", "partnership_post"):
        out["object_id"] = page
        out["facebook_branded_content"] = {"sponsor_page_id": page}
        out["instagram_branded_content"] = {"sponsor_id": ig}
        out["call_to_action"] = cta
        out["branded_content"] = {"ad_format": _identity(ad)}
        if kind == "partnership_code":
            out["branded_content"]["instagram_boost_post_access_token"] = ad["ad_code"].strip()
        else:
            out["source_instagram_media_id"] = ad["ig_media_id"].strip()
        return out

    story = {"page_id": page}
    if ig:
        story["instagram_user_id"] = ig
    out["object_story_spec"] = story
    if kind == "partnership_new":
        out["instagram_branded_content"] = {"sponsor_id": media["creator_id"]}
        out["branded_content"] = {"ad_format": _identity(ad)}
    if len(media["assets"]) > 1:
        out["asset_feed_spec"] = _placement_spec(ad, media["assets"], link, cta)
        return out
    single = media["assets"][0]
    if has_text_options(ad):
        out["asset_feed_spec"] = _text_options_spec(ad, single, link, cta)
        return out
    first = {f: (texts(ad, f) or [None])[0] for f in TEXT_FIELDS}
    if "video_id" in single:
        story["video_data"] = _clean({
            "video_id": single["video_id"], "image_url": single.get("thumb_url"),
            "image_hash": single.get("thumb_hash"), "message": first["primary_text"],
            "title": first["headline"], "link_description": first["description"],
            "call_to_action": cta})
    else:
        story["link_data"] = _clean({
            "image_hash": single["image_hash"], "link": link,
            "message": first["primary_text"], "name": first["headline"],
            "description": first["description"], "call_to_action": cta})
    return out


def _feed_basics(link, cta, video):
    link_url = {"website_url": link}
    if cta["value"].get("app_link"):
        link_url["deeplink_url"] = cta["value"]["app_link"]
    return {"ad_formats": ["SINGLE_VIDEO" if video else "SINGLE_IMAGE"],
            "link_urls": [link_url], "call_to_action_types": [cta["type"]]}


def _add_texts(out, ad):
    for field, (key, _) in TEXT_FIELDS.items():
        options = texts(ad, field)
        if options:
            out[key] = [{"text": t} for t in options]
    return out


def _text_options_spec(ad, single, link, cta):
    """One file with several primary texts, headlines or descriptions: Meta shows each
    person the mix it expects to work best (Ads Manager's 'multiple text options')."""
    video = "video_id" in single
    out = _feed_basics(link, cta, video)
    out["optimization_type"] = "DEGREES_OF_FREEDOM"
    if video:
        item = {"video_id": single["video_id"]}
        if single.get("thumb_hash"):
            item["thumbnail_hash"] = single["thumb_hash"]
        else:
            item["thumbnail_url"] = single.get("thumb_url")
        out["videos"] = [item]
    else:
        out["images"] = [{"hash": single["image_hash"]}]
    return _add_texts(out, ad)


def _placement_spec(ad, assets, link, cta):
    """One creative that shows each size in its own placements (placement asset
    customization). The 1:1 file, or else the first file, covers everything else."""
    video = "video_id" in assets[0]
    default = next((a for a in assets if a["slots"] == ["square"]), assets[0])
    rules, items = [], []
    for slot, spec in PLACEMENTS.items():
        if any(slot in a["slots"] for a in assets):
            spec = {k: list(v) for k, v in spec.items()}
            if video:  # Explore home shows images only
                spec["instagram_positions"] = [p for p in spec.get("instagram_positions", [])
                                               if p != "explore_home"] or None
                spec = {k: v for k, v in spec.items() if v}
            rules.append({"customization_spec": spec,
                          ("video_label" if video else "image_label"): {"name": slot}})
    rules.append({"customization_spec": {},
                  ("video_label" if video else "image_label"): {"name": "default"}})
    for a in assets:
        labels = [s for s in a["slots"] if s != "square"] + (["default"] if a is default else [])
        if not labels:
            continue  # a second fallback file would never be shown
        tags = [{"name": n} for n in labels]
        items.append({"video_id": a["video_id"], "thumbnail_url": a["thumb_url"], "adlabels": tags}
                     if video else {"hash": a["image_hash"], "adlabels": tags})
    out = _feed_basics(link, cta, video)
    out.update({"optimization_type": "PLACEMENT", "videos" if video else "images": items,
                "asset_customization_rules": rules})
    return _add_texts(out, ad)


def _identity(ad):
    return int(ad.get("identity") or DEFAULT_IDENTITY)


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "")}


def _prepare_media(client, account, cfg, ad, file_path, cache):
    """Uploads this ad's files, reusing anything already uploaded in this run."""
    media = {"assets": []}
    kind = ad["type"]
    assets = ad_assets(ad) if kind in FILE_TYPES else []
    for asset in assets:
        name, fid = asset["file_name"], asset["file_id"]
        item = {"slots": slots_of(asset)}
        if _ext(name) in VIDEO_EXT:
            if fid not in cache:
                cache[fid] = client.upload_video(account, file_path(fid), name)
            item["video_id"] = cache[fid]
            thumb = ad.get("thumb_id")
            if thumb and len(assets) == 1:
                if thumb not in cache:
                    cache[thumb] = client.upload_image(account, file_path(thumb), ad["thumb_name"])
                item["thumb_hash"] = cache[thumb]
            else:
                item["thumb_url"] = client.video_thumbnail(item["video_id"])
        else:
            if fid not in cache:
                cache[fid] = client.upload_image(account, file_path(fid), name)
            item["image_hash"] = cache[fid]
        media["assets"].append(item)
    if kind == "partnership_new":
        username = ad["creator_username"].strip().lstrip("@")
        if not username.replace(".", "").replace("_", "").isalnum():
            raise MetaError(f"'{username}' is not a valid Instagram username")
        res = client.get(cfg["IG_USER_ID"], fields=f"business_discovery.username({username}){{id}}")
        media["creator_id"] = res["business_discovery"]["id"]
    return media


def lookup_adsets(client, adset_ids, account_id=None):
    """Reads the chosen ad sets from Meta: their objective and, for app ads, the store link."""
    targets = []
    for adset_id in adset_ids:
        if not str(adset_id).isdigit():
            raise MetaError("Ad set IDs must be numbers")
        res = client.get(str(adset_id), fields="name,account_id,campaign_id,promoted_object,"
                                               "campaign{name,objective,promoted_object}")
        if account_id and res.get("account_id") != account_id:
            raise MetaError(f"Ad set {res.get('name', adset_id)} belongs to another ad account")
        campaign = res.get("campaign", {})
        url = (res.get("promoted_object") or {}).get("object_store_url") \
            or (campaign.get("promoted_object") or {}).get("object_store_url")
        is_app = campaign.get("objective") in APP_OBJECTIVES
        targets.append({"id": str(adset_id), "name": res.get("name", str(adset_id)),
                        "objective": campaign.get("objective"),
                        "app": {"object_store_url": url} if is_app and url else None})
    return targets


def launch(client, cfg, spec, state, file_path, save, currency, targets=None):
    """Creates everything PAUSED. Safe to call again with the same state: finished
    objects are skipped, so only what failed is retried.
    With targets, adds every ad to each of those existing ad sets instead."""
    account = "act_" + cfg["AD_ACCOUNT_ID"].replace("act_", "")
    for key in ("ads", "adsets", "media", "creatives"):
        state.setdefault(key, {})
    state["mode"] = "existing" if targets else "new"
    state["status"], state["error"] = "running", None
    state["total"] = len(spec["ads"]) * len(targets or [None])
    save(state)
    try:
        if not targets:
            if not state.get("campaign_id"):
                state["campaign_id"] = client.post(
                    f"{account}/campaigns", campaign_payload(spec, currency))["id"]
                save(state)
            c = spec["campaign"]
            new_app = _app(c) if c["objective"] == "OUTCOME_APP_PROMOTION" else None
        for ad in spec["ads"]:
            for target in targets or [None]:
                key = f"{ad['id']}:{target['id']}" if target else ad["id"]
                entry = state["ads"].setdefault(key, {})
                if entry.get("ad_id"):
                    continue
                label = f"{ad['name']} \u2192 {target['name']}" if target else ad["name"]
                entry.update(name=label, error=None, step="uploading")
                save(state)
                app = target["app"] if target else new_app
                # One creative can serve several ad sets unless they link to different apps.
                creative_key = f"{ad['id']}:{app['object_store_url'] if app else ''}"
                try:
                    if creative_key not in state["creatives"]:
                        media = _prepare_media(client, account, cfg, ad, file_path, state["media"])
                    if target:
                        entry["adset_id"] = target["id"]
                    else:
                        entry["adset_id"] = _new_adset(
                            client, account, cfg, spec, state, ad, currency)
                    entry["step"] = "creating"
                    save(state)
                    if creative_key not in state["creatives"]:
                        notes = []
                        state["creatives"][creative_key] = _create_creative(
                            client, account, cfg, ad, media, app, state["media"], notes)
                        if notes:
                            state.setdefault("notes", {})[creative_key] = notes[0]
                    note = state.get("notes", {}).get(creative_key)
                    if note:
                        entry["note"] = note
                    entry["ad_id"] = client.post(f"{account}/ads", {
                        "name": ad["name"].strip(), "adset_id": entry["adset_id"],
                        "creative": {"creative_id": state["creatives"][creative_key]},
                        "status": "PAUSED"})["id"]
                    entry["step"] = "done"
                except (MetaError, KeyError, OSError) as e:
                    entry.update(step="failed", error=str(e))
                    # So that an edited row gets a fresh creative, unless other ads use it.
                    if not any(k.split(":")[0] == ad["id"] and v.get("ad_id")
                               for k, v in state["ads"].items()):
                        state["creatives"].pop(creative_key, None)
                save(state)
        state["status"] = "finished"
    except Exception as e:  # anything here stops the whole run; show it in the UI
        state["status"], state["error"] = "stopped", str(e)
    save(state)
    return state


IG_VIDEO_NOT_ON_FACEBOOK = 1815279


TEXT_FALLBACK_NOTE = ("Meta refused several text options for this ad, so it was made with "
                      "only the first primary text, headline and description. Meta said: ")


def _create_creative(client, account, cfg, ad, media, app, cache, notes=None):
    payload = creative_payload(ad, cfg, media, app)
    try:
        return client.post(f"{account}/adcreatives", payload)["id"]
    except MetaError as e:
        if ad["type"] in FILE_TYPES and has_text_options(ad):
            # Better one ad with one text than no ad; the note says what happened.
            single = creative_payload(first_text_only(ad), cfg, media, app)
            creative_id = client.post(f"{account}/adcreatives", single)["id"]
            if notes is not None:
                notes.append(TEXT_FALLBACK_NOTE + str(e))
            return creative_id
        if e.subcode != IG_VIDEO_NOT_ON_FACEBOOK or \
                ad["type"] not in ("partnership_code", "partnership_post"):
            raise
    # Meta wants the creator's Instagram video copied to Facebook first; do that, then retry.
    code = ad.get("ad_code", "").strip() if ad["type"] == "partnership_code" else None
    media_id = ad.get("ig_media_id", "").strip() or _media_for_code(client, account, cfg, code)
    key = f"ig-video:{media_id}"
    if key not in cache:
        cache[key] = client.upload_partnership_video(account, media_id, code)
    return client.post(f"{account}/adcreatives", payload)["id"]


def _media_for_code(client, account, cfg, code):
    """Finds the Instagram post a partnership ad code points to."""
    business = (client.get(account, fields="business").get("business") or {}).get("id")
    if not business:
        raise MetaError("Couldn't find this ad account's business portfolio to look up the "
                        "ad code. Use the 'Creator post ID' type with the post's media ID")
    res = client.get(f"{business}/partnership-ads-advertisable-content",
                     ig_user_id=cfg["IG_USER_ID"], ad_codes=[code], fields="content_id")
    if not res.get("data"):
        raise MetaError("Meta couldn't find the post for this ad code. Use the 'Creator post ID' "
                        "type with the post's media ID instead")
    return res["data"][0]["content_id"]


def _new_adset(client, account, cfg, spec, state, ad, currency):
    per_ad = spec["adset"].get("structure") == "per_ad"
    key = ad["id"] if per_ad else "shared"
    if key not in state["adsets"]:
        name = ad["name"] if per_ad else spec["adset"].get("name") or \
            spec["campaign"]["name"] + " - Ad set"
        state["adsets"][key] = client.post(
            f"{account}/adsets",
            adset_payload(spec, cfg, state["campaign_id"], name, currency))["id"]
    return state["adsets"][key]


def activate(client, state, save):
    """Switches on the ads that were created. For a new campaign also its ad sets and the
    campaign; existing ad sets and campaigns are left as they are."""
    done = [e for e in state.get("ads", {}).values() if e.get("ad_id")]
    if not done:
        raise MetaError("There are no created ads to activate")
    for entry in done:
        client.post(entry["ad_id"], {"status": "ACTIVE"})
    if state.get("mode") == "existing":
        state["activated"] = True
        return save(state)
    for adset_id in sorted({e["adset_id"] for e in done}):
        client.post(adset_id, {"status": "ACTIVE"})
    client.post(state["campaign_id"], {"status": "ACTIVE"})
    state["activated"] = True
    save(state)


class DryRunClient:
    """Records what would be sent without contacting Meta."""

    def __init__(self):
        self.calls = []

    def _fake(self, edge, payload):
        self.calls.append({"endpoint": edge, "payload": payload})
        return f"<{edge.split('/')[-1]}-{len(self.calls)}>"

    def post(self, path, params, files=None):
        return {"id": self._fake(path, params)}

    def get(self, path, **params):
        self.calls.append({"endpoint": f"GET {path}", "payload": params})
        return {"business_discovery": {"id": "<creator-ig-id>"}}

    def upload_image(self, account, path, name):
        return self._fake(f"{account}/adimages", {"file": name})

    def upload_video(self, account, path, name):
        return self._fake(f"{account}/advideos", {"file": name})

    def video_thumbnail(self, video_id):
        return "<auto-thumbnail-url>"

    def upload_partnership_video(self, account, media_id, ad_code=None):
        return self._fake(f"{account}/advideos", {"source_instagram_media_id": media_id,
                                                  "partnership_ad_ad_code": ad_code})
