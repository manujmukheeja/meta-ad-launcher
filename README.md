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

## Bulk editor

The **Bulk editor** tab works like Google Ads Editor:

1. Pick an ad account and press **Get latest from Meta**. Campaigns, ad sets and ads load with
   their spend, installs and other numbers for the chosen dates. **Live only** (the default)
   skips paused objects, and **Campaign name contains** downloads just the matching campaigns.
   Both make big accounts much faster.
2. Edit in the grid, or press **⋯** on any row to open all of its settings. Edited values turn
   yellow. Use the sidebar to narrow to one campaign or ad set.
   - **Campaigns:** name, status, budget, bid strategy, spending limit, start and end.
   - **Ad sets:** name, status, budget, bid strategy, bid cap or cost goal, minimum ROAS, ad set
     minimum and maximum spend, start and end, countries, ages, gender, custom audiences to
     include or exclude (pick them by name), Advantage+ audience, and placements.
   - **Ads:** name, status, up to 5 primary texts, headlines and descriptions, link, button, URL parameters,
     or switching to another creative. Press **Load ad text** first. Meta doesn't allow
     changing a creative, so the editor makes a changed copy and points the ad at it; the ad
     is reviewed again and its learning restarts. Ads that use an existing post or a
     partnership ad code only allow URL parameters to change.
   - **Partnership ads:** change the **Identity** (dynamic identity, both accounts, or first
     account only) one by one or in bulk. The status filter has **Partnership ads** to list just
     those. The creator, brand and post stay the same; Meta reviews the ad again.
3. Select rows (shift-click for a range) to bulk edit: activate, pause, archive or delete; set
   any setting on all of them at once; raise or lower budgets by %; find and replace in names or
   ad text; add a prefix or suffix; duplicate into another campaign or ad set, optionally pausing
   the originals to move them. Copies are created paused.
4. **Review and post** lists every change with before and after values. It blocks mistakes such
   as a bid cap strategy without an amount, end before start, or no location, and warns about
   deletions, budget jumps, new creatives and changes that restart learning. Failed changes stay
   listed with Meta's reason; **Edit** reopens the item.

Edits are kept in your browser until posted, so closing the page loses nothing. Undo and redo
work with Cmd+Z and Shift+Cmd+Z. **Export CSV** downloads every setting of the rows in view;
edit it in a spreadsheet and **Import edits** to bring the changes back (rows are matched by `id`).

Not in the editor yet: changing objective or optimization goal (Meta mostly refuses these on
live campaigns), switching between campaign and ad set budgets, carousel ad text, and creating
brand-new ads (use the Launch tab's "Add creatives to existing ad sets").

## Partnership ads

| Type | What you need |
|---|---|
| Ad code | The partnership ad code the creator sends you |
| Creator post ID | The Instagram media ID of a post you have permission to promote |
| My file + creator | Your image or video and the creator's Instagram username |

The creator must have approved your brand (account level) or that post.

**Text options.** Every ad that uses your files (statics, videos and "my creatives + creator"
partnership ads) can carry up to **5 primary texts, 5 headlines and 5 descriptions**. Meta mixes
them and shows each person the combination it expects to work best. Fill them once in **Shared
text and link**, or open **Ad text** on an ad to give it its own. A text type an ad leaves empty
uses the shared ones. In a CSV, use the columns `primary_text` ... `primary_text_5`,
`headline` ... `headline_5` and `description` ... `description_5`. If Meta refuses the options
for an ad, the launcher still makes the ad with the first text of each and shows a note saying
so. Partnership ads made from a creator's post or ad code keep the creator's caption, so text
options don't apply to them. In the bulk editor every ad shows Primary text 1-5, Headline 1-5
and Description 1-5. Adding a 2nd option to a one-text ad turns on text options for it.

Every partnership ad uses **dynamic identity** by default (Meta picks whether to lead with the
creator or the brand). Each ad has an **Identity** menu to switch to both accounts or the first
account only; in a CSV use the `identity` column: `3` dynamic, `1` both, `2` first only.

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
- Bulk editor duplicates use Meta's copies endpoint. Meta may refuse to copy campaigns or ad
  sets with many ads in one go.
- Video upload uses the standard chunked upload, not re-checked against current docs.

If Meta rejects something, its error message appears next to the ad. Edit the row and press
**Retry**: ads already created are not duplicated. Campaign and ad set settings that were
already created are not changed by a retry.
