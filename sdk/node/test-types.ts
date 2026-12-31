// SPDX-License-Identifier: GPL-3.0-only
import {
  Client,
  type GroupInfo,
  type InstanceInfo,
  type InstanceResources,
  type ProfileInfo,
  type RpaReceipt,
  type RpaState,
  type TagInfo,
} from "./dist/index.js";

async function checkTypes(env: NodeJS.ProcessEnv) {
  const key = env.BB_API_KEY;
  if (!key) throw new Error("Set BB_API_KEY");
  const client = Client.remote(env.BB_API_URL ?? "http://127.0.0.1:8831", key);
  const receipt: RpaReceipt = await client.runRpa("smoke");
  const state: RpaState = (await client.rpaStatus(receipt.id)).state;
  if (receipt.runId) {
    const stoppedTask: RpaReceipt = await client.stopRpa(receipt.id, {
      ifRunId: receipt.runId,
    });
  }
  await client.stopRpa("smoke");
  // @ts-expect-error A missing generation must never drop a stop guard.
  await client.stopRpa("smoke", { ifRunId: null });
  // @ts-expect-error Only the ID of a registered task is accepted.
  await client.runRpa({ id: "smoke", url: "https://example.test/" });
  const [group]: GroupInfo[] = await client.groups();
  const order: number | undefined = group.sortNum;
  const added = await client.createGroup("Tasks", { sortNum: -1 });
  await client.editGroup(added.id, "Jobs", { sortNum: 0 });
  await client.deleteGroup(added.id);
  const tag: TagInfo = await client.createTag("Pending", "#445566");
  const renamed: TagInfo = await client.editTag(tag.id, { name: "Queued" });
  const known: TagInfo[] = await client.tags();
  const created: ProfileInfo = await client.create({
    name: "Test",
    groupId: group.id,
    startup: { windowSize: [1280, 720] },
    browsing: { diskCacheMiB: 64 },
    proxy: { server: "http://127.0.0.1:1", username: "test", password: "test" },
  });
  const selected = [created.id] as const;
  const profiles: ProfileInfo[] = await client.environments({ ids: selected });
  // @ts-expect-error A single string is not a list of environment IDs.
  await client.environments({ ids: created.id });
  await client.updateTags(created.id, { add: [renamed.id] as const });
  await client.updateTags(created.id, { remove: [tag.id] });
  await client.deleteTag(tag.id);
  const edited: ProfileInfo = await client.edit(created.id, { proxy: null });
  const detail: ProfileInfo = await client.detail(edited.id);
  const name: string = detail.groupName;
  const authenticated: boolean | undefined = profiles[0].proxy?.authenticated;
  const instances: InstanceInfo[] = await client.instances();
  const live: InstanceInfo | null = detail.instance;
  const sample: InstanceResources = await client.resources(instances[0]);
  const finished: Record<string, never> = await client.finish(instances[0]);
  await client.finish({ id: created.id, instanceId: instances[0].instanceId });
  const stopped: Record<string, never> = await client.stop(instances[0]);
  await client.stop({ id: created.id, instanceId: instances[0].instanceId });
  const title: Promise<string> = client.withConnection(
    created.id,
    (session) => session.page.title(),
    { instanceId: instances[0].instanceId },
  );
  const width: number = await client.withConnection(
    created.id,
    (session) => session.info.size[0],
  );
  const session = await client.launch(created.id, {
    browsing: { diskCacheMiB: 0 },
  });
  const startUrl = "https://example.test/";
  await client.launch(created.id, { startUrl, ignoreUrls: true });
  await client.task(created.id, () => {}, { startUrl, ignoreUrls: true });
  await client.launch(created.id, { ignoreUrls: Boolean(env.SKIP_URLS) });
  // @ts-expect-error A one-time URL requires explicit replacement.
  await client.launch(created.id, { startUrl });
  // @ts-expect-error Saved pages cannot be requested with a one-time URL.
  await client.task(created.id, () => {}, { startUrl, ignoreUrls: false });
  // @ts-expect-error Reconnecting cannot navigate an existing instance.
  await client.connect(created.id, { startUrl, ignoreUrls: true });
  const cache: number | undefined = session.info.browsing?.diskCacheMiB;
  // @ts-expect-error The disk cache hint is numeric.
  await client.edit(created.id, { browsing: { diskCacheMiB: true } });
  // @ts-expect-error Disk cache size belongs to the instance.
  await session.newContext({ browsing: { diskCacheMiB: 8 } });
  const current: InstanceResources = await session.resources();
  const pss: number | null = sample.pssMiB;
  const cpu: number | null = current.cpuPercent;

  // @ts-expect-error Automatic cleanup keeps the launch ID private.
  session.info.startId;
  // @ts-expect-error Manual finish does not accept an ownership override.
  await session.finish({ ifStartId: "other" });
  // @ts-expect-error A profile ID alone does not identify a running instance.
  await client.resources({ id: created.id });
  // @ts-expect-error Stopping requires the exact instance generation.
  await client.stop({ id: created.id });
  // @ts-expect-error Stopping requires the environment ID.
  await client.stop({ instanceId: instances[0].instanceId });
  // @ts-expect-error A generation must be a string.
  await client.stop({ id: created.id, instanceId: 1 });
  // @ts-expect-error Explicit stops do not accept automatic cleanup guards.
  await client.stop({ id: created.id, instanceId: "x", ifStartId: "y" });
  // @ts-expect-error Finishing requires the exact instance generation.
  await client.finish({ id: created.id });
  // @ts-expect-error Manual finish does not accept an ownership override.
  await client.finish({ id: created.id, instanceId: "x", ifStartId: "y" });
  // @ts-expect-error Reconnecting cannot change launch options.
  await client.withConnection(created.id, () => {}, { mode: "resident" });
  // @ts-expect-error An instance ID must be a string.
  await client.withConnection(created.id, () => {}, { instanceId: 1 });
  // @ts-expect-error A group mutation only returns its ID.
  added.groupName;
  // @ts-expect-error Tag relations use IDs, not tag objects.
  await client.updateTags(created.id, { add: [tag] });
  // @ts-expect-error The SDK cannot send a console revision.
  await client.editGroup(group.id, "Jobs", { catalogRevision: "revision" });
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
