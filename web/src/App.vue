<script setup>
import { onMounted } from "vue";
import { store, showChanges, loadChars, loadStatus } from "./store.js";
import { day } from "./util.js";
import TrekkersTab from "./components/TrekkersTab.vue";
import MetaTab from "./components/MetaTab.vue";
import CustomTab from "./components/CustomTab.vue";
import ToolsTab from "./components/ToolsTab.vue";
import RightPanel from "./components/RightPanel.vue";

const TABS = [
  { id: "chars", label: "Trekkers", component: TrekkersTab },
  { id: "meta", label: "Event meta", component: MetaTab },
  { id: "custom", label: "Custom team", component: CustomTab },
  { id: "tools", label: "Code tools", component: ToolsTab },
];
const current = () => TABS.find(t => t.id === store.tab).component;
const REPO = "https://github.com/JL-43/jls-stella-sora-builds";

onMounted(async () => {
  await loadChars();
  loadStatus();
});
</script>

<template>
  <header>
    <h1><span class="star">✦</span>JL's Stella Sora <em><span>Builds</span></em></h1>
    <nav>
      <button v-for="t in TABS" :key="t.id" :class="{ on: store.tab === t.id }" @click="store.tab = t.id">
        <span>{{ t.label }}</span>
      </button>
    </nav>
    <div class="spacer"></div>
    <span v-if="store.refreshedAt" class="fresh" :title="`Next update: ${day(store.nextUpdate)}`">
      Data from {{ day(store.refreshedAt) }} · updated every Sunday
    </span>
    <button class="hbtn" title="What the weekly updates changed" @click="showChanges">
      <span>What changed</span>
    </button>
  </header>

  <main>
    <section class="panel" id="left"><component :is="current()" /></section>
    <section class="panel sticky" id="right"><RightPanel /></section>
  </main>

  <footer>
    Made by <a href="https://github.com/JL-43" target="_blank" rel="noopener">JL-43</a>.
    Fan-made, not affiliated with the game's developers or publishers.
    Data: <a href="https://stella.ennead.cc" target="_blank" rel="noopener">StellaBase</a> (rankings and community builds),
    fetched once a week. Pictures: StellaBase and the
    <a href="https://stellasora.miraheze.org" target="_blank" rel="noopener">Stella Sora wiki</a>.
    <a :href="REPO" target="_blank" rel="noopener">Source code</a>.
  </footer>

  <div class="toast" :class="{ show: store.toast.show }">{{ store.toast.msg }}</div>
</template>
