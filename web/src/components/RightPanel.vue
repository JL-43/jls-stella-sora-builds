<script setup>
import { store } from "../store.js";
import BuildResult from "./BuildResult.vue";
import UpdatesPanel from "./UpdatesPanel.vue";
import Spinner from "./Spinner.vue";
</script>

<template>
  <div v-if="store.right.kind === 'empty'" class="empty">
    <span class="star">✦</span>Pick a trekker, a meta team or a code to see the build here.
  </div>
  <Spinner v-else-if="store.right.kind === 'loading'" :msg="store.right.msg" />
  <div v-else-if="store.right.kind === 'error'" class="empty err">{{ store.right.msg }}</div>
  <div v-else-if="store.right.kind === 'message'" class="empty">
    {{ store.right.msg }}
    <template v-if="store.right.small"><br><span class="small">{{ store.right.small }}</span></template>
  </div>
  <BuildResult v-else-if="store.right.kind === 'result'" />
  <UpdatesPanel v-else-if="store.right.kind === 'updates'" />
</template>
