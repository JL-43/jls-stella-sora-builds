<script setup>
defineProps({ element: String });
</script>

<template>
  <span class="el" :style="{ background: `var(--${element}, #888)` }"></span>
</template>
