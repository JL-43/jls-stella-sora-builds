<script setup>
import { computed, ref } from "vue";
import { store, openTrekker, resetEdits, toast, picture } from "../store.js";
import { rankList } from "../util.js";
import SlotCard from "./SlotCard.vue";
import Head from "./Head.vue";

const view = computed(() => store.right); // { result, orig, opts, edited, rev }
const r = computed(() => store.right.result);
const mainId = computed(() => r.value.slots?.[0]?.id);
const art = computed(() => picture(mainId.value, "art"));
const codeInput = ref(null);

async function copyCode() {
  try {
    await navigator.clipboard.writeText(r.value.code);
  } catch { // no clipboard API (e.g. plain http on another host): select + legacy copy
    codeInput.value.select();
    document.execCommand("copy");
  }
  toast("Code copied");
}

function pickAlternative(a) {
  if (a.active || !r.value.tid) return;
  openTrekker(r.value.tid, { team: a.ids, opts: view.value.opts });
}
</script>

<template>
  <div class="hero">
    <img v-if="art" class="art" :src="art" :alt="r.slots[0].name" @error="e => (e.target.style.display = 'none')">
    <div class="hero-text">
      <div v-if="view.opts.heading" class="eyebrow">{{ view.opts.heading }}{{ r.ownedFilter ? " · my box" : "" }}</div>
      <div class="title">{{ r.label }}</div>
      <div v-if="r.role === 'support'" class="warn">{{ r.name }} has no data as main, so this is the best team they support.</div>

      <div class="codebox">
        <input ref="codeInput" readonly :value="r.code">
        <button class="btn" @click="copyCode"><span>Copy code</span></button>
      </div>
      <div v-if="view.edited" class="edited">
        Edited by you. The code above includes your changes. <button class="mini" @click="resetEdits">Reset</button>
      </div>
    </div>
  </div>

  <div v-if="r.evidence" class="meta-line"><b>Why this team</b>{{ r.evidence }}</div>
  <div v-for="u in r.rankings || []" :key="u.mode" class="meta-line">
    <b>Top 100</b>used {{ u.ranks.length }}× in
    <a :href="u.url" target="_blank" rel="noopener">{{ u.name }} rankings</a> ({{ rankList(u.ranks) }})
  </div>
  <div v-if="r.discs" class="meta-line"><b>Discs</b>{{ r.discs }}</div>
  <div v-if="r.melodies" class="meta-line"><b>Melodies (avg)</b>{{ r.melodies }}</div>

  <div class="slots">
    <SlotCard v-for="(s, si) in r.slots" :key="`${view.rev}-${si}`" :s="s" :index="si" />
  </div>
  <p class="help">
    CORE = core potential pick. Lv 6/5/4 = top / middle / bottom third of the other picks, ranked by community priority.
    % = share of weighted community builds that take it.
    Click a potential to change its level, hover for its effect, × to remove it.
    "Based on … community builds" lists the builds behind each trekker, with links to them on StellaBase.
  </p>

  <template v-if="(r.alternatives || []).length > 1">
    <h2>Other teams{{ r.ownedFilter ? " in your box" : "" }}</h2>
    <div class="alts">
      <div v-for="(a, i) in r.alternatives" :key="a.ids.join(',')" class="alt" :class="{ on: a.active }" @click="pickAlternative(a)">
        <span class="n">#{{ i + 1 }}</span>
        <Head :src="picture(a.ids[0])" :size="22" />
        <span>{{ a.label }} <span v-if="a.role === 'support'" class="muted small">(as support)</span></span>
        <span class="ev">{{ a.evidence }}</span>
      </div>
    </div>
  </template>
</template>
