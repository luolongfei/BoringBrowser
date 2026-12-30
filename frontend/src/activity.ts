import { shallowRef } from "vue";

// Only fixed translation keys. Never record payloads, names, URLs, cookies or errors.
export const activity = shallowRef<
  { time: number; label: string; failed: boolean }[]
>([]);
export function record(label: string, failed = false) {
  activity.value = [
    { time: Date.now(), label, failed },
    ...activity.value.slice(0, 99),
  ];
}
