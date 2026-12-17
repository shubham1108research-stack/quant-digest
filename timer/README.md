# Daily digest timer

A small Cloudflare Worker that starts the Research Digest workflow at 04:30 UTC
(10:00 in India). GitHub's own schedule stays as the backup. The digest collects
once per UTC day, so a second start does not collect again.

Nothing here deploys by itself. Set it up once, in this order:

1. **Make a GitHub token.** GitHub > Settings > Developer settings >
   Personal access tokens > Fine-grained tokens > Generate new token.
   - Repository access: only `quant-digest`
   - Permissions: Actions, read and write. Nothing else.
   - Note the expiry date: the timer stops working when the token expires.
2. **Create the Worker.** Cloudflare dashboard > Workers & Pages > Create a
   Worker. Name it `quant-digest-timer` and deploy the sample.
3. **Put the code in.** Open the Worker's code editor, replace everything with
   the contents of `worker.js`, and deploy.
4. **Add the token.** Worker > Settings > Variables and Secrets > Add.
   Type: Secret. Name: `GH_TOKEN`. Value: the token from step 1. Deploy.
5. **Add the timer.** Worker > Settings > Triggers > Cron Triggers. Enter
   `30 4 * * *`. It can take 15 minutes to take effect.

**Check it:** after 10:00 India time, the Actions page shows a Research Digest
run started by hand ("workflow_dispatch") rather than by "schedule". Cloudflare
lists past runs and failures under Settings > Trigger Events > View events.

**Turn it off:** delete the cron trigger. GitHub's schedule carries on.

`wrangler.toml` holds the same settings for a command-line deploy. Use either
that or the dashboard, not both: a command-line deploy replaces the dashboard's
timer.
