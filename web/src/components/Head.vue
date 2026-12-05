<script setup>
// A trekker's round head icon. A missing picture shows a plain circle instead of a broken-image icon.
defineProps({ src: String, size: { type: Number, default: 26 } });
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
const noPicture = e => { if (e.target.src !== BLANK) e.target.src = BLANK; };
</script>

<template>
  <img class="head" :src="src || BLANK" alt="" loading="lazy" :style="{ width: `${size}px`, height: `${size}px` }" @error="noPicture">
</template>
