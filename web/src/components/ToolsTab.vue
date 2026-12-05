<script setup>
import { ref } from "vue";
import { runCode, toast } from "../store.js";

const code = ref("");

function run(retier) {
  const c = code.value.trim();
  if (!c) return toast("Paste a code first");
  runCode(c, retier);
}
</script>

<template>
  <h2>Fix a top-100 preset</h2>
  <p class="help">
    In game, import a top-100 player's preset, open it, press Share and paste the code here.
    <b>Retier</b> keeps their potential picks but resets the levels to 6/5/4 using community priorities, instead of everything at max.
  </p>
  <textarea v-model="code" placeholder="Paste a preset share code"></textarea>
  <div style="display:flex;gap:8px;margin-top:10px">
    <button class="btn" @click="run(true)"><span>Retier</span></button>
    <button class="btn ghost" @click="run(false)"><span>Just decode</span></button>
  </div>
</template>
