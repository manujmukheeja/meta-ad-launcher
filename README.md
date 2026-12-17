# Manuj's Meta Ads Launcher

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

**Sizes**: drop all files at once. The page reads each file's size and groups files with the
same name into one ad, e.g. `Diwali_1x1.jpg`, `Diwali_4x5.jpg`, `Diwali_9x16_reel.jpg`,
`Diwali_9x16_story.jpg`, `Diwali_1200x628.jpg`. Name 9:16 files with `reel` or `story`; one 9:16
file without either is used for both. Statics and videos are separate ads.

| Size | Shown in |
|---|---|
| 4:5 | Facebook feed, Marketplace, video feeds; Instagram feed, Explore, profile |
| 9:16 Reels | Facebook and Instagram Reels |
| 9:16 Stories | Facebook and Instagram Stories |
| 1.91:1 | Facebook right column and search, Audience Network |
| 1:1 | Every other placement (or the first file, if there is no 1:1) |

For a CSV, use the columns `file_1x1`, `file_4x5`, `file_reel`, `file_story`, `file_landscape`
with file names you also drop into the page. `type` is `creative`, `partnership_new`,
`partnership_code` or `partnership_post`.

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
- Several sizes in one ad: built from Meta's placement asset customization docs. The Reels
  placement names and its use with app promotion and partnership ads are not confirmed there.
- Video upload uses the standard chunked upload, not re-checked against current docs.

If Meta rejects something, its error message appears next to the ad. Edit the row and press
**Retry**: ads already created are not duplicated. Campaign and ad set settings that were
already created are not changed by a retry.
