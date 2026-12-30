// SPDX-License-Identifier: GPL-3.0-only
import {
  Client,
  type InstanceInfo,
  type InstanceResources,
  type ProfileInfo,
} from "./dist/index.js";

async function checkTypes(env: NodeJS.ProcessEnv) {
  const key = env.BB_API_KEY;
  if (!key) throw new Error("Set BB_API_KEY");
  const client = Client.remote(env.BB_API_URL ?? "http://127.0.0.1:8831", key);
  const [group] = await client.groups();
  const created: ProfileInfo = await client.create({
    name: "Test",
    groupId: group.id,
    startup: { windowSize: [1280, 720] },
    proxy: { server: "http://127.0.0.1:1", username: "test", password: "test" },
  });
  const profiles: ProfileInfo[] = await client.environments({
    ids: [created.id],
  });
  const edited: ProfileInfo = await client.edit(created.id, { proxy: null });
  const detail: ProfileInfo = await client.detail(edited.id);
  const name: string = detail.groupName;
  const authenticated: boolean | undefined = profiles[0].proxy?.authenticated;
  const instances: InstanceInfo[] = await client.instances();
  const live: InstanceInfo | null = detail.instance;
  const sample: InstanceResources = await client.resources(instances[0]);
  const session = await client.launch(created.id);
  const current: InstanceResources = await session.resources();
  const pss: number | null = sample.pssMiB;
  const cpu: number | null = current.cpuPercent;

  // @ts-expect-error A profile ID alone does not identify a running instance.
  await client.resources({ id: created.id });
  // @ts-expect-error Credentials are write-only.
  created.proxy?.password;
  // @ts-expect-error A redacted proxy summary is not a valid update.
  await client.edit(created.id, { proxy: created.proxy });
  // @ts-expect-error Queued cookies are write-only.
  detail.startupCookies;
  // @ts-expect-error Reading a profile does not issue a connection ticket.
  live?.ws;
  // @ts-expect-error Listing instances does not issue connection tickets.
  instances[0].ws;
}
