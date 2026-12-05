<script setup>
defineProps({ msg: String });
</script>

<template>
  <div class="empty"><span class="spin"></span>{{ msg }}</div>
</template>
