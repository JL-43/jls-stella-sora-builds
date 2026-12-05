<script setup>
import { computed } from "vue";
import { store } from "../store.js";
import { QUIET_CHANGE, day } from "../util.js";
import ChangeRow from "./ChangeRow.vue";

// The changelog the weekly runs keep, newest update first, grouped by update.
const updates = computed(() => {
  const groups = new Map();
  for (const c of store.changelog.filter(c => c.kind !== QUIET_CHANGE).reverse()) {
    if (!groups.has(c.at)) groups.set(c.at, []);
    groups.get(c.at).push(c);
  }
  return [...groups];
});
</script>

<template>
  <div class="eyebrow">Weekly updates</div>
  <div class="title">What changed</div>
  <p class="help">
    The data is fetched from StellaBase once a week, on Sunday (last: {{ day(store.refreshedAt) || "unknown" }},
    next: {{ day(store.nextUpdate) || "unknown" }}). Builds are recomputed only for trekkers whose team or community
    builds changed. These are the teams and builds each update changed.
  </p>
  <template v-for="[at, changes] in updates" :key="at">
    <h2>{{ day(at) }} · {{ changes.length }} change{{ changes.length > 1 ? "s" : "" }}</h2>
    <ChangeRow v-for="(c, i) in changes" :key="`${at}-${i}`" :c="c" />
  </template>
  <div v-if="!updates.length" class="muted small">No changes recorded yet. They appear here after the next weekly update.</div>
</template>
