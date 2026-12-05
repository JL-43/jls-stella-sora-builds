<script setup>
import { computed, watch } from "vue";
import { store, loadMeta, buildTeam, picture } from "../store.js";
import { MODES, day } from "../util.js";
import Spinner from "./Spinner.vue";
import Head from "./Head.vue";

watch(() => store.mode, loadMeta, { immediate: true });
const meta = computed(() => store.meta[store.mode]);
const error = computed(() => store.metaError);

const key = t => t.ids.join(",");
const multi = table => table.missions.length > 1;
const missionNames = (table, t) => t.missions.map(i => table.missions[i - 1]).join(", ");

function pick(t, table) {
  store.activeMetaRow = key(t);
  const info = meta.value.info;
  buildTeam(t.ids, { heading: `${info.name} meta · #${table.teams.indexOf(t) + 1}` });
}
</script>

<template>
  <div class="seg">
    <button v-for="m in MODES" :key="m.id" :class="{ on: store.mode === m.id }" @click="store.mode = m.id">
      <span>{{ m.label }}</span>
    </button>
  </div>

  <div v-if="error" class="empty err">{{ error }}</div>
  <Spinner v-else-if="!meta" msg="Loading rankings…" />
  <div v-else-if="!meta.missions.length" class="empty">No ranking data saved for this mode yet.</div>
  <div v-else>
    <p class="source">
      <a :href="meta.info.url" target="_blank" rel="noopener">{{ meta.info.name }} top 100 on StellaBase</a>
      · {{ meta.info.label }} · rankings as of {{ day(meta.info.refreshedAt) }}
      <template v-if="meta.info.players"> · {{ meta.info.players.toLocaleString() }} players ranked</template>
    </p>
    <div v-if="meta.info.past" class="warn"><b>Past season.</b> {{ meta.info.pastReason }}.</div>
    <template v-for="table in meta.missions" :key="table.title">
      <h2>{{ table.title }}</h2>
      <p class="help">
        The teams top-100 players use most{{ multi(table) ? " across all missions" : "" }}, weighted by rank (a higher rank counts more).
        <template v-if="multi(table)">Missions: {{ table.missions.map((n, i) => `${i + 1} = ${n}`).join(", ") }}.</template>
        Click a team for its build.
      </p>
      <table>
        <thead>
          <tr>
            <th style="text-align:right">#</th><th>Team (main first)</th>
            <th style="text-align:right">Uses</th><th style="text-align:right">Best</th><th style="text-align:right">Median</th>
            <th v-if="multi(table)" style="text-align:right">Missions</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(t, i) in table.teams" :key="key(t)" class="row" :class="{ on: store.activeMetaRow === key(t) }" @click="pick(t, table)">
            <td class="num">{{ i + 1 }}</td>
            <td class="team"><Head :src="picture(t.ids[0])" /><b>{{ t.names[0] }}</b>{{ t.names.slice(1).map(n => ` · ${n}`).join("") }}</td>
            <td class="num">{{ t.count }}</td>
            <td class="num">#{{ t.best }}</td>
            <td class="num">#{{ Math.round(t.median) }}</td>
            <td v-if="multi(table)" class="num" :title="missionNames(table, t)">{{ t.missions.join(" · ") }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="table.hidden" class="help">
        {{ table.hidden }} team{{ table.hidden > 1 ? "s" : "" }} used by fewer than {{ table.minUses }} top-100 players
        {{ table.hidden > 1 ? "are" : "is" }} hidden. Find {{ table.hidden > 1 ? "them" : "it" }} in the Trekkers tab.
      </p>
    </template>
  </div>
</template>
