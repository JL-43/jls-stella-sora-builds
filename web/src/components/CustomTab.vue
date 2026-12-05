<script setup>
import { ref } from "vue";
import { store, loadChars, buildTeam, toast } from "../store.js";

loadChars();
const picks = ref(["", "", ""]);
const LABELS = ["Main", "Support", "Support"];

function build() {
  const ids = picks.value;
  if (ids.some(x => !x) || new Set(ids).size < 3) return toast("Pick three different trekkers");
  buildTeam(ids);
}
</script>

<template>
  <h2>Your own team</h2>
  <p class="help">Pick three trekkers. The script uses community builds to work out each one's potential priorities and turns them into a code.</p>
  <div class="row3">
    <div v-for="(label, i) in LABELS" :key="i">
      <label>{{ label }}</label>
      <select v-model="picks[i]">
        <option value="">—</option>
        <option v-for="c in store.chars" :key="c.id" :value="c.id">{{ c.name }} ({{ c.element }})</option>
      </select>
    </div>
  </div>
  <button class="btn" @click="build"><span>Build code</span></button>
</template>
