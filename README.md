# Meta Ads Launcher

A local web app that creates Meta campaigns: static, video and partnership ads.
Needs only the Python 3 that ships with macOS.

## Setup

1. `python3 server.py`
2. Open http://127.0.0.1:8765
3. Fill in **Connection settings** and press **Save and connect**.

Your token needs `ads_management`, `business_management`, `pages_read_engagement` and
`pages_show_list`. Partnership ads also need `instagram_basic` and
`instagram_branded_content_ads_brand`. A system user token from Business Settings
avoids expiry every few weeks.

To host it for a team, see [DEPLOY.md](DEPLOY.md).

## Using it

Fill in campaign and audience, add ads (drop files, add partnership rows, or import a CSV),
press **Preview**, then **Create paused campaign**. Check it in Ads Manager, then **Activate**.

**App promotion**: pick the app (or type its ID and store link). The store link decides whether
the ad set targets iOS or Android, so run the two as separate campaigns.

**Adding to existing ad sets**: choose "Add creatives to existing campaigns and ad sets",
tick ad sets (across campaigns if you like), and add ads. Every ad goes into every ticked ad
set. Activate switches on only the new ads; paused ad sets and campaigns stay paused. In a
running ad set, activated ads spend from its current budget. Meta allows 50 ads per ad set.

For a CSV, the `file` column must match a file name you drop into the page.
`type` is one of `image`, `video`, `partnership_new`, `partnership_code`, `partnership_post`.

## Partnership ads

| Type | What you need |
|---|---|
| Ad code | The partnership ad code the creator sends you |
| Creator post ID | The Instagram media ID of a post you have permission to promote |
| My file + creator | Your image or video and the creator's Instagram username |

The creator must have approved your brand (account level) or that post.

## Not supported

Instant (lead) forms, catalogue and carousel ads, custom or
interest audiences, manual placements, lifetime budgets.

## Not yet verified against a live account

The tests use a stand-in for Meta. Start with one ad of each type and a small budget.
Most likely to need adjusting:

- `partnership_new`: Meta's example also sends a `degrees_of_freedom_spec` with
  `standard_enhancements`, which this tool leaves out. It only documents the image version.
- `partnership_code` and `partnership_post`: built from Meta's boost-existing-post page.
- App promotion: built from Meta's mobile app ads docs, which mix old and current wording.
  Partnership ads in app campaigns were not checked at all.
- Video upload uses the standard chunked upload, not re-checked against current docs.

If Meta rejects something, its error message appears next to the ad. Edit the row and press
**Retry**: ads already created are not duplicated. Campaign and ad set settings that were
already created are not changed by a retry.
