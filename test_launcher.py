"""Run: python3 -m unittest -v  (no network, nothing is sent to Meta)"""
import unittest

import editor
import launcher
import server
from meta_api import MetaError

CFG = {"AD_ACCOUNT_ID": "1", "PAGE_ID": "2", "IG_USER_ID": "3", "PIXEL_ID": "4"}


def spec(*ads, **adset):
    return {
        "campaign": {"name": "Test", "objective": "OUTCOME_SALES", "daily_budget": "500",
                     "budget_level": "adset"},
        "adset": {"countries": ["in"], "age_min": "18", "age_max": "65", "event": "PURCHASE",
                  "advantage_audience": True, "optimization_goal": "OFFSITE_CONVERSIONS", **adset},
        "ads": list(ads),
    }


def ad(i, kind, **extra):
    return {"id": str(i), "name": f"ad {i}", "type": kind, "url": "https://example.com", **extra}


ALL_TYPES = [
    ad(1, "image", file_id="a", file_name="a.jpg"),
    ad(2, "video", file_id="b", file_name="b.mp4"),
    ad(3, "partnership_code", ad_code="CODE"),
    ad(4, "partnership_post", ig_media_id="123"),
    ad(5, "partnership_new", file_id="c", file_name="c.png", creator_username="@some.one"),
]


def run(client, s, state=None):
    return launcher.launch(client, CFG, s, {} if state is None else state,
                           lambda f: f, lambda st: None, "INR")


class LauncherTests(unittest.TestCase):
    def test_every_ad_type_is_created_paused(self):
        client = launcher.DryRunClient()
        state = run(client, spec(*ALL_TYPES))
        self.assertEqual(launcher.validate(spec(*ALL_TYPES), CFG), [])
        self.assertEqual([e["step"] for e in state["ads"].values()], ["done"] * 5)
        created = [c["payload"] for c in client.calls if "status" in c["payload"]]
        self.assertEqual(len(created), 7)  # campaign, one ad set, five ads
        self.assertTrue(all(p["status"] == "PAUSED" for p in created))

    def test_budget_is_in_minor_units_and_on_one_level(self):
        s = spec(ALL_TYPES[0])
        self.assertEqual(launcher.adset_payload(s, CFG, "c", "n", "INR")["daily_budget"], 50000)
        self.assertEqual(launcher.adset_payload(s, CFG, "c", "n", "JPY")["daily_budget"], 500)
        s["campaign"]["budget_level"] = "campaign"
        self.assertEqual(launcher.campaign_payload(s, "INR")["daily_budget"], 50000)
        self.assertNotIn("daily_budget", launcher.adset_payload(s, CFG, "c", "n", "INR"))

    def test_retry_creates_only_what_failed(self):
        class Flaky(launcher.DryRunClient):
            def post(self, path, params, files=None):
                if path.endswith("/adcreatives") and params["name"] == "ad 3":
                    raise MetaError("bad code")
                return super().post(path, params, files)

        state = run(Flaky(), spec(*ALL_TYPES[:3]))
        self.assertEqual(state["ads"]["3"]["step"], "failed")
        retry = launcher.DryRunClient()
        run(retry, spec(*ALL_TYPES[:3]), state)
        self.assertEqual([c["endpoint"] for c in retry.calls], ["act_1/adcreatives", "act_1/ads"])

    def test_one_ad_set_per_ad(self):
        client = launcher.DryRunClient()
        run(client, spec(*ALL_TYPES[:2], structure="per_ad"))
        self.assertEqual(sum(c["endpoint"].endswith("/adsets") for c in client.calls), 2)

    def test_validation_catches_bad_rows(self):
        errors = launcher.validate(
            spec(ad(1, "video", file_id="a", file_name="a.gif"),
                 ad(2, "partnership_code", url="http://x"), age_max="40"), CFG)
        self.assertEqual(len(errors), 4)

    def test_activate_only_touches_created_objects(self):
        client = launcher.DryRunClient()
        state = {"campaign_id": "C", "ads": {"1": {"ad_id": "A", "adset_id": "S"},
                                             "2": {"error": "x", "adset_id": "S2"}}}
        launcher.activate(client, state, lambda s: None)
        self.assertEqual([c["endpoint"] for c in client.calls], ["A", "S", "C"])


IOS = "https://apps.apple.com/in/app/x/id1"
ANDROID = "https://play.google.com/store/apps/details?id=x"


def app_spec(store, goal="APP_INSTALLS", event=None):
    s = spec(ad(1, "image", file_id="a", file_name="a.jpg", url=""),
             optimization_goal=goal, event=event)
    s["campaign"].update(objective="OUTCOME_APP_PROMOTION", application_id="9",
                         object_store_url=store, skadnetwork=True)
    return s


class FakeAccount(launcher.DryRunClient):
    """Two app ad sets (iOS and Android) and one website ad set."""

    def get(self, path, **params):
        objective = "OUTCOME_SALES" if path == "3" else "OUTCOME_APP_PROMOTION"
        promoted = {} if path == "3" else {"object_store_url": IOS if path == "1" else ANDROID}
        return {"name": "set " + path, "promoted_object": promoted,
                "campaign": {"objective": objective}}


class AppAndExistingTests(unittest.TestCase):
    def test_app_campaign(self):
        client = launcher.DryRunClient()
        self.assertEqual(launcher.validate(app_spec(IOS), CFG), [])
        run(client, app_spec(IOS))
        sent = {c["endpoint"].split("/")[-1]: c["payload"] for c in client.calls}
        self.assertTrue(sent["campaigns"]["is_skadnetwork_attribution"])
        self.assertEqual(sent["adsets"]["targeting"]["user_os"], ["iOS"])
        self.assertNotIn("custom_event_type", sent["adsets"]["promoted_object"])
        link = sent["adcreatives"]["object_story_spec"]["link_data"]
        self.assertEqual((link["link"], link["call_to_action"]["type"]),
                         (IOS, "INSTALL_MOBILE_APP"))

    def test_android_in_app_event(self):
        s = app_spec(ANDROID, "OFFSITE_CONVERSIONS", "PURCHASE")
        self.assertEqual(launcher.validate(s, CFG), [])
        self.assertNotIn("is_skadnetwork_attribution", launcher.campaign_payload(s, "INR"))
        adset = launcher.adset_payload(s, CFG, "c", "n", "INR")
        self.assertEqual(adset["promoted_object"]["custom_event_type"], "PURCHASE")
        self.assertEqual(adset["targeting"]["user_os"], ["Android"])

    def test_add_to_existing_ad_sets(self):
        client = FakeAccount()
        targets = launcher.lookup_adsets(client, ["1", "2", "3"])
        s = spec(ad(1, "image", file_id="a", file_name="a.jpg"))
        s["mode"] = "existing"
        self.assertEqual(launcher.validate(s, CFG, targets), [])
        state = launcher.launch(client, CFG, s, {}, lambda f: f, lambda st: None, "INR", targets)
        endpoints = [c["endpoint"].split("/")[-1] for c in client.calls]
        self.assertNotIn("campaigns", endpoints)
        self.assertNotIn("adsets", endpoints)
        self.assertEqual(endpoints.count("adimages"), 1)
        self.assertEqual(endpoints.count("adcreatives"), 3)  # one per destination
        self.assertEqual(endpoints.count("ads"), 3)

        activator = launcher.DryRunClient()
        launcher.activate(activator, state, lambda st: None)
        self.assertEqual(len(activator.calls), 3)  # only the ads

    def test_existing_web_ad_set_needs_url(self):
        targets = launcher.lookup_adsets(FakeAccount(), ["3"])
        s = spec(ad(1, "image", file_id="a", file_name="a.jpg", url=""))
        s["mode"] = "existing"
        self.assertEqual(len(launcher.validate(s, CFG, targets)), 1)


class RateLimitTests(unittest.TestCase):
    def test_limited_check_fails_fast_with_advice(self):
        import io
        import urllib.error
        import meta_api
        body = b'{"error": {"message": "User request limit reached", "code": 17}}'
        waits = []
        original = meta_api.urllib.request.urlopen

        def limited(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 400, "", {}, io.BytesIO(body))

        meta_api.urllib.request.urlopen = limited
        try:
            client = meta_api.MetaClient("t", sleep=waits.append, retries=0)
            with self.assertRaises(MetaError) as e:
                client.get("act_1")
            self.assertIn("Wait 15 to 60 minutes", str(e.exception))
            self.assertEqual(waits, [])
        finally:
            meta_api.urllib.request.urlopen = original


class TokenTests(unittest.TestCase):
    def test_each_account_uses_a_token_that_reaches_it(self):
        import json as _json
        cfg = {"ACCESS_TOKEN": "main", "EXTRA_TOKENS": _json.dumps({"Brand B": "second"}),
               "AD_ACCOUNT_IDS": "111,222"}
        reach = {"main": {"act_111"}, "second": {"act_222"}}
        original = server.make_client

        class Client:
            def __init__(self, token):
                self.token = token

            def get(self, path, **params):
                if path not in reach[self.token]:
                    raise MetaError("no access", 100)
                return {"name": path, "currency": "INR"}

        server.make_client = lambda c, **kw: Client(c["ACCESS_TOKEN"])
        server.TOKEN_FOR.clear()
        try:
            rows = {r["id"]: r for r in server.accounts(cfg)}
            self.assertEqual((rows["111"]["token"], rows["222"]["token"]), ("Main", "Brand B"))
            self.assertEqual(server.for_account(cfg, "222")["ACCESS_TOKEN"], "second")
            self.assertEqual(server.for_account(cfg, "111")["ACCESS_TOKEN"], "main")
        finally:
            server.make_client = original
            server.TOKEN_FOR.clear()

    def test_admin_save_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            server.admin_save({"add_tokens": [{"name": "Main", "token": "x" * 50}], "accounts": ["1"]})
        with self.assertRaises(ValueError):
            server.admin_save({"accounts": ["act_abc"]})


class AdCopyTests(unittest.TestCase):
    LINK = {"id": "1", "name": "C", "url_tags": "a=1", "object_story_spec": {"page_id": "2", "link_data": {
        "image_hash": "h", "picture": "p", "message": "old", "name": "H", "link": "https://a.com",
        "call_to_action": {"type": "SHOP_NOW", "value": {"link": "https://a.com"}}}}}

    def test_link_ad_rebuilt_with_changes(self):
        out = editor.build_creative(self.LINK, {"primary_text": "new", "link": "https://b.com",
                                                "cta": "LEARN_MORE", "url_tags": "b=2"})
        d = out["object_story_spec"]["link_data"]
        self.assertEqual((d["message"], d["link"], d["call_to_action"]),
                         ("new", "https://b.com", {"type": "LEARN_MORE", "value": {"link": "https://b.com"}}))
        self.assertNotIn("picture", d)  # Meta refuses both picture and hash
        self.assertEqual(out["url_tags"], "b=2")
        self.assertEqual(self.LINK["object_story_spec"]["link_data"]["message"], "old")

    def test_existing_post_allows_only_url_tags(self):
        post = {"id": "1", "object_story_id": "1_2"}
        self.assertFalse(editor.read_copy(post)["editable"])
        with self.assertRaises(MetaError):
            editor.build_creative(post, {"headline": "x"})
        self.assertEqual(editor.build_creative(post, {"url_tags": "x=1"})["object_story_id"], "1_2")

    def test_asset_feed_first_text_changes(self):
        c = {"id": "1", "asset_feed_spec": {"bodies": [{"text": "a"}, {"text": "b"}],
                                            "images": [{"hash": "h", "url": "u"}]}}
        self.assertEqual(editor.read_copy(c)["primary_text_2"], "b")
        afs = editor.build_creative(c, {"primary_text": "z"})["asset_feed_spec"]
        self.assertEqual(afs["bodies"], [{"text": "z"}, {"text": "b"}])
        self.assertNotIn("url", afs["images"][0])

    def test_text_options_added_removed_and_deduped(self):
        c = {"id": "1", "asset_feed_spec": {"bodies": [{"text": "a"}, {"text": "b"}],
                                            "titles": [{"text": "t", "adlabels": [{"name": "x"}]}],
                                            "images": [{"hash": "h"}]}}
        afs = editor.build_creative(c, {"primary_text_2": "", "primary_text_3": "c",
                                        "primary_text_4": "a", "headline_2": "u"})["asset_feed_spec"]
        self.assertEqual(afs["bodies"], [{"text": "a"}, {"text": "c"}])
        self.assertEqual(afs["titles"], [{"text": "t", "adlabels": [{"name": "x"}]}, {"text": "u"}])

    def test_second_text_turns_one_text_ad_into_options(self):
        out = editor.build_creative(self.LINK, {"primary_text_2": "second", "headline_2": "H2"})
        afs = out["asset_feed_spec"]
        self.assertEqual(out["object_story_spec"], {"page_id": "2"})
        self.assertEqual(afs["bodies"], [{"text": "old"}, {"text": "second"}])
        self.assertEqual(afs["titles"], [{"text": "H"}, {"text": "H2"}])
        self.assertEqual((afs["images"], afs["call_to_action_types"], afs["link_urls"]),
                         ([{"hash": "h"}], ["SHOP_NOW"], [{"website_url": "https://a.com"}]))
        self.assertEqual(afs["optimization_type"], "DEGREES_OF_FREEDOM")
        ok = {"level": "ad", "id": "5", "op": "update", "fields": {"copy": {"primary_text_2": "x"}}}
        self.assertIsNone(editor.check(ok))
        ok["fields"]["copy"] = {"headline_3": "x" * 300}
        self.assertIn("255", editor.check(ok))

    PA_POST = {"id": "7", "name": "PA", "object_id": "2", "source_instagram_media_id": "555",
               "call_to_action_type": "INSTALL_MOBILE_APP", "link_url": "https://play.google.com/x",
               "branded_content": {"ad_format": 1}, "instagram_branded_content": {"sponsor_id": "9"},
               "facebook_branded_content": {"sponsor_page_id": "2"}, "effective_object_story_id": "1_2"}

    def test_partnership_identity_changes_and_stays_partnership(self):
        info = editor.read_copy(self.PA_POST)
        self.assertEqual((info["partnership"], info["identity"], info["editable"]), (True, "1", False))
        out = editor.build_creative(self.PA_POST, {"identity": "3"})
        self.assertEqual(out["branded_content"], {"ad_format": 3})
        self.assertEqual(out["source_instagram_media_id"], "555")
        self.assertEqual(out["instagram_branded_content"], {"sponsor_id": "9"})
        self.assertEqual(out["call_to_action"]["type"], "INSTALL_MOBILE_APP")
        self.assertNotIn("object_story_id", out)
        self.assertEqual(self.PA_POST["branded_content"], {"ad_format": 1})

    def test_url_tags_on_partnership_post_keep_partnership(self):
        out = editor.build_creative(self.PA_POST, {"url_tags": "x=1"})
        self.assertEqual((out["branded_content"], out["url_tags"]), ({"ad_format": 1}, "x=1"))

    def test_identity_refused_where_it_does_not_apply(self):
        with self.assertRaises(MetaError):
            editor.build_creative(self.LINK, {"identity": "3"})
        ad = {"level": "ad", "op": "update", "id": "1"}
        self.assertIn("Identity", editor.check({**ad, "fields": {"copy": {"identity": "5"}}}))
        self.assertIsNone(editor.check({**ad, "fields": {"copy": {"identity": "3"}}}))

    def test_partnership_with_own_files_keeps_text_editable(self):
        c = {**self.LINK, "branded_content": {"ad_format": 2}, "instagram_branded_content": {"sponsor_id": "9"}}
        out = editor.build_creative(c, {"identity": "3", "headline": "New"})
        self.assertEqual(out["branded_content"]["ad_format"], 3)
        self.assertEqual(out["object_story_spec"]["link_data"]["name"], "New")

    def test_checks_for_new_settings(self):
        ok = {"level": "adset", "op": "update", "id": "1"}
        self.assertIsNone(editor.check({**ok, "fields": {"bid_strategy": "COST_CAP", "bid_amount": 5}}))
        self.assertIn("bid strategy", editor.check({**ok, "fields": {"bid_strategy": "X"}}))
        self.assertIn("ROAS", editor.check({**ok, "fields": {"bid_constraints": {"roas_average_floor": 0}}}))
        self.assertIsNone(editor.check({**ok, "fields": {"daily_spend_cap": ""}}))
        self.assertIn("location", editor.check({**ok, "fields": {"targeting": {"geo_locations": {}}}}))
        ad = {"level": "ad", "op": "update", "id": "1"}
        self.assertIn("https", editor.check({**ad, "fields": {"copy": {"link": "a.com"}}}))
        self.assertIsNone(editor.check({**ad, "fields": {"status": "DELETED"}}))
        self.assertEqual(editor._fields({"spend_cap": "", "daily_spend_cap": ""}, "INR"),
                         {"spend_cap": 922337203685478, "daily_spend_cap": 0})


class LostRunTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp()
        self.saved = (server.RUNS, server.make_client, server.load_config)
        server.RUNS = self.dir
        server.load_config = lambda: {"ACCESS_TOKEN": "t", "AD_ACCOUNT_IDS": "111"}
        self.owner = "111"
        test = self

        class Client:
            def get(self, path, **params):
                return {i: {"account_id": test.owner} for i in params["ids"].split(",")}
        server.make_client = lambda cfg, **kw: Client()

    def tearDown(self):
        server.RUNS, server.make_client, server.load_config = self.saved

    RUN = "a" * 32

    def kept(self):
        return {"run_id": self.RUN, "account_id": "111", "mode": "new", "campaign_id": "5",
                "adsets": {"x": "6"}, "creatives": {"c": "7"}, "status": "running",
                "ads": {"a": {"ad_id": "8", "adset_id": "6", "name": "A"}, "b": {"name": "B", "error": "boom"}}}

    def test_restart_recovers_from_page_copy(self):
        state = server.get_run(self.RUN, self.kept())
        self.assertEqual((state["status"], state["campaign_id"], state["ads"]["a"]["ad_id"]),
                         ("stopped", "5", "8"))
        self.assertNotIn("ad_id", state["ads"]["b"])
        self.assertEqual(state["ads"]["a"]["adset_id"], "6")
        self.assertEqual(server.load_run(self.RUN)["adsets"], {"x": "6"})

    def test_lost_without_copy_explains(self):
        with self.assertRaises(MetaError) as e:
            server.get_run(self.RUN)
        self.assertIn("restarted", str(e.exception))

    def test_copy_with_other_accounts_objects_is_refused(self):
        self.owner = "999"
        with self.assertRaises(MetaError):
            server.get_run(self.RUN, self.kept())


class LoginTests(unittest.TestCase):
    def setUp(self):
        server.TEAM_PASSWORD = "a-long-team-password"
        server.FAILED_LOGINS.clear()

    def test_session_cookie(self):
        token = server.new_session()
        self.assertTrue(server.valid_session("x=1; session=" + token))
        self.assertFalse(server.valid_session("session=" + token[:-1] + "x"))
        self.assertFalse(server.valid_session("session=1." + server.sign(1)))
        self.assertFalse(server.valid_session(None))

    def test_wrong_passwords_lock_out(self):
        self.assertTrue(server.check_password("a", "a-long-team-password")[0])
        for _ in range(10):
            self.assertFalse(server.check_password("a", "guess")[0])
        self.assertFalse(server.check_password("a", "a-long-team-password")[0])
        self.assertTrue(server.check_password("b", "a-long-team-password")[0])


SIZES = [{"file_id": "s", "file_name": "x_1x1.jpg", "slot": "square"},
         {"file_id": "f", "file_name": "x_4x5.jpg", "slot": "feed"},
         {"file_id": "r", "file_name": "x_reel.jpg", "slot": "reel"},
         {"file_id": "t", "file_name": "x_story.jpg", "slot": "story"},
         {"file_id": "l", "file_name": "x_1200x628.jpg", "slot": "landscape"}]


class IdentityTests(unittest.TestCase):
    def creatives(self, *ads):
        client = launcher.DryRunClient()
        run(client, spec(*ads))
        return [c["payload"] for c in client.calls if c["endpoint"].endswith("adcreatives")]

    def test_partnership_ads_default_to_dynamic_identity(self):
        made = self.creatives(*ALL_TYPES[2:])
        self.assertEqual([c["branded_content"]["ad_format"] for c in made], [3, 3, 3])

    def test_identity_can_be_changed(self):
        made = self.creatives(ad(3, "partnership_code", ad_code="C", identity="1"))
        self.assertEqual(made[0]["branded_content"]["ad_format"], 1)
        bad = launcher.validate(spec(ad(3, "partnership_code", ad_code="C", identity="7")), CFG)
        self.assertEqual(len(bad), 1)


class SizeTests(unittest.TestCase):
    def creative(self, assets, **extra):
        client = launcher.DryRunClient()
        run(client, spec(ad(1, "creative", assets=assets, primary_text="Hi", **extra)))
        return next(c["payload"] for c in client.calls if c["endpoint"].endswith("adcreatives"))

    def test_five_sizes_make_one_placement_creative(self):
        feed = self.creative(SIZES)["asset_feed_spec"]
        self.assertEqual(len(feed["images"]), 5)
        self.assertEqual([r["image_label"]["name"] for r in feed["asset_customization_rules"]],
                         ["feed", "reel", "story", "landscape", "default"])
        self.assertEqual(feed["asset_customization_rules"][-1]["customization_spec"], {})
        self.assertEqual(feed["bodies"], [{"text": "Hi"}])

    def test_one_vertical_video_fills_reels_and_stories(self):
        videos = [{"file_id": "f", "file_name": "a.mp4", "slot": "feed"},
                  {"file_id": "v", "file_name": "b.mp4", "slot": "vertical"}]
        feed = self.creative(videos)["asset_feed_spec"]
        self.assertEqual(feed["ad_formats"], ["SINGLE_VIDEO"])
        self.assertEqual([t["name"] for t in feed["videos"][1]["adlabels"]], ["reel", "story"])
        self.assertNotIn("explore_home", str(feed["asset_customization_rules"]))

    def test_single_file_stays_simple(self):
        self.assertNotIn("asset_feed_spec", self.creative(SIZES[:1]))

    FIVE = {**{f"primary_text_{n}": f"P{n}" for n in range(2, 6)},
            **{f"headline_{n}": f"H{n}" for n in range(1, 6)}, "headline": "H1",
            **{f"description_{n}": f"D{n}" for n in range(2, 6)}, "description": "D1"}

    def test_five_texts_on_one_file(self):
        c = self.creative(SIZES[:1], **self.FIVE)
        feed = c["asset_feed_spec"]
        self.assertEqual([b["text"] for b in feed["bodies"]], ["Hi", "P2", "P3", "P4", "P5"])
        self.assertEqual(len(feed["titles"]), 5)
        self.assertEqual(len(feed["descriptions"]), 5)
        self.assertEqual(feed["ad_formats"], ["SINGLE_IMAGE"])
        self.assertEqual(list(feed["images"][0]), ["hash"])
        self.assertEqual(c["object_story_spec"], {"page_id": "2", "instagram_user_id": "3"})
        self.assertEqual(feed["optimization_type"], "DEGREES_OF_FREEDOM")

    def test_five_texts_with_five_sizes(self):
        feed = self.creative(SIZES, **self.FIVE)["asset_feed_spec"]
        self.assertEqual(feed["optimization_type"], "PLACEMENT")
        self.assertEqual(len(feed["bodies"]), 5)
        self.assertEqual(len(feed["descriptions"]), 5)

    def test_one_video_with_text_options(self):
        feed = self.creative([{"file_id": "v", "file_name": "b.mp4", "slot": "square"}],
                             headline="One", headline_2="Other")["asset_feed_spec"]
        self.assertEqual(feed["ad_formats"], ["SINGLE_VIDEO"])
        self.assertIn("video_id", feed["videos"][0])
        self.assertEqual(feed["titles"], [{"text": "One"}, {"text": "Other"}])
        self.assertEqual(feed["bodies"], [{"text": "Hi"}])

    def test_refused_text_options_fall_back_to_one_text(self):
        class NoOptions(launcher.DryRunClient):
            def post(self, path, params, files=None):
                if path.endswith("/adcreatives") and "asset_feed_spec" in params:
                    raise MetaError("Invalid parameter", 100, 1)
                return super().post(path, params, files)

        client = NoOptions()
        state = run(client, spec(ad(1, "creative", assets=SIZES[:1], primary_text="Hi", **self.FIVE)))
        entry = state["ads"]["1"]
        self.assertEqual(entry["step"], "done")
        self.assertIn("only the first", entry["note"])
        made = [c["payload"] for c in client.calls if c["endpoint"].endswith("adcreatives")][-1]
        self.assertEqual(made["object_story_spec"]["link_data"]["name"], "H1")

    def test_long_option_is_caught(self):
        long = ad(1, "creative", assets=SIZES[:1], primary_text="Hi", primary_text_2="x" * 1100)
        self.assertEqual(len(launcher.validate(spec(long), CFG)), 1)

    def test_size_mistakes_are_caught(self):
        mixed = SIZES[:1] + [{"file_id": "v", "file_name": "b.mp4", "slot": "reel"}]
        double = SIZES[:2] + [{"file_id": "z", "file_name": "z.jpg", "slot": "feed"}]
        for assets in (mixed, double):
            self.assertEqual(len(launcher.validate(
                spec(ad(1, "creative", assets=assets)), CFG)), 1)


class InstagramVideoTests(unittest.TestCase):
    def test_video_is_copied_then_creative_retried(self):
        class NeedsCopy(launcher.DryRunClient):
            failed = False

            def post(self, path, params, files=None):
                if path.endswith("/adcreatives") and not self.failed:
                    self.failed = True
                    raise MetaError("Instagram video must be uploaded", 100, 1815279)
                return super().post(path, params, files)

            def get(self, path, **params):
                self.calls.append({"endpoint": "GET " + path, "payload": params})
                if path == "act_1":
                    return {"business": {"id": "B"}}
                return {"data": [{"content_id": "777"}]}

        client = NeedsCopy()
        state = run(client, spec(ALL_TYPES[2]))
        self.assertEqual(state["ads"]["3"]["step"], "done")
        copy = next(c for c in client.calls if c["endpoint"].endswith("/advideos"))
        self.assertEqual(copy["payload"], {"source_instagram_media_id": "777",
                                           "partnership_ad_ad_code": "CODE"})

    def test_other_errors_are_not_retried(self):
        class Broken(launcher.DryRunClient):
            def post(self, path, params, files=None):
                if path.endswith("/adcreatives"):
                    raise MetaError("nope", 100, 1)
                return super().post(path, params, files)

        state = run(Broken(), spec(ALL_TYPES[3]))
        self.assertEqual(state["ads"]["4"]["error"], "nope")


class EditorAccount(launcher.DryRunClient):
    """An ad account with one campaign, one ad set and one ad, all in account 1."""

    def get(self, path, **params):
        if path == "":
            return {i: {"account_id": "9" if i == "666" else "1"} for i in params["ids"].split(",")}
        return {"name": "Acct", "currency": "INR"}

    def get_all(self, path, on_page=None, page_size=100, **params):
        self.calls.append({"endpoint": "GET " + path, "payload": params})
        if path.endswith("/insights"):
            level = params["level"]
            return [{f"{level}_id": "1", "spend": "10.5", "impressions": "100", "clicks": "3",
                     "actions": [{"action_type": "mobile_app_install", "value": "2"}]}]
        return [{"id": "1", "name": path.split("/")[-1]}]


class EditorTests(unittest.TestCase):
    def test_download(self):
        data = editor.download(EditorAccount(), "act_1")
        self.assertEqual((len(data["campaigns"]), data["factor"]), (1, 100))
        self.assertEqual(data["insights"]["1"]["installs"], 2)

    def test_live_only_and_name_filter(self):
        client = EditorAccount()
        editor.download(client, "act_1", scope="live", name="Diwali")
        ads = next(c["payload"] for c in client.calls if c["endpoint"] == "GET act_1/ads")
        self.assertNotIn("PAUSED", ads["effective_status"])
        self.assertEqual(ads["filtering"][0], {"field": "campaign.name", "operator": "CONTAIN",
                                               "value": "Diwali"})
        client = EditorAccount()
        editor.download(client, "act_1", scope="all")
        ads = next(c["payload"] for c in client.calls if c["endpoint"] == "GET act_1/ads")
        self.assertIn("PAUSED", ads["effective_status"])
        self.assertNotIn("filtering", ads)

    def test_apply_updates_and_copies(self):
        client = EditorAccount()
        changes = [
            {"key": "a", "op": "update", "level": "adset", "id": "1",
             "fields": {"daily_budget": "2500.5", "status": "PAUSED"}},
            {"key": "b", "op": "copy", "level": "ad", "id": "1", "to": "2"},
            {"key": "c", "op": "update", "level": "ad", "id": "1", "fields": {"daily_budget": 5}},
            {"key": "d", "op": "update", "level": "campaign", "id": "1", "fields": {"name": " "}},
        ]
        state = editor.apply(client, "1", "INR", changes, {}, lambda s: None)
        self.assertEqual([state["results"][k]["ok"] for k in "abcd"], [True, True, False, False])
        posts = [c for c in client.calls if "status" in c["payload"] or "copies" in c["endpoint"]]
        self.assertEqual(posts[0]["payload"], {"daily_budget": 250050, "status": "PAUSED"})
        self.assertEqual(posts[1]["payload"]["adset_id"], "2")
        self.assertEqual(posts[1]["payload"]["status_option"], "PAUSED")

    def test_other_accounts_objects_are_refused(self):
        state = editor.apply(EditorAccount(), "1", "INR", [
            {"key": "a", "op": "update", "level": "ad", "id": "666", "fields": {"name": "x"}}],
            {}, lambda s: None)
        self.assertEqual(state["status"], "stopped")
        self.assertEqual(state["results"], {})


class AccountTests(unittest.TestCase):
    def test_only_listed_accounts(self):
        self.assertEqual(server.for_account({}, "391323574362391")["AD_ACCOUNT_ID"],
                         "391323574362391")
        for bad in ("", None, "999"):
            with self.assertRaises(MetaError):
                server.for_account({}, bad)

    def test_ad_set_from_other_account_is_refused(self):
        class Other(launcher.DryRunClient):
            def get(self, path, **params):
                return {"account_id": "2", "name": "x", "campaign": {}}

        with self.assertRaises(MetaError):
            launcher.lookup_adsets(Other(), ["1"], "1")


if __name__ == "__main__":
    unittest.main()
