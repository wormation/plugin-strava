"""Compare the packaged Strava trigger with Wormation's original node.

Runs a disposable database, server and worker. Strava itself is never called:
the script sends the notifications to the local callback.
"""

import argparse
import base64
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

TENANT = "00000000-0000-0000-0000-000000000001"
CALLBACK = "fixture-callback-token-0123456789abcdef"
VERIFY = "fixture-verify-token"
NATIVE = "trigger.stravaActivity"
CONFIG = {"applicationId": "111", "athleteId": "222", "aspects": "create,update,delete"}


def smoke(kind):
    return {
        "format": 1,
        "variables": {},
        "flows": [
            {
                "key": "d5b8a5a7-6d0f-4d50-9d0a-6a5c3a4d3f43",
                "name": "Strava · Activity hints",
                "credentials": [],
                "settings": {"tags": ["node-smoke-test"]},
                "definition": {
                    "edges": [{"from": "activity", "to": "observe"}],
                    "nodes": [
                        {
                            "id": "guide",
                            "type": "core.note",
                            "name": "Setup",
                            "position": {"x": 0, "y": -260},
                            "config": {
                                "text": "Ask an administrator to configure the Strava callback and link the athlete. Enter your application and athlete IDs, then publish and activate. The output is an unverified hint."
                            },
                        },
                        {
                            "id": "activity",
                            "type": kind,
                            "position": {"x": 0, "y": 0},
                            "config": CONFIG,
                        },
                        {
                            "id": "observe",
                            "type": "core.noop",
                            "position": {"x": 240, "y": 0},
                            "config": {},
                        },
                    ],
                },
            }
        ],
    }


def request(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, data, headers), timeout=5
        ) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, b""


def event(aspect, activity, **changes):
    return {
        "object_type": "activity",
        "aspect_type": aspect,
        "object_id": activity,
        "owner_id": 222,
        "subscription_id": 444,
        "event_time": int(time.time()),
        "updates": {"title": "Ride"} if aspect == "update" else {},
    } | changes


class Flow:
    def __init__(self, call, kind):
        bundle = smoke(kind)
        bundle["flows"][0]["key"] = str(uuid.uuid4())
        bundle["flows"][0]["settings"]["data_policy"] = "full"
        (self.id,) = call(
            "VersionService/ImportBundle", bundleJson=json.dumps(bundle)
        )["flowIds"]
        self.call = call

    def activate(self):
        flow = self.call("FlowService/GetFlow", id=self.id)["flow"]
        flow = self.call(
            "VersionService/PublishFlow",
            flowId=self.id,
            expectedDraftVersion=flow["draftVersion"],
        )["flow"]
        self.call(
            "VersionService/SetFlowActive",
            flowId=self.id,
            enabled=True,
            expectedPublishedVersion=flow["publishedVersion"],
        )

    def outputs(self, count):
        """Output of the trigger node in each finished run, oldest first."""
        deadline = time.monotonic() + 20
        while True:
            runs = self.call("RunService/ListRuns", flowId=self.id, limit=50).get("runs", [])
            if len(runs) >= count and all(run.get("finishedAt") for run in runs):
                break
            assert time.monotonic() < deadline, (
                f"{len(runs)} of {count} runs finished, health {self.health()}"
            )
            time.sleep(0.2)
        assert len(runs) == count, f"expected {count} runs, found {len(runs)}"
        assert all(run["status"] == "succeeded" for run in runs), runs
        rows = [
            json.loads(
                self.call(
                    "RunService/GetNodeData",
                    runId=run["id"],
                    nodeId="activity",
                    side="DATA_SIDE_OUTPUT",
                    sourceNodeId="activity",
                    sourcePort="main",
                )["itemsJson"]
            )
            for run in runs
        ]
        return sorted(rows, key=json.dumps)

    def health(self):
        (row,) = self.call("FlowService/GetFlowTriggers", flowId=self.id)["registrations"]
        return row["kind"], row.get("deliveryHealth", {}).get("outcome")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wormation", required=True, type=Path, help="built checkout")
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--export-smoke", type=Path)
    args = parser.parse_args()
    root = args.wormation.resolve()
    here = Path(__file__).resolve().parent
    args.bundle = args.bundle.resolve()
    args.export_smoke = args.export_smoke and args.export_smoke.resolve()
    os.chdir(root)  # The fixtures expect the core checkout.
    sys.path.insert(0, str(root / "crates/plugin-host/fixtures"))
    import cutover
    import integration

    bundle = json.loads(args.bundle.read_bytes())
    component = base64.b64decode(bundle["component"], validate=True)
    assert component == (here / "plugin.wasm").read_bytes(), "Pack the current build"
    version = bundle["manifest"]["version"]
    kind = f"tenantpkg.strava.strava.activity@{version}:{hashlib.sha256(component).hexdigest()}"

    def no_http(*_):
        raise AssertionError("the plugin must not send requests")

    with tempfile.TemporaryDirectory() as work:
        apps = Path(work) / "apps.json"
        app = {
            "applicationId": 111,
            "tenantId": TENANT,
            "subscriptionId": 444,
            "callbackToken": CALLBACK,
            "verifyToken": VERIFY,
        }
        # The file from the original node keeps working without changes.
        apps.write_text(json.dumps([app]))
        options = {"WORMATION_STRAVA_APPS_FILE": str(apps)}
        with integration.tenant(
            no_http, worker_binary=cutover.WORKER, server_options=options
        ) as call:
            check(call, args, kind, version, work, options, cutover)


def check(call, args, kind, version, work, options, cutover):
    import integration

    installed = integration.install(call, args.bundle)
    assert installed["kinds"] == [kind]
    assert not installed.get("requestedHosts") and not installed.get("credentialRequests")
    (operation,) = installed["operations"]
    assert (operation["kind"], operation["operation"]) == (kind, "callback-trigger")
    activation = {
        "package": "strava",
        "version": version,
        "enabled": True,
        "installation": installed["installation"],
        "acknowledgeUnsigned": True,
    }
    grant = [{"kind": kind, "operation": "callback-trigger", "approved": True}]
    call("PluginService/SetPluginActivation", **activation, operations=grant)

    nodes = {row["type"]: row for row in call("FlowService/ListNodeTypes")["types"]}
    old, new = nodes[NATIVE], nodes[kind]
    for key in ("description", "category", "icon", "outputs", "trigger"):
        assert old[key] == new[key], (key, old[key], new[key])
    assert new["displayName"] == f"{old['displayName']} · {version}"
    fields = [json.loads(node["configSchemaJson"])["fields"] for node in (old, new)]
    assert fields[0] == fields[1], fields
    contract = {tuple(f["path"]): f["valueType"] for f in new["triggerInput"]["fields"]}
    for field in old["triggerInput"]["fields"]:
        assert contract[tuple(field["path"])] == field["valueType"], field
    print("Form, palette entry and trigger input match the original node")

    native, plugin = Flow(call, NATIVE), Flow(call, kind)
    server_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": work,
        "DATABASE_URL": call.database,
        **options,
    }

    def account(command, *rest):
        cutover.cmd(cutover.SERVER, *command, *rest, env=server_env, cwd=work)

    old_command = ("strava-athlete", "--application-id", "111", "--athlete-id", "222")
    new_command = ("callback-account", "--package", "strava", "--app", "111", "--account", "222")
    account(old_command, "link")
    native.activate()
    plugin.activate()

    old_url = f"{call.url}/strava/push/111/{CALLBACK}"
    new_url = f"{call.url}/callbacks/strava/111/{CALLBACK}"
    query = urllib.parse.urlencode(
        {"hub.mode": "subscribe", "hub.verify_token": VERIFY, "hub.challenge": "echo"}
    )
    for url in (old_url, new_url):
        status, body = request(f"{url}?{query}")
        assert (status, json.loads(body)) == (200, {"hub.challenge": "echo"})
        assert request(f"{url}?{query}x".replace(VERIFY, "wrong"))[0] == 403
        assert request(url.replace(CALLBACK, "x" * 40), event("create", 1))[0] == 404

    create, update, delete = (event(a, 555) for a in ("create", "update", "delete"))
    slowest = 0
    for url, body in [
        (old_url, create),
        (new_url, create),
        (new_url, update),
        (old_url, delete),
        (old_url, event("create", 556, owner_id=333)),
        (old_url, event("create", 557, subscription_id=999)),
        (old_url, event("create", 0)),
    ]:
        started = time.monotonic()
        assert request(url, body)[0] == 200
        slowest = max(slowest, time.monotonic() - started)
    assert slowest < 2, f"Strava expects an answer within 2 seconds, took {slowest:.2f}"
    expected = sorted(
        (
            [{"verified": False, "applicationId": 111, "event": row}]
            for row in (create, update, delete)
        ),
        key=json.dumps,
    )
    for flow in (native, plugin):
        rows = flow.outputs(3)
        assert rows == expected, (rows, expected)
    # The original node does not report an event without a valid activity ID.
    states = native.health(), plugin.health()
    assert states == (("strava_activity", "enqueued"), ("callback", "ignored")), states
    print(f"Both nodes returned the same three notifications, slowest answer {slowest * 1000:.0f} ms")

    call("PluginService/SetPluginActivation", **activation, operations=[])
    assert request(old_url, event("create", 600))[0] == 200
    assert plugin.health() == ("callback", "denied"), plugin.health()
    call("PluginService/SetPluginActivation", **activation, operations=grant)
    print("Notifications start no plugin run without the approval")

    withdrawn = event("update", 222, object_type="athlete", updates={"authorized": "false"})
    withdrawn["event_time"] += 5
    assert request(old_url, withdrawn)[0] == 200
    assert call.sql("SELECT count(*) FROM callback_accounts") == "0"
    assert request(old_url, event("create", 601))[0] == 200
    native.outputs(4)
    account(new_command, "link")
    assert request(old_url, event("create", 602))[0] == 200
    native.outputs(5)
    plugin.outputs(4)
    print("Withdrawn access stops both nodes until the athlete is linked again")

    draft = smoke(kind)
    if args.export_smoke:
        args.export_smoke.write_text(json.dumps(draft, indent=2, ensure_ascii=False) + "\n")
    else:
        assert draft == json.loads((Path(__file__).resolve().parent / "smoke.json").read_text()), "Regenerate smoke.json"


if __name__ == "__main__":
    main()
