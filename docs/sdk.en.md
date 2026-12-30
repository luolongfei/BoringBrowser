# Borrow a running browser

**English** · [简体中文](sdk.md)

Use the 0.3.9 SDK with a [shared driver](deployment.en.md). Set `BB_API_KEY`. The default `BB_API_URL` is `http://127.0.0.1:8831`. The Web console is optional.

Omit `ids` to list all matches. Both `client.environments(ids=[])` and `client.environments({ ids: [] })` select none. In Node.js, `ids: undefined` is invalid.

Run the script without arguments. Each line shows the profile `id` and its current `instanceId`. Replace `ID` and `INSTANCE_ID` in the commands below with both values from the same line.

| Action | Result |
| --- | --- |
| `pages` | Count pages in the default Playwright context, then disconnect |
| `cdp` | Count CDP page targets directly in Python. These may span multiple contexts. |
| `finish` | End the task. Temporary and persistent instances stop. Resident instances stay open. |
| `stop` | Close the selected instance, including a resident one, without attaching to CDP |

A normal handoff keeps the same `instanceId`. A restart or a [handoff timeout](api.en.md#handoff) on a resident automation task changes it. On `instance_changed`, list instances again and confirm the target before reconnecting, finishing or stopping.

## Python

Save as `active.py`. Run `python active.py` to list instances, then `python active.py pages ID INSTANCE_ID`. Use `cdp` in place of `pages` to skip the client-side Playwright process.

```python
import asyncio
import os
import sys

from boringbrowser import Client


async def main():
    url = os.getenv("BB_API_URL", "http://127.0.0.1:8831")
    async with Client(url, os.environ["BB_API_KEY"]) as api:
        if len(sys.argv) == 1:
            for row in await api.instances():
                print(row["id"], row["instanceId"])
            return

        if len(sys.argv) != 4 or not all(sys.argv[1:]):
            raise SystemExit("Pass an action, id and instanceId")
        action, env, instance = sys.argv[1:]
        ref = {"id": env, "instanceId": instance}
        if action == "pages":
            async with api.connection(env, instance_id=instance) as session:
                await session.checkpoint()
                print(len(session.context.pages))
        elif action == "cdp":
            async with api.cdp_connection(env, instance_id=instance) as link:
                await link.checkpoint()
                result = await link.send("Target.getTargets")
                print(sum(t["type"] == "page" for t in result["targetInfos"]))
        elif action == "finish":
            await api.finish(ref)
        elif action == "stop":
            await api.stop(ref)
        else:
            raise SystemExit("Use pages, cdp, finish or stop")


asyncio.run(main())
```

Inside `task` or `cdp_task`, a successful `stop` or `finish` by the same client for that exact instance prevents a second `finish` on exit.

## Node.js

[Build the SDK](../sdk/node/README.md) and save the script as `sdk/node/active.mjs`. From that directory, run `node active.mjs` to list instances, then `node active.mjs pages ID INSTANCE_ID`.

```js
import { Client } from "./dist/index.js";

const key = process.env.BB_API_KEY;
if (!key) throw new Error("Set BB_API_KEY");
const client = Client.remote(
  process.env.BB_API_URL ?? "http://127.0.0.1:8831",
  key,
);
const [action, id, instanceId] = process.argv.slice(2);
try {
  if (action === undefined) {
    for (const row of await client.instances()) {
      console.log(row.id, row.instanceId);
    }
  } else if (process.argv.length !== 5 || !id || !instanceId) {
    throw new Error("Pass an action, id and instanceId");
  } else if (action === "stop") {
    await client.stop({ id, instanceId });
  } else if (action === "pages" || action === "finish") {
    await client.withConnection(
      id,
      async (session) => {
        if (action === "finish") return session.finish();
        await session.checkpoint();
        console.log(session.context.pages().length);
      },
      { instanceId },
    );
  } else {
    throw new Error("Use pages, finish or stop");
  }
} finally {
  await client.close();
}
```

Node runs `finish` through the borrowed session. Each instance allows one CDP connection at a time. Disconnect the previous client before borrowing. Close your client after the callback or task returns.

Inside `client.task`, a successful `session.stop()`, `session.finish()` or `client.stop(row)` for the same instance prevents a second finish on exit. To restart a resident browser, call `stop` first. Finishing leaves its profile in use.

See [launch and automatic cleanup](api.en.md#http).
