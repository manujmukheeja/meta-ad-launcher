# Hosting for the team on Render (free plan)

Free plan limits: the app sleeps after 15 minutes without visitors, so the first visit
takes about a minute. Uploaded files and launch history are wiped whenever it restarts,
so finish a launch in one sitting and check results in Ads Manager.

1. Put this folder in a **private** GitHub repository. `.env` and uploads are ignored by git.
2. In Render: **New > Blueprint**, then pick that repository. Render reads `render.yaml`.
3. Render asks for the secret values. Type them there:
   - `TEAM_PASSWORD`: at least 12 characters. A long random one from a password manager.
   - `ACCESS_TOKEN`, `PAGE_ID`, and `IG_USER_ID`, `PIXEL_ID` as needed.
   The two ad accounts are already set in `render.yaml` (`AD_ACCOUNT_IDS`).
4. Deploy, open the `onrender.com` address and sign in.

## Keeping it safe

- Anyone with the password can create and activate ads. Change it when someone leaves
  (saving the new value restarts the app and signs everyone out).
- Use a system user token limited to the one ad account and Page this tool needs.
- Set an account spending limit in Meta's billing settings.
- There is no record of which teammate did what.
- If the password or token may have leaked, revoke the token in Business settings.

Updates: push to the repository, then press **Manual Deploy** in Render.

## Admin page (more tokens and ad accounts)

The **Admin** tab lets you add more access tokens (for example one per business portfolio) and
change the ad accounts in the dropdown, without touching Render. Each account automatically uses
the first token that can open it. To turn it on, add two values in Render → your service →
**Environment**:

- `ADMIN_PASSWORD`: a different password from the team one, at least 12 characters. Only people
  who know it can see or change tokens.
- `RENDER_API_KEY`: from Render → **Account settings → API keys → Create API key**. The admin page
  uses it to save its changes into this service's environment, so they survive restarts.
  Anyone with this key can change your Render services, so keep it only in Render.

Then save, let Render redeploy, and open `/admin`. Tokens are checked with Meta before saving,
and are never shown again; the page shows only their last characters.
