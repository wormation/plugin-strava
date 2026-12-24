# Strava for Wormation

`strava` 0.1.0 adds **Strava Activity Trigger** under **Triggers**. It starts a
flow when a linked athlete creates, updates or deletes an activity.

Wormation answers Strava's callback, checks it and starts the runs. The plugin
declares which notifications to accept. It has no network access and needs no
credential.

## Requirements

- A Wormation release after 0.60.0 on the server and all workers, with plugin
  protocol `0.3.0` active. Version 0.60.0 and older reject this package.
- A [Strava API application](https://developers.strava.com/docs/getting-started/)
- A public HTTPS address for your Wormation server

## Set up the callback

Strava allows one subscription per application. Skip steps 2 to 4 if the
application already sends events to Wormation: its address and linked athletes
keep working.

1. Install and enable the package. In **Manage capabilities**, approve
   `callback-trigger`.
2. On the API server, set `WORMATION_CALLBACK_APPS_FILE` to a private JSON file:

   ```json
   [
     {
       "package": "strava",
       "kind": "strava.activity",
       "applicationId": 12345,
       "tenantId": "00000000-0000-0000-0000-000000000001",
       "callbackToken": "<random URL-safe token of 32–128 characters>",
       "verifyToken": "<different random token of 16–128 bytes>",
       "subscriptionId": null
     }
   ]
   ```

3. Restart the API server. Create the subscription with Strava's
   [webhook API](https://developers.strava.com/docs/webhooks/). Use
   `https://your-wormation-host/callbacks/strava/12345/<callbackToken>` as
   `callback_url` and your `verifyToken` as `verify_token`.
4. Enter the returned ID as `subscriptionId` and restart the API server again.
5. After an athlete has authorized your application, link them:

   ```sh
   wormation-server callback-account --package strava --app 12345 --account 222 link
   ```

   Replace `link` with `unlink` to stop accepting their events. Wormation removes
   the link itself when the athlete withdraws access at Strava.

## Use the trigger

Add **Strava Activity Trigger**, enter the application and athlete IDs and choose
the changes: any of `create`, `update` and `delete`, separated by commas. Publish
and activate the flow. Trigger health in the node's parameters shows the last
notification. **Blocked** means that the version is disabled or `callback-trigger`
is not approved.

Import [smoke.json](smoke.json) for a minimal flow. Each run receives one item:

```json
{
  "verified": false,
  "applicationId": 12345,
  "event": {
    "object_type": "activity",
    "aspect_type": "create",
    "object_id": 1001,
    "owner_id": 222,
    "subscription_id": 3003,
    "event_time": 1767225600,
    "updates": {}
  }
}
```

**Treat the event as a hint.** Strava does not sign notifications. Before acting on
one, read `https://www.strava.com/api/v3/activities/{{ $json.event.object_id }}` in
an **HTTP Request** node with the athlete's OAuth 2 credential and compare the
returned activity and athlete IDs. A deleted activity can no longer be read.

Repeated notifications are ignored for 24 hours.

## Move from the built-in node

The settings, output and expressions are the same. Replace the node in the draft,
keep its settings, then publish. Do not run both versions in active flows that
write to the same destination: each starts its own run.

## Develop

Link this folder on a Wormation development server: open **Admin settings → Plugins →
Development → Linked directories**, add the folder and approve the shown access. Add
the **Dev** node to a flow, choose **Generate example** and run the draft. After a
change, run `sh build.sh` and test again. See
[development links](https://docs.wormation.com/wormation/next/development/local-links.html#callback-triggers).

To test, build and pack a release:

```sh
cargo test --locked
sh build.sh
wormation-server plugin pack --manifest manifest.toml \
  --component plugin.wasm --output strava-0.1.0.wormation-plugin
```

`parity.py` installs the bundle on a disposable local server and compares it with
the built-in node. Build `wormation-server` and `wormation-worker` in a Wormation
checkout first and run `pnpm install` there. Docker is required.

```sh
python3 parity.py --wormation ../../wormation --bundle strava-0.1.0.wormation-plugin
```

Add `--export-smoke smoke.json` after changing the component. Strava is not
affiliated with this project. License: [MIT](LICENSE).
