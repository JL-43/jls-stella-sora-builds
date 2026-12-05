<script setup>
import { openTrekker } from "../store.js";
import { kindClass } from "../util.js";

// c: one changelog entry ({at, tid, name, kind, detail}); withTime: show when it happened
defineProps({ c: Object, withTime: { type: Boolean, default: false } });
</script>

<template>
  <div class="chg">
    <span class="who" @click="c.tid != null && openTrekker(c.tid)">{{ c.name }}</span>
    <span class="kind" :class="kindClass(c.kind)">{{ c.kind }}</span>
    <span class="small">{{ c.detail || "" }}</span>
    <span v-if="withTime" class="when">{{ new Date(c.at).toLocaleString() }}</span>
  </div>
</template>
