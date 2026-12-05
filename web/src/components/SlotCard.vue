<script setup>
import { ref } from "vue";
import { cycleLevel, removePotential, potentialOptions, addPotential, toast } from "../store.js";
import { ROLE } from "../util.js";
import { BUILD_URL } from "../engine/engine.js";
import ElementDot from "./ElementDot.vue";

// s: one slot of the result ({slot, id, name, element, confidence, builds, potentials, sources});
// index: its position (0-2)
const props = defineProps({ s: Object, index: Number });

const options = ref(null); // potentials that can be added, once "+ Add potential" is pressed

async function openPicker() {
  try {
    options.value = await potentialOptions(props.s);
  } catch (e) {
    toast(e.message);
  }
}
const available = kind => options.value.filter(p => p.kind === kind && !props.s.potentials.some(x => x.ref === p.ref));

function choose(e) {
  const p = options.value.find(x => x.ref === e.target.value);
  if (!p) return;
  if (addPotential(props.index, p)) options.value = null;
  else e.target.value = "";
}

const tooltip = p => (p.desc || "") + (p.tier === "slot" ? "" : "\n(click to change level)");
</script>

<template>
  <div class="slot">
    <div class="top">
      <div class="role">
        {{ ROLE[s.slot] }}
        <span v-if="s.confidence" class="conf" :class="`c-${s.confidence}`" :title="`${s.builds} community builds`">{{ s.confidence }} · {{ s.builds }}</span>
      </div>
      <div class="who"><ElementDot :element="s.element" />{{ s.name }}</div>
    </div>

    <div class="body">
      <div v-for="(p, pi) in s.potentials" :key="p.ref" class="pot ed" :title="tooltip(p)" @click="cycleLevel(index, pi)">
        <span v-if="p.tier === 'slot'" class="badge b-slot">CORE</span>
        <span v-else class="badge" :class="`b-${Math.max(4, p.level)}`">Lv {{ p.level }}</span>
        <span class="nm">{{ p.name }} <span v-if="p.noData" class="muted small">(no data)</span></span>
        <span v-if="p.pick != null" class="pk">{{ Math.round(p.pick * 100) }}%</span>
        <span v-if="p.old != null && p.old !== p.level" class="old">{{ p.old }}</span>
        <button class="rm" title="Remove" @click.stop="removePotential(index, pi)">×</button>
      </div>
      <div v-if="!s.potentials.length" class="muted small">
        No community builds for this trekker in this role yet (often a new trekker). Add potentials by hand below, or import a top-100 preset in game.
      </div>

      <div class="addrow">
        <button v-if="!options" class="mini" @click="openPicker">+ Add potential</button>
        <select v-else @change="choose">
          <option value="">Choose a potential to add…</option>
          <optgroup label="Core (on/off, max 2)">
            <option v-for="p in available('core')" :key="p.ref" :value="p.ref" :title="p.desc">{{ p.name }}</option>
          </optgroup>
          <optgroup label="Normal">
            <option v-for="p in available('normal')" :key="p.ref" :value="p.ref" :title="p.desc">{{ p.name }}</option>
          </optgroup>
          <optgroup label="Common">
            <option v-for="p in available('common')" :key="p.ref" :value="p.ref" :title="p.desc">{{ p.name }}</option>
          </optgroup>
        </select>
      </div>

      <details v-if="(s.sources || []).length" class="src">
        <summary>Based on {{ s.sources.length }} community build{{ s.sources.length > 1 ? "s" : "" }}</summary>
        <ol>
          <li v-for="b in s.sources" :key="b.id">
            <a :href="BUILD_URL + encodeURIComponent(b.id)" target="_blank" rel="noopener">{{ b.name }}</a>
            <span class="w" :title="'Weight: rating x recency' + (b.shared ? `, +50% per shared teammate (${b.shared})` : '')">
              ×{{ b.weight }}<template v-if="b.shared"> · {{ b.shared }} same teammate{{ b.shared > 1 ? "s" : "" }}</template>
            </span>
          </li>
        </ol>
      </details>
    </div>
  </div>
</template>
