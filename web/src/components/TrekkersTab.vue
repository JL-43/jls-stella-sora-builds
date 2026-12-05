<script setup>
import { computed } from "vue";
import { store, loadChars, openTrekker, toast } from "../store.js";
import { recentIds } from "../util.js";
import ElementDot from "./ElementDot.vue";
import Spinner from "./Spinner.vue";

loadChars();

// No picture from any source yet: show the chip's plain circle instead of a broken-image icon.
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
const noPicture = (e) => { if (e.target.src !== BLANK) e.target.src = BLANK; };

const byElement = computed(() => {
  const groups = {};
  for (const c of store.chars) (groups[c.element] ||= []).push(c);
  return Object.entries(groups);
});
const dim = computed(() => store.useBox || store.editBox);
const recent = computed(() => recentIds(store.changelog));

function toggleUseBox(e) {
  store.useBox = e.target.checked;
  if (store.useBox && !store.owned.size) {
    store.editBox = true;
    toast("Pick the trekkers you own first");
  }
}

function clickChip(c) {
  if (!store.editBox) return openTrekker(c.id);
  store.owned.has(c.id) ? store.owned.delete(c.id) : store.owned.add(c.id);
}
const ownAll = () => store.chars.forEach(c => store.owned.add(c.id));
const ownNone = () => store.owned.clear();
</script>

<template>
  <div v-if="store.charsError" class="empty err">{{ store.charsError }}</div>
  <Spinner v-else-if="!store.chars.length" msg="Loading trekkers…" />
  <template v-else>
    <div class="toolbar">
      <span class="lbl">My box</span>
      <label class="sw">
        <input type="checkbox" :checked="store.useBox" @change="toggleUseBox"> Only build teams from trekkers I own
      </label>
      <button class="mini" :class="{ on: store.editBox }" @click="store.editBox = !store.editBox">
        {{ store.editBox ? "Done" : "Edit box" }}
      </button>
      <span class="muted">{{ store.owned.size }}/{{ store.chars.length }} owned</span>
    </div>
    <div v-if="store.editBox" class="banner">
      Click the trekkers you own. <button class="mini" @click="ownAll">All</button> <button class="mini" @click="ownNone">None</button>
    </div>

    <div :class="{ editing: store.editBox }">
      <template v-for="[element, chars] in byElement" :key="element">
        <h2><ElementDot :element="element" />{{ element }}</h2>
        <div class="grid">
          <div v-for="c in chars" :key="c.id" class="chip"
               :class="{ unowned: dim && !store.owned.has(c.id), on: store.activeChip === c.id }"
               :style="{ '--el': `var(--${c.element})` }" @click="clickChip(c)">
            <img loading="lazy" :src="c.head || BLANK" alt="" @error="noPicture">{{ c.name }}
            <span v-if="recent.has(c.id)" class="upd" title="Build or team changed in the last 7 days">UPD</span>
          </div>
        </div>
      </template>
    </div>
  </template>
</template>
